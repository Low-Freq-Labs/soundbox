#pragma once

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <mutex>

// Control publishes immutable envelope commands. Only the audio consumer owns
// progress: a late callback cannot overwrite or complete a newer command.
class SBGainEnvelope {
public:
    uint64_t set(float gain) { return publish(gain, 0); }
    uint64_t ramp(float gain, uint64_t frames) { return publish(gain, frames); }
    uint64_t completed() const { return completed_.load(std::memory_order_acquire); }

    // One nonblocking observation per callback. A concurrent publication keeps
    // the preceding envelope for this block; the next callback sees the command.
    void begin() noexcept {
        const uint64_t sequence = sequence_.load(std::memory_order_acquire);
        if ((sequence & 1) || sequence / 2 == active_) return;
        const float target = target_.load(std::memory_order_acquire);
        const uint64_t frames = frames_.load(std::memory_order_acquire);
        const uint64_t reset = resetSerial_.load(std::memory_order_acquire);
        const float resetGain = resetGain_.load(std::memory_order_acquire);
        if (sequence != sequence_.load(std::memory_order_acquire)) return;
        active_ = sequence / 2;
        // set(0), play, ramp(volume) commonly arrive in one GUI turn. Carry
        // the unapplied hard reset through coalescing so the fade starts muted.
        if (reset != appliedReset_) {
            gain_ = resetGain;
            appliedReset_ = reset;
        }
        start_ = gain_;
        destination_ = target;
        total_ = std::max<uint64_t>(1, frames);
        remaining_ = frames;
        finish();
    }

    float sample() noexcept {
        if (remaining_) {
            gain_ = start_ + (destination_ - start_)
                * (1.0f - static_cast<float>(remaining_) / total_);
            --remaining_;
        } else {
            gain_ = destination_;
        }
        return gain_;
    }

    void silence(uint64_t frames) noexcept {
        remaining_ -= std::min(remaining_, frames);
        gain_ = start_ + (destination_ - start_)
            * (1.0f - static_cast<float>(remaining_) / total_);
        finish();
    }

    // Cue release may arrive while a seek/refill has already silenced PCM.
    // Its fade-to-zero still owns a bounded audio-clock tail. A pending attack
    // must instead retain its zero start until actual samples are available.
    void silence_tail(uint64_t frames) noexcept {
        if (frames && destination_ == 0.0f) silence(frames);
    }

    void finish() noexcept {
        if (!remaining_) {
            gain_ = destination_;
            completed_.store(active_, std::memory_order_release);
        }
    }

private:
    static_assert(std::atomic<uint64_t>::is_always_lock_free);
    static_assert(std::atomic<float>::is_always_lock_free);
    uint64_t publish(float gain, uint64_t frames) {
        std::lock_guard<std::mutex> lock(writer_);
        sequence_.fetch_add(1, std::memory_order_acq_rel);
        target_.store(std::clamp(gain, 0.0f, 1.0f), std::memory_order_release);
        frames_.store(frames, std::memory_order_release);
        if (!frames) {
            resetGain_.store(std::clamp(gain, 0.0f, 1.0f), std::memory_order_release);
            resetSerial_.store((sequence_.load() + 1) / 2, std::memory_order_release);
        }
        return (sequence_.fetch_add(1, std::memory_order_acq_rel) + 1) / 2;
    }

    std::mutex writer_;
    std::atomic<uint64_t> sequence_{0};
    std::atomic<float> target_{0.9f};
    std::atomic<uint64_t> frames_{0};
    std::atomic<uint64_t> completed_{0};
    std::atomic<uint64_t> resetSerial_{0};
    std::atomic<float> resetGain_{0.9f};
    // Accessed exclusively by the serialized CoreAudio render callback.
    uint64_t active_ = 0;
    uint64_t appliedReset_ = 0;
    uint64_t total_ = 1;
    uint64_t remaining_ = 0;
    float gain_ = 0.9f;
    float start_ = 0.9f;
    float destination_ = 0.9f;
};
