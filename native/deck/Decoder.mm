#include "Deck.h"
#include "../MP3Origin.h"
#include "../CloudReadiness.h"
#import <AVFAudio/AVFAudio.h>
#import <pthread/qos.h>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <filesystem>

void SBDeck::decodeLoop() {
    AVAudioFile *file = nil;
    uint64_t activeGeneration = 0;
    uint64_t observedSeek = 0;
    uint64_t leadFrames = 0;
    uint64_t silenceRemaining = 0;
    bool seekNeeded = false;
    while (true) {
        const uint64_t wakeEpoch = decodeWake_.snapshot();
        if (stopRequested_.load(std::memory_order_acquire)) break;
        if (deviceChangeRequested_.exchange(
                false, std::memory_order_acq_rel)) {
            restartAudioUnitForDefaultDevice();
        }
        std::string path;
        uint64_t generation = 0;
        uint64_t requestedLead = 0;
        uint64_t expectedFrames = 0;
        double expectedRate = 0;
        {
            std::lock_guard<std::mutex> lock(commandMutex_);
            if (pathPending_) {
                path = pendingPath_;
                requestedLead = pendingLeadFrames_;
                expectedFrames = pendingExpectedFrames_;
                expectedRate = pendingExpectedRate_;
                generation = pendingGeneration_;
                pathPending_ = false;
            }
        }
        if (!path.empty()) {
            @autoreleasepool {
                file = nil;
                const int readiness = sbCloudReadiness(path,
                    [&] { return sbReadSourceByte(path); },
                    [&] {
                        return !decodeWake_.waitForCancellation(
                            std::chrono::seconds(3), [&] {
                                return stopRequested_.load()
                                    || generation != generation_.load();
                            });
                    });
                if (stopRequested_.load() || generation != generation_.load()) {
                    continue;
                }
                if (readiness) {
                    const std::string name = std::filesystem::path(path).filename().string();
                    const std::string message = readiness == ENEEDAUTH
                        ? "Cloud storage cannot provide " + name
                            + ". Open your cloud storage app and check its sign-in/connection, then press Play to retry."
                        : "Cannot read " + name + ": " + std::strerror(readiness);
                    std::lock_guard<std::mutex> lock(commandMutex_);
                    if (generation == generation_.load()) {
                        playback_.command(SBPlaybackState::Flags);
                        setError(-24, message.c_str());
                    }
                    continue;
                }
                NSError *error = nil;
                NSURL *url = [NSURL fileURLWithPath:
                    [NSString stringWithUTF8String:path.c_str()]];
                file = [[AVAudioFile alloc] initForReading:url error:&error];
                if (generation != generation_.load(std::memory_order_acquire)) {
                    continue;
                }
                waitForRenderIdle();
                ring_.clear();
                if (!file) {
                    const char *message = error.localizedDescription.UTF8String;
                    std::lock_guard<std::mutex> lock(commandMutex_);
                    if (generation == generation_.load()) {
                        playback_.command(SBPlaybackState::Flags);
                        setError(-20, message ? message : "Unable to open audio file");
                        loaded_.store(false, std::memory_order_release);
                    }
                    continue;
                }
                if (!requestedLead && !expectedFrames) {
                    const auto origin = sbMP3Origin(path);
                    requestedLead = origin.lead;
                    expectedFrames = origin.frames;
                    expectedRate = origin.rate;
                }
                const double rate = file.processingFormat.sampleRate;
                if (requestedLead && (expectedFrames != static_cast<uint64_t>(file.length)
                        || std::abs(expectedRate - rate) > 0.5)) {
                    std::lock_guard<std::mutex> lock(commandMutex_);
                    if (generation == generation_.load()) {
                        playback_.command(SBPlaybackState::Flags);
                        setError(-23, "MP3 decoder clock differs from its validated header");
                    }
                    file = nil;
                    continue;
                }
                leadFrames = requestedLead;
                silenceRemaining = leadFrames;
                sourceLeadFrames_.store(leadFrames, std::memory_order_release);
                waveformRevision_.fetch_add(1, std::memory_order_acq_rel);
                // Failed devices are disposed. A source retry must reopen
                // even when the sample rate happens to match the last file.
                if (!audioUnit_) {
                    startAudioUnit(rate);
                } else if (std::abs(rate - sampleRate_.load(std::memory_order_acquire)) > 0.5) {
                    AudioOutputUnitStop(audioUnit_);
                    AudioUnitUninitialize(audioUnit_);
                    activateAudioUnit(rate);
                }
                if (!audioUnit_) {
                    std::lock_guard<std::mutex> lock(commandMutex_);
                    if (generation == generation_.load()) outputFailedLocked();
                    file = nil;
                    continue;
                }
                if (generation
                        != generation_.load(std::memory_order_acquire)) {
                    continue;
                }
                {
                    std::lock_guard<std::mutex> lock(commandMutex_);
                    if (generation != generation_.load()) continue;
                    const uint64_t duration = static_cast<uint64_t>(file.length) + leadFrames;
                    const uint64_t target = std::min(requestedSeek_.load(), duration);
                    durationFrames_.store(duration, std::memory_order_release);
                    // A seek admitted while the header was opening remains
                    // the target. Readiness is published only after AV seek.
                    requestedSeek_.store(target, std::memory_order_release);
                    positionFrames_.store(target, std::memory_order_release);
                    activeGeneration = generation;
                    seekNeeded = true;
                    outputReady_ = true;
                    loaded_.store(true, std::memory_order_release);
                }
                // A paused load may have painted cues before its timeline
                // existed. Repaint when that timeline becomes authoritative,
                // without waiting for a later waveform or transport event.
                requestDisplay();
            }
        }

        if (!file || activeGeneration != generation_.load()) {
            decodeWake_.wait(wakeEpoch, false);
            continue;
        }

        uint64_t seekSerial;
        uint64_t requestedSeek;
        {
            std::lock_guard<std::mutex> lock(commandMutex_);
            seekSerial = seekSerial_.load();
            requestedSeek = requestedSeek_.load();
        }
        if (seekNeeded || seekSerial != observedSeek) {
            waitForRenderIdle();
            ring_.clear();
            file.framePosition = static_cast<AVAudioFramePosition>(
                requestedSeek > leadFrames ? requestedSeek - leadFrames : 0);
            silenceRemaining = requestedSeek < leadFrames ? leadFrames - requestedSeek : 0;
            std::lock_guard<std::mutex> lock(commandMutex_);
            if (activeGeneration != generation_.load()
                    || seekSerial != seekSerial_.load()) continue;
            decoderEnded_.store(false, std::memory_order_release);
            decoderComplete_.store(false, std::memory_order_release);
            positionFrames_.store(requestedSeek, std::memory_order_release);
            observedSeek = seekSerial;
            seekNeeded = false;
            decodedSeekSerial_.store(
                observedSeek, std::memory_order_release);
            decodedGeneration_.store(activeGeneration, std::memory_order_release);
        }

        if (ring_.freeSpace() < kDecodeChunk) {
            decodeWake_.wait(wakeEpoch,
                playback_.requested());
            continue;
        }

        if (silenceRemaining) {
            const uint32_t count = static_cast<uint32_t>(
                std::min<uint64_t>(silenceRemaining, kDecodeChunk));
            const uint64_t write = ring_.write.load(std::memory_order_relaxed);
            for (uint32_t i = 0; i < count; ++i) {
                const uint32_t index = static_cast<uint32_t>(write + i) & kRingMask;
                ring_.left[index] = ring_.right[index] = 0.0f;
            }
            std::lock_guard<std::mutex> lock(commandMutex_);
            if (activeGeneration != generation_.load()
                    || observedSeek != seekSerial_.load()) continue;
            ring_.write.store(write + count, std::memory_order_release);
            silenceRemaining -= count;
            startPlaybackIfReadyLocked();
            continue;
        }

        @autoreleasepool {
            if (file.framePosition >= file.length) {
                publishDecoderEnd(activeGeneration, observedSeek);
                decodeWake_.wait(wakeEpoch, false);
                continue;
            }
            AVAudioFrameCount requested = kDecodeChunk;
            AVAudioPCMBuffer *buffer = [[AVAudioPCMBuffer alloc]
                initWithPCMFormat:file.processingFormat
                frameCapacity:requested];
            NSError *error = nil;
            const BOOL ok = [file readIntoBuffer:buffer
                                      frameCount:requested
                                           error:&error];
            if (!ok) {
                if (file.framePosition >= file.length) {
                    publishDecoderEnd(activeGeneration, observedSeek);
                    decodeWake_.wait(wakeEpoch, false);
                    continue;
                }
                const char *message = error.localizedDescription.UTF8String;
                publishDecoderEnd(activeGeneration, observedSeek, -21,
                    message ? message : "Audio decode failed");
                decodeWake_.wait(wakeEpoch, false);
                continue;
            }
            const uint32_t count = buffer.frameLength;
            if (!count) {
                publishDecoderEnd(activeGeneration, observedSeek,
                    file.framePosition >= file.length ? 0 : -21,
                    "Audio decoder stopped before EOF");
                decodeWake_.wait(wakeEpoch, false);
                continue;
            }
            float *const *channels = buffer.floatChannelData;
            if (!channels) {
                publishDecoderEnd(activeGeneration, observedSeek, -22,
                    "Audio decoder did not provide float PCM");
                decodeWake_.wait(wakeEpoch, false);
                continue;
            }
            uint64_t write = ring_.write.load(std::memory_order_relaxed);
            const uint32_t channelCount = buffer.format.channelCount;
            for (uint32_t i = 0; i < count; ++i) {
                const uint32_t index = static_cast<uint32_t>(write + i) & kRingMask;
                ring_.left[index] = channels[0][i];
                ring_.right[index] =
                    channelCount > 1 ? channels[1][i] : channels[0][i];
            }
            std::lock_guard<std::mutex> lock(commandMutex_);
            if (activeGeneration != generation_.load()
                    || observedSeek != seekSerial_.load()) continue;
            ring_.write.store(write + count, std::memory_order_release);
            startPlaybackIfReadyLocked();
        }
    }
}

void SBDeck::publishDecoderEnd(uint64_t generation, uint64_t seek,
                       int code, const char *message) {
    std::lock_guard<std::mutex> lock(commandMutex_);
    if (generation != generation_.load() || seek != seekSerial_.load()) return;
    decoderComplete_.store(code == 0, std::memory_order_release);
    decoderEnded_.store(true, std::memory_order_release);
    if (code) {
        playback_.command(SBPlaybackState::Flags);
        setError(code, message);
    } else {
        startPlaybackIfReadyLocked();
    }
}

void SBDeck::waitForRenderIdle() {
    while (renderCallbacks_.load(std::memory_order_acquire) != 0
            && !stopRequested_.load(std::memory_order_acquire)) {
        std::this_thread::yield();
    }
}
