#include "Deck.h"
#import <mach/mach_time.h>
#include <algorithm>
#include <cmath>
#include <cstring>

double SBDeck::predictedFrame(CFTimeInterval presentationTime) const {
    const double frame = static_cast<double>(positionFrame());
    const auto playback = playback_.snapshot();
    if (!(playback & SBPlaybackState::Playing)
            || visualClockPlayback_.load(std::memory_order_acquire) != playback) {
        return frame;
    }
    uint64_t sequence = 0;
    uint64_t confirmed = 0;
    uint64_t host = 0;
    double anchor = frame;
    double clockRate = sampleRate_.load(std::memory_order_acquire);
    do {
        sequence =
            visualClockSequence_.load(std::memory_order_acquire);
        if (sequence & 1u) {
            continue;
        }
        host = visualAnchorHostTime_.load(std::memory_order_relaxed);
        anchor = visualAnchorFrame_.load(std::memory_order_relaxed);
        clockRate =
            visualEffectiveRate_.load(std::memory_order_relaxed);
        confirmed =
            visualClockSequence_.load(std::memory_order_acquire);
    } while (sequence != confirmed || (confirmed & 1u));
    if (playback_.snapshot() != playback) {
        return static_cast<double>(positionFrame());
    }
    mach_timebase_info_data_t info{};
    mach_timebase_info(&info);
    const double hostSeconds =
        host * static_cast<double>(info.numer) / info.denom / 1e9;
    // CoreAudio commonly timestamps a buffer for its future hardware
    // presentation time. Extrapolate backward from that exact point
    // instead of holding the image until the timestamp becomes "now."
    const double delta = presentationTime - hostSeconds;
    const double predicted = anchor + delta * clockRate;
    const double duration = static_cast<double>(
        durationFrames_.load(std::memory_order_acquire));
    // A future hardware timestamp may extrapolate before the launch/seek
    // point. Hold that point until audible time catches up; steady playback
    // keeps the same continuous PLL and must not jump backward on Play.
    const double start = static_cast<double>(
        visualStartFrame_.load(std::memory_order_acquire));
    return std::min(duration, std::max(start, predicted));
}

void SBDeck::updateVisualClock(uint64_t sourceFrame, uint64_t hostTime,
                               SBPlaybackState::Snapshot playback) {
    const uint64_t now = hostTime ? hostTime : mach_absolute_time();
    const double nominalRate =
        std::max(1.0, sampleRate_.load(std::memory_order_acquire));
    if (visualClockPlayback_.load(std::memory_order_acquire) != playback) {
        visualClockSequence_.fetch_add(1, std::memory_order_acq_rel);
        visualAnchorFrame_.store(
            static_cast<double>(sourceFrame), std::memory_order_relaxed);
        visualAnchorHostTime_.store(now, std::memory_order_relaxed);
        visualBaseRate_.store(nominalRate, std::memory_order_relaxed);
        visualEffectiveRate_.store(nominalRate, std::memory_order_relaxed);
        visualClockSequence_.fetch_add(1, std::memory_order_release);
        visualLastSourceFrame_.store(
            sourceFrame, std::memory_order_release);
        visualLastHostTime_.store(now, std::memory_order_release);
        visualClockPlayback_.store(playback, std::memory_order_release);
        return;
    }
    const uint64_t anchorHost =
        visualAnchorHostTime_.load(std::memory_order_acquire);
    const double anchorFrame =
        visualAnchorFrame_.load(std::memory_order_acquire);
    const double effectiveRate =
        visualEffectiveRate_.load(std::memory_order_acquire);
    const uint64_t lastHost =
        visualLastHostTime_.load(std::memory_order_acquire);
    const uint64_t lastSource =
        visualLastSourceFrame_.load(std::memory_order_acquire);
    mach_timebase_info_data_t info{};
    mach_timebase_info(&info);
    const double secondsPerTick =
        static_cast<double>(info.numer) / info.denom / 1e9;
    const double anchorElapsed = (
        static_cast<double>(now)
        - static_cast<double>(anchorHost)) * secondsPerTick;
    const double expected =
        anchorFrame + anchorElapsed * effectiveRate;
    const double error = static_cast<double>(sourceFrame) - expected;
    const double observationSeconds =
        now > lastHost ? (now - lastHost) * secondsPerTick : 0.0;
    double baseRate =
        visualBaseRate_.load(std::memory_order_acquire);
    if (observationSeconds > 0.0 && sourceFrame >= lastSource) {
        const double observedRate =
            (sourceFrame - lastSource) / observationSeconds;
        // CoreAudio's presentation timestamps expose the output device's
        // real clock. Follow that clock with a half-second low-pass so
        // scheduling noise cannot modulate the visual velocity.
        const double boundedRate = std::clamp(
            observedRate, nominalRate * 0.995, nominalRate * 1.005);
        const double alpha =
            1.0 - std::exp(-observationSeconds / 0.5);
        baseRate += (boundedRate - baseRate) * alpha;
    }
    // Remove phase error by an inaudibly small velocity bias rather than
    // changing position at an audio callback boundary. The old hard
    // correction could jump almost half a Retina pixel at maximum zoom.
    const double phaseRate = std::clamp(
        error * 3.0, -nominalRate * 0.00075,
        nominalRate * 0.00075);
    const double nextRate = baseRate + phaseRate;

    // Rebase at the already-predicted position: position is continuous
    // while the PLL changes only its slope. A sequence lock lets the
    // display thread consume the four clock values as one coherent state
    // without placing a mutex on CoreAudio's real-time callback.
    visualClockSequence_.fetch_add(1, std::memory_order_acq_rel);
    visualAnchorFrame_.store(expected, std::memory_order_relaxed);
    visualAnchorHostTime_.store(now, std::memory_order_relaxed);
    visualBaseRate_.store(baseRate, std::memory_order_relaxed);
    visualEffectiveRate_.store(nextRate, std::memory_order_relaxed);
    visualClockSequence_.fetch_add(1, std::memory_order_release);
    visualLastSourceFrame_.store(sourceFrame, std::memory_order_release);
    visualLastHostTime_.store(now, std::memory_order_release);
}

