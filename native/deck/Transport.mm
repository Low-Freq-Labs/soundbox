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
        requestedSeek_.store(0, std::memory_order_release);
        positionFrames_.store(0, std::memory_order_release);
        durationFrames_.store(0, std::memory_order_release);
        loaded_.store(false, std::memory_order_release);
        visualClockValid_.store(false, std::memory_order_release);
        const uint64_t generation =
            generation_.fetch_add(1, std::memory_order_acq_rel) + 1;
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
        visualClockValid_.store(false, std::memory_order_release);
        startPlaybackIfReadyLocked();
    }
    decodeWake_.notify_all();
    requestDisplay();
}

void SBDeck::pause() {
    {
        std::lock_guard<std::mutex> lock(commandMutex_);
        playback_.command(SBPlaybackState::Requested | SBPlaybackState::Playing);
        visualClockValid_.store(false, std::memory_order_release);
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
    visualClockValid_.store(false, std::memory_order_release);
    seekSerial_.fetch_add(1, std::memory_order_acq_rel);
}

void SBDeck::startPlaybackIfReadyLocked() {
    if (loaded_.load(std::memory_order_acquire)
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
        previewFrame_.store(frame, std::memory_order_release);
        previewActive_.store(true, std::memory_order_release);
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
        if (presentedFrames_->latestTime > 0.0
                && presentedFrames_->latestTime <= now
                && now - presentedFrames_->latestTime
                    <= kFreshPresentationWindow) {
            frame = presentedFrames_->latestFrame;
        }
        if (presentedFrames_->scheduledTarget > 0.0
                && presentedFrames_->scheduledTarget
                    <= now + kFreshPresentationWindow
                && now - presentedFrames_->scheduledTarget
                    <= kFreshPresentationWindow) {
            if (presentedFrames_->scheduledFrame >= frame) {
                frame = presentedFrames_->scheduledFrame;
            }
        }
    }
    if (frame == 0) {
        frame = visualFrameNow();
    }
    previewFrame_.store(frame, std::memory_order_release);
    previewActive_.store(true, std::memory_order_release);
    requestDisplay();
    return frame;
}
