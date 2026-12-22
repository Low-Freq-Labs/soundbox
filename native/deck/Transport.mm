#include "Deck.h"
#include <algorithm>

bool SBDeck::load(const char *path, uint64_t leadFrames,
          uint64_t expectedFrames, double expectedRate) {
    if (!path || !*path) {
        setError(-1, "Empty audio path");
        return false;
    }
    {
        std::lock_guard<std::mutex> lock(commandMutex_);
        playback_.command(SBPlaybackState::Flags);
        std::lock_guard<std::mutex> presentationLock(presentedFrames_->mutex);
        previewActive_.store(false, std::memory_order_release);
        heldPose_ = {};
        scheduledPose_ = {};
        requestedSeek_.store(0, std::memory_order_release);
        positionFrames_.store(0, std::memory_order_release);
        durationFrames_.store(0, std::memory_order_release);
        loaded_.store(false, std::memory_order_release);
        const uint64_t generation =
            generation_.fetch_add(1, std::memory_order_acq_rel) + 1;
        seekSerial_.fetch_add(1, std::memory_order_acq_rel);
        pendingPath_ = path;
        pendingLeadFrames_ = leadFrames;
        pendingExpectedFrames_ = expectedFrames;
        pendingExpectedRate_ = expectedRate;
        pendingGeneration_ = generation;
        pathPending_ = true;
        clearError();
    }
    decodeWake_.notify_all();
    requestDisplay();
    return true;
}

void SBDeck::play() {
    {
        std::lock_guard<std::mutex> lock(commandMutex_);
        if (playback_.ended()) seekLocked(0);
        playback_.command(SBPlaybackState::Ended, SBPlaybackState::Requested);
        visualStartFrame_.store(positionFrames_.load(std::memory_order_acquire),
                                std::memory_order_release);
        startPlaybackIfReadyLocked();
    }
    decodeWake_.notify_all();
    requestDisplay();
}

void SBDeck::pause() {
    {
        std::lock_guard<std::mutex> lock(commandMutex_);
        playback_.command(SBPlaybackState::Requested | SBPlaybackState::Playing);
    }
    decodeWake_.notify_all();
    requestDisplay();
}

void SBDeck::stop() {
    {
        std::lock_guard<std::mutex> lock(commandMutex_);
        playback_.command(SBPlaybackState::Requested | SBPlaybackState::Playing);
        seekLocked(0);
    }
    decodeWake_.notify_all();
    requestDisplay();
}

void SBDeck::seek(uint64_t frame) {
    {
        std::lock_guard<std::mutex> lock(commandMutex_);
        seekLocked(frame);
    }
    decodeWake_.notify_all();
    requestDisplay();
}

void SBDeck::seekLocked(uint64_t frame) {
    const uint64_t duration = durationFrames_.load(std::memory_order_acquire);
    frame = duration ? std::min(frame, duration) : frame;
    playback_.command(SBPlaybackState::Playing | SBPlaybackState::Ended);
    requestedSeek_.store(frame, std::memory_order_release);
    positionFrames_.store(frame, std::memory_order_release);
    visualStartFrame_.store(frame, std::memory_order_release);
    std::lock_guard<std::mutex> lock(presentedFrames_->mutex);
    const uint64_t previous = seekSerial_.fetch_add(1, std::memory_order_acq_rel);
    // Only a seek committing this exact hold inherits its display pose.
    if (previewActive_.load(std::memory_order_acquire)
            && heldPose_.seek == previous && heldPose_.frame == frame) {
        heldPose_.seek = previous + 1;
    } else {
        heldPose_ = {};
    }
}

void SBDeck::startPlaybackIfReadyLocked() {
    if (outputReady_ && loaded_.load(std::memory_order_acquire)
            && decodedGeneration_.load(std::memory_order_acquire)
                == generation_.load(std::memory_order_acquire)
            && decodedSeekSerial_.load(std::memory_order_acquire)
                == seekSerial_.load(std::memory_order_acquire)
            && (!decoderEnded_.load(std::memory_order_acquire)
                || decoderComplete_.load(std::memory_order_acquire))
            && (ring_.available() >= kStartThreshold
                || decoderComplete_.load(std::memory_order_acquire))) {
        playback_.start(playback_.snapshot());
    }
}

void SBDeck::setGain(float gain) {
    gainEnvelope_.set(gain);
}

uint64_t SBDeck::rampGain(float gain, double durationMs) {
    const double rate = std::max(1.0, sampleRate_.load());
    const uint64_t frames = static_cast<uint64_t>(
        std::max(1.0, durationMs * rate / 1000.0));
    return gainEnvelope_.ramp(gain, frames);
}

void SBDeck::setPreview(uint64_t frame, bool active) {
    if (active) {
        {
            std::lock_guard<std::mutex> lock(presentedFrames_->mutex);
            heldPose_ = {};
            previewFrame_.store(frame, std::memory_order_release);
            previewActive_.store(true, std::memory_order_release);
        }
        requestDisplay();
        return;
    }
    // PlayerBar republishes its coarse transport text position while
    // ordinary playback is running. Once preview is already off, those
    // updates must not wake or enqueue work on the Metal display run loop:
    // CAMetalDisplayLink and the CoreAudio presentation clock own motion.
    if (previewActive_.exchange(false, std::memory_order_acq_rel)) {
        requestDisplay();
    }
}

uint64_t SBDeck::beginPreviewHold() {
    // Never rewind behind a drawable Metal already committed. The latest
    // confirmed presentation is what the hand saw, but one latency-one
    // drawable may already be irreversible. Freezing that newest scheduled
    // source frame lets the final normal step land once and then hold;
    // selecting the older visible frame would present the queued frame and
    // visibly snap backward afterward.
    uint64_t frame = 0;
    const CFTimeInterval now = CACurrentMediaTime();
    constexpr CFTimeInterval kFreshPresentationWindow = 1.0 / 15.0;
    {
        std::lock_guard<std::mutex> lock(presentedFrames_->mutex);
        // A recent drawable can still belong to the position before a seek.
        // Keep its timing evidence, but never use it as the next drag origin.
        const uint64_t seek = seekSerial_.load(std::memory_order_acquire);
        if (presentedFrames_->latestSeek == seek
                && presentedFrames_->latestTime > 0.0
                && presentedFrames_->latestTime <= now
                && now - presentedFrames_->latestTime
                    <= kFreshPresentationWindow) {
            frame = presentedFrames_->latestFrame;
        }
        if (presentedFrames_->scheduledSeek == seek
                && presentedFrames_->scheduledTarget > 0.0
                && presentedFrames_->scheduledTarget
                    <= now + kFreshPresentationWindow
                && now - presentedFrames_->scheduledTarget
                    <= kFreshPresentationWindow) {
            if (presentedFrames_->scheduledFrame >= frame) {
                frame = presentedFrames_->scheduledFrame;
                if (scheduledPose_.mode && scheduledPose_.seek == seek) {
                    heldPose_ = scheduledPose_;
                }
            }
        }
        if (frame == 0) {
            frame = visualFrameNow();
        }
        if (heldPose_.seek != seek || heldPose_.frame != frame) {
            heldPose_ = {};
        }
        // Publish the hold before a later moving pose can be scheduled.
        previewFrame_.store(frame, std::memory_order_release);
        previewActive_.store(true, std::memory_order_release);
    }
    requestDisplay();
    return frame;
}