OSStatus SBDeck::renderCallback(
    void *refCon,
    AudioUnitRenderActionFlags *,
    const AudioTimeStamp *timestamp,
    UInt32,
    UInt32 frames,
    AudioBufferList *data) {
    return static_cast<SBDeck *>(refCon)->render(timestamp, frames, data);
}

OSStatus SBDeck::render(
    const AudioTimeStamp *timestamp,
    UInt32 frames,
    AudioBufferList *data) {
    renderCallbacks_.fetch_add(1, std::memory_order_acq_rel);
    for (UInt32 i = 0; i < data->mNumberBuffers; ++i) {
        std::memset(data->mBuffers[i].mData, 0,
                    data->mBuffers[i].mDataByteSize);
    }
    gainEnvelope_.begin();
    const auto playback = playback_.snapshot();
    if (!(playback & SBPlaybackState::Playing)
            || data->mNumberBuffers < 2) {
        // EOF stops transport, but a clickless transition can still own a
        // gain envelope. Finish it against the silent output clock so its
        // completion does not wait for another song to supply PCM.
        if (playback & SBPlaybackState::Ended) gainEnvelope_.silence(frames);
        else gainEnvelope_.silence_tail(frames);
        renderCallbacks_.fetch_sub(1, std::memory_order_acq_rel);
        return noErr;
    }
    const uint64_t generation = generation_.load(std::memory_order_acquire);
    const uint64_t seek = seekSerial_.load(std::memory_order_acquire);
    const uint64_t duration = durationFrames_.load(std::memory_order_acquire);
    if (!loaded_.load(std::memory_order_acquire)
            || decodedGeneration_.load(std::memory_order_acquire) != generation
            || decodedSeekSerial_.load(std::memory_order_acquire) != seek
            || playback_.snapshot() != playback) {
        gainEnvelope_.silence_tail(frames);
        renderCallbacks_.fetch_sub(1, std::memory_order_acq_rel);
        return noErr;
    }
    const uint64_t available = ring_.available();
    const uint32_t count = static_cast<uint32_t>(
        std::min<uint64_t>(frames, available));
    const uint64_t startPosition =
        positionFrames_.load(std::memory_order_acquire);
    float *left = static_cast<float *>(data->mBuffers[0].mData);
    float *right = static_cast<float *>(data->mBuffers[1].mData);
    uint64_t read = ring_.read.load(std::memory_order_relaxed);
    for (uint32_t i = 0; i < count; ++i) {
        const float gain = gainEnvelope_.sample();
        const uint32_t index = static_cast<uint32_t>(read + i) & kRingMask;
        left[i] = ring_.left[index] * gain;
        right[i] = ring_.right[index] * gain;
    }
    gainEnvelope_.silence_tail(frames - count);
    gainEnvelope_.finish();
    ring_.read.store(read + count, std::memory_order_release);
    const uint64_t position = startPosition + count;
    const bool current = generation == generation_.load(std::memory_order_acquire)
        && seek == seekSerial_.load(std::memory_order_acquire);
    if (current) {
        auto expected = startPosition;
        positionFrames_.compare_exchange_strong(expected, position,
            std::memory_order_acq_rel, std::memory_order_acquire);
    }
    // Anchor to CoreAudio's presentation host time when it supplies one.
    // Falling back to callback-entry mach time is safe, but the timestamp
    // removes callback scheduling jitter from the display clock.
    const uint64_t hostTime = (
        timestamp
        && (timestamp->mFlags & kAudioTimeStampHostTimeValid))
        ? timestamp->mHostTime : mach_absolute_time();
    if (count && current && playback_.snapshot() == playback) {
        updateVisualClock(startPosition, hostTime, playback);
    }
    if (count < frames && !decoderEnded_.load(std::memory_order_acquire)) {
        underruns_.fetch_add(1, std::memory_order_relaxed);
    }
    if (current && decoderComplete_.load(std::memory_order_acquire)
            && ((duration && position >= duration) || ring_.available() == 0)) {
        playback_.finish(playback);
    }
    decodeWake_.notify_one();
    renderCallbacks_.fetch_sub(1, std::memory_order_acq_rel);
    return noErr;
}

