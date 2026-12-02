#pragma once

#include <atomic>
#include <cstdint>

// Commands advance the same word that the realtime consumer uses for EOF.
// A callback from an older Play must not clear a newer pause/seek/source intent.
class SBPlaybackState {
public:
    using Snapshot = uint64_t;
    static constexpr Snapshot Requested = 1;
    static constexpr Snapshot Playing = 2;
    static constexpr Snapshot Ended = 4;
    static constexpr Snapshot Flags = Requested | Playing | Ended;

    Snapshot snapshot() const { return state_.load(std::memory_order_acquire); }
    bool requested() const { return snapshot() & Requested; }
    bool playing() const { return snapshot() & Playing; }
    bool ended() const { return snapshot() & Ended; }

    void command(Snapshot clear, Snapshot set = 0) {
        auto old = snapshot();
        while (!state_.compare_exchange_weak(old,
                ((old & ~Flags) + Flags + 1) | ((old & Flags & ~clear) | set),
                std::memory_order_acq_rel, std::memory_order_acquire)) {}
    }

    bool start(Snapshot observed) {
        if (!(observed & Requested) || (observed & (Playing | Ended))) return false;
        return state_.compare_exchange_strong(observed, observed | Playing,
            std::memory_order_acq_rel, std::memory_order_acquire);
    }

    bool finish(Snapshot observed) {
        if (!(observed & Playing)) return false;
        return state_.compare_exchange_strong(observed, (observed & ~Flags) | Ended,
            std::memory_order_acq_rel, std::memory_order_acquire);
    }

private:
    static_assert(std::atomic<Snapshot>::is_always_lock_free);
    std::atomic<Snapshot> state_{0};
};
