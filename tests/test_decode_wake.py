"""Exercise decoder wake, transport ownership and gain envelopes without AppKit."""
import subprocess
import tempfile
import unittest
from pathlib import Path


class DecoderWakeRaces(unittest.TestCase):
    def test_control_epochs_park_resume_and_cannot_lose_commands(self):
        source = r'''
#include "DecodeWake.h"
#include <cassert>
#include <future>
#include <thread>
using namespace std::chrono_literals;
int main() {
    SBDecodeWake wake;
    // A control command between the state observation and wait must return
    // without sleeping. This also models shutdown before wait registration.
    for (int i = 0; i < 1000; ++i) {
        auto observed = wake.snapshot();
        wake.notify_all();
        wake.wait(observed, false);
    }
    assert(wake.waitReturns() == 0);
    for (int i = 0; i < 100; ++i) {
        auto observed = wake.snapshot();
        std::promise<void> entered;
        auto ready = entered.get_future();
        auto parked = std::async(std::launch::async, [&] {
            entered.set_value();
            wake.wait(observed, false);
        });
        ready.wait();
        wake.notify_all();
        assert(parked.wait_for(1s) == std::future_status::ready);
        parked.get();
    }
    auto observed = wake.snapshot();
    auto parked = std::async(std::launch::async, [&] { wake.wait(observed, false); });
    // Audio-consumer notifications and spurious wakeups cannot revive idle work.
    for (int i = 0; i < 10; ++i) wake.notify_one();
    assert(parked.wait_for(40ms) == std::future_status::timeout);
    auto before = wake.waitReturns();
    wake.notify_all();
    assert(parked.wait_for(1s) == std::future_status::ready);
    parked.get();
    assert(wake.waitReturns() == before + 1);
    // Active playback retains its refill fallback even with no notification.
    before = wake.waitReturns();
    wake.wait(wake.snapshot(), true);
    assert(wake.waitReturns() == before + 1);
    // A cancelled cloud read uses the same notification without changing its
    // retry deadline or allowing play/pause to masquerade as cancellation.
    std::atomic<bool> cancelled{false};
    auto cloud = std::async(std::launch::async, [&] {
        return wake.waitForCancellation(3s, [&] { return cancelled.load(); });
    });
    wake.notify_all();
    assert(cloud.wait_for(20ms) == std::future_status::timeout);
    cancelled.store(true);
    wake.notify_all();
    assert(cloud.wait_for(1s) == std::future_status::ready);
    assert(cloud.get());
}
'''
        with tempfile.TemporaryDirectory(prefix='sb-decode-wake-') as area:
            path = Path(area)
            (path / 'wait.cpp').write_text(source)
            subprocess.run(['c++', '-std=c++20', '-pthread', '-Wall', '-Wextra', '-Werror',
                            '-I', str(Path(__file__).resolve().parents[1] / 'native'),
                            str(path / 'wait.cpp'), '-o', str(path / 'wait')],
                           check=True, capture_output=True, text=True)
            subprocess.run([str(path / 'wait')], check=True, timeout=10)