OSStatus SBDeck::deviceChanged(
    AudioObjectID,
    UInt32,
    const AudioObjectPropertyAddress *,
    void *clientData) {
    auto *deck = static_cast<SBDeck *>(clientData);
    deck->deviceChangeRequested_.store(true, std::memory_order_release);
    deck->decodeWake_.notify_all();
    return noErr;
}

void SBDeck::installDeviceListener() {
    AudioObjectPropertyAddress address{
        kAudioHardwarePropertyDefaultOutputDevice,
        kAudioObjectPropertyScopeGlobal,
        kAudioObjectPropertyElementMain,
    };
    AudioObjectAddPropertyListener(
        kAudioObjectSystemObject, &address, deviceChanged, this);
}

void SBDeck::removeDeviceListener() {
    AudioObjectPropertyAddress address{
        kAudioHardwarePropertyDefaultOutputDevice,
        kAudioObjectPropertyScopeGlobal,
        kAudioObjectPropertyElementMain,
    };
    AudioObjectRemovePropertyListener(
        kAudioObjectSystemObject, &address, deviceChanged, this);
}

void SBDeck::restartAudioUnitForDefaultDevice() {
    uint64_t generation;
    {
        std::lock_guard<std::mutex> lock(commandMutex_);
        generation = generation_.load();
        playback_.command(SBPlaybackState::Playing);
        // The GUI can issue Play while CoreAudio is rebuilding the unit.
        // Withhold readiness until the new output can consume samples.
        outputReady_ = false;
    }
    stopAudioUnit();
    const bool ready = startAudioUnit(sampleRate_.load(std::memory_order_acquire));
    std::lock_guard<std::mutex> lock(commandMutex_);
    outputReady_ = ready;
    if (generation != generation_.load() || pathPending_) return;
    if (!ready) {
        outputFailedLocked();
        return;
    }
    startPlaybackIfReadyLocked();
}

void SBDeck::outputFailedLocked() {
    outputReady_ = false;
    playback_.command(SBPlaybackState::Flags);
    loaded_.store(false, std::memory_order_release);
    setError(-25, "Audio output unavailable. Check the output device and press Play to retry.");
}

bool SBDeck::startAudioUnit(double sampleRate) {
    AudioComponentDescription description{};
    description.componentType = kAudioUnitType_Output;
    description.componentSubType = kAudioUnitSubType_DefaultOutput;
    description.componentManufacturer = kAudioUnitManufacturer_Apple;
    AudioComponent component = AudioComponentFindNext(nullptr, &description);
    if (!component
            || AudioComponentInstanceNew(component, &audioUnit_) != noErr) {
        audioUnit_ = nullptr;
        return false;
    }
    AURenderCallbackStruct callback{renderCallback, this};
    if (AudioUnitSetProperty(audioUnit_, kAudioUnitProperty_SetRenderCallback,
                             kAudioUnitScope_Input, 0, &callback, sizeof(callback)) != noErr) {
        stopAudioUnit();
        return false;
    }
    return activateAudioUnit(sampleRate);
}

bool SBDeck::activateAudioUnit(double sampleRate) {
    if (!configureAudioUnit(sampleRate)
            || AudioUnitInitialize(audioUnit_) != noErr
            || AudioOutputUnitStart(audioUnit_) != noErr) {
        stopAudioUnit();
        return false;
    }
    return true;
}

bool SBDeck::configureAudioUnit(double sampleRate) {
    if (!audioUnit_) {
        return false;
    }
    AudioStreamBasicDescription format{};
    format.mSampleRate = sampleRate;
    format.mFormatID = kAudioFormatLinearPCM;
    format.mFormatFlags = static_cast<AudioFormatFlags>(
        kAudioFormatFlagsNativeFloatPacked)
        | static_cast<AudioFormatFlags>(kAudioFormatFlagIsNonInterleaved);
    format.mBytesPerPacket = sizeof(float);
    format.mFramesPerPacket = 1;
    format.mBytesPerFrame = sizeof(float);
    format.mChannelsPerFrame = 2;
    format.mBitsPerChannel = 32;
    const OSStatus status = AudioUnitSetProperty(
        audioUnit_, kAudioUnitProperty_StreamFormat,
        kAudioUnitScope_Input, 0, &format, sizeof(format));
    if (status != noErr) {
        return false;
    }
    sampleRate_.store(sampleRate, std::memory_order_release);
    return true;
}

void SBDeck::stopAudioUnit() {
    if (!audioUnit_) {
        return;
    }
    AudioOutputUnitStop(audioUnit_);
    AudioUnitUninitialize(audioUnit_);
    AudioComponentInstanceDispose(audioUnit_);
    audioUnit_ = nullptr;
}