class PlaybackCommandOwnership(unittest.TestCase):
    def test_late_start_end_and_envelope_work_cannot_retire_newer_commands(self):
        source = r'''
#include "PlaybackState.h"
#include "GainEnvelope.h"
#include <cassert>
#include <cmath>
#include <thread>
int main() {
    SBPlaybackState state;
    using S = SBPlaybackState;
    for (auto newer : {S::Requested | S::Playing, S::Playing | S::Ended, S::Flags}) {
        state.command(S::Flags, S::Requested);
        const auto waiting = state.snapshot();
        state.command(newer);
        const auto after = state.snapshot();
        assert(!state.start(waiting));
        assert(state.snapshot() == after);
        state.command(S::Flags, S::Requested);
        assert(state.start(state.snapshot()));
        const auto running = state.snapshot();
        state.command(newer);
        const auto replaced = state.snapshot();
        assert(!state.finish(running));
        assert(state.snapshot() == replaced);
    }
    state.command(S::Flags, S::Requested);
    assert(state.start(state.snapshot()));
    const auto running = state.snapshot();
    assert(state.finish(running));
    assert(!state.finish(running));
    assert(state.ended() && !state.playing() && !state.requested());

    SBGainEnvelope envelope;
    envelope.set(0);
    auto coalesced = envelope.ramp(1, 4);
    envelope.begin();
    assert(envelope.sample() == 0);
    envelope.silence(4);
    assert(envelope.completed() == coalesced);
    auto zero = envelope.set(0);
    envelope.begin();
    assert(envelope.completed() == zero);
    auto old = envelope.ramp(1, 4);
    envelope.begin();
    assert(envelope.sample() == 0);
    assert(envelope.sample() == .25f);
    // Publication while the old block is in flight cannot overwrite pending
    // progress or acknowledge the new command using the old block's remainder.
    auto latest = envelope.ramp(0, 1000);
    assert(envelope.sample() == .5f);
    assert(envelope.sample() == .75f);
    envelope.finish();
    assert(envelope.completed() == old);
    envelope.begin();
    envelope.silence(999);
    assert(envelope.completed() == old);
    envelope.silence(1);
    assert(envelope.completed() == latest);
    auto replaced = envelope.ramp(1, 4);
    envelope.begin();
    auto direct = envelope.set(0);
    envelope.silence(4);
    assert(envelope.completed() == replaced);
    envelope.begin();
    assert(envelope.completed() == direct);
    assert(envelope.sample() == 0);
    // A released cue can be waiting on a seek/refill with no PCM to render.
    // The silent callback clock must finish its fade out, so pause/return is
    // not delayed until that decoder happens to produce another sample.
    envelope.set(1);
    envelope.begin();
    auto released = envelope.ramp(0, 132);
    envelope.begin();
    envelope.silence_tail(64);
    assert(envelope.completed() < released);
    envelope.silence_tail(64);
    assert(envelope.completed() < released);
    envelope.silence_tail(4);
    assert(envelope.completed() == released);
    assert(envelope.sample() == 0);
    // Silent partial/empty buffers cannot consume an incoming attack. The
    // first real PCM sample must still start at zero after refill completes.
    auto attack = envelope.ramp(1, 4);
    envelope.begin();
    envelope.silence_tail(4096);
    assert(envelope.completed() < attack);
    assert(envelope.sample() == 0);
    assert(envelope.sample() == .25f);
    assert(envelope.sample() == .5f);
    assert(envelope.sample() == .75f);
    envelope.finish();
    assert(envelope.completed() == attack);
    // A new attack superseding an unfinished silent release must not inherit
    // the old tail's completion or be consumed by the remaining silent block.
    auto abandoned_release = envelope.ramp(0, 132);
    envelope.begin();
    envelope.silence_tail(64);
    auto retrigger = envelope.ramp(1, 4);
    envelope.begin();
    envelope.silence_tail(4096);
    assert(envelope.completed() < abandoned_release);
    assert(envelope.completed() < retrigger);
    for (int i = 0; i < 4; ++i) envelope.sample();
    envelope.finish();
    assert(envelope.completed() == retrigger);
    // Full PCM callbacks have no silent remainder. A zero-length tail must
    // preserve the last gain sample exactly for a following command's start.
    envelope.set(1);
    envelope.begin();
    envelope.ramp(0, 4);
    envelope.begin();
    assert(envelope.sample() == 1);
    envelope.silence_tail(0);
    envelope.ramp(1, 4);
    envelope.begin();
    assert(envelope.sample() == 1);
    // Concurrent publication never moves completion backwards or acknowledges
    // a command the sole consumer has not accepted.
    std::atomic<bool> done{false};
    std::thread writer([&] {
        for (int i = 0; i < 10000; ++i) envelope.ramp((i % 2) ? 0 : 1, 1000);
        done.store(true);
    });
    uint64_t completed = envelope.completed();
    while (!done.load()) {
        envelope.begin();
        envelope.silence(64);
        assert(envelope.completed() >= completed);
        completed = envelope.completed();
    }
    writer.join();
    latest = envelope.ramp(0, 1000);
    envelope.begin();
    envelope.silence(999);
    assert(envelope.completed() < latest);
    envelope.silence(1);
    assert(envelope.completed() == latest);
}
'''
        with tempfile.TemporaryDirectory(prefix='sb-playback-control-') as area:
            path = Path(area)
            (path / 'control.cpp').write_text(source)
            subprocess.run(['c++', '-std=c++20', '-pthread', '-Wall', '-Wextra', '-Werror',
                            '-I', str(Path(__file__).resolve().parents[1] / 'native'),
                            str(path / 'control.cpp'), '-o', str(path / 'control')],
                           check=True, capture_output=True, text=True)
            subprocess.run([str(path / 'control')], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
