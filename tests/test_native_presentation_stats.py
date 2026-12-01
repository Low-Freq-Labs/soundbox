"""Compile the real presentation accumulator; no AppKit, audio or devices."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class PresentationStatistics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.area = tempfile.TemporaryDirectory(prefix='sb-presentation-stats-')
        cls.addClassCleanup(cls.area.cleanup)
        root = Path(cls.area.name)
        source = root / 'probe.cpp'
        cls.binary = root / 'probe'
        source.write_text(r'''
#include "PresentedFrameState.h"
#include <cassert>
#include <chrono>
#include <condition_variable>
#include <functional>
#include <string>
#include <thread>
using namespace std::chrono_literals;

struct BoundaryMutex {
    std::mutex inner;
    std::function<void()> afterUnlock;
    void lock() { inner.lock(); }
    void unlock() { inner.unlock(); if (afterUnlock) afterUnlock(); }
};

struct PauseAtUnlock {
    std::mutex mutex;
    std::condition_variable changed;
    std::thread::id pausedThread;
    bool paused = false;
    bool resume = false;
    void stop() {
        if (std::this_thread::get_id() != pausedThread) return;
        std::unique_lock<std::mutex> lock(mutex);
        if (paused) return;
        paused = true;
        changed.notify_all();
        assert(changed.wait_for(lock, 2s, [&] { return resume; }));
    }
    void wait() {
        std::unique_lock<std::mutex> lock(mutex);
        assert(changed.wait_for(lock, 2s, [&] { return paused; }));
    }
    void release() {
        { std::lock_guard<std::mutex> lock(mutex); resume = true; }
        changed.notify_all();
    }
};

using Frames = SBPresentedFrameState<BoundaryMutex>;
void exact(const SBPresentationStatistics &stats) {
    assert(stats.count == 3);
    assert(stats.firstTimeNs == 10000000);
    assert(stats.lastTimeNs == 30000000);
    assert(stats.maxGapNs == 10000000);  // Independent 10,20,30ms timeline.
    assert(stats.averageFps() == 100.0);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    const std::string test = argv[1];
    Frames frames;
    frames.generation = 7;
    if (test == "concurrent") {
        PauseAtUnlock boundary;
        frames.mutex.afterUnlock = [&] { boundary.stop(); };
        std::thread first([&] {
            boundary.pausedThread = std::this_thread::get_id();
            frames.recordPresentation(7, 1, .01, .01);
        });
        boundary.wait();
        const auto atUnlock = frames.statisticsSnapshot();
        // The second callback can run after the first admits/releases its lock,
        // while the first handler has not returned to Metal yet.
        frames.recordPresentation(7, 2, .02, .02);
        boundary.release();
        first.join();
        frames.recordPresentation(7, 3, .03, .03);
        assert(atUnlock.count == 1 && atUnlock.lastTimeNs == 10000000);
        exact(frames.statisticsSnapshot());
    } else if (test == "reset") {
        PauseAtUnlock boundary;
        frames.mutex.afterUnlock = [&] { boundary.stop(); };
        std::thread first([&] {
            boundary.pausedThread = std::this_thread::get_id();
            frames.recordPresentation(7, 1, .01, .01);
        });
        boundary.wait();
        frames.resetStatistics(.015);
        boundary.release();
        first.join();
        const auto empty = frames.statisticsSnapshot();
        assert(empty.count == 0 && empty.firstTimeNs == 0 && empty.lastTimeNs == 0);
        assert(empty.maxGapNs == 0 && empty.errorCount == 0);
        // A late handler for an earlier actual presentation cannot reenter
        // the new statistics window, even if its track generation still matches.
        frames.recordPresentation(7, 2, .012, .012);
        assert(frames.latestFrame == 2);
        assert(frames.statisticsSnapshot().count == 0);
        frames.recordPresentation(7, 3, .02, .02);
        frames.recordPresentation(7, 4, .03, .03);
        const auto fresh = frames.statisticsSnapshot();
        assert(fresh.count == 2 && fresh.firstTimeNs == 20000000);
        assert(fresh.lastTimeNs == 30000000 && fresh.maxGapNs == 10000000);
        assert(fresh.averageFps() == 100.0);
    } else if (test == "generation") {
        frames.recordPresentation(7, 1, .01, .009);
        frames.recordPresentation(6, 99, .04, .04);
        frames.recordPresentation(7, 99, .005, .005);
        frames.recordPresentation(7, 99, 0, .01);
        frames.recordPresentation(7, 99, NAN, .01);
        frames.recordPresentation(7, 99, INFINITY, .01);
        assert(frames.latestFrame == 1 && frames.statisticsSnapshot().count == 1);
        frames.recordPresentation(7, 2, .02, .022);
        frames.recordPresentation(7, 3, .03, .03);
        const auto stats = frames.statisticsSnapshot();
        exact(stats);
        assert(stats.errorCount == 3 && stats.errorSumUs == -1000);
        assert(stats.errorSumSqUs == 5000000 && stats.errorMaxAbsUs == 2000);
    } else if (test == "snapshot") {
        // A detached snapshot cannot change underneath a caller computing FPS
        // while the display thread publishes the next complete observation.
        frames.recordPresentation(7, 1, .01, .01);
        frames.recordPresentation(7, 2, .02, .02);
        auto snapshot = frames.statisticsSnapshot();
        std::thread next([&] { frames.recordPresentation(7, 3, .03, .03); });
        next.join();
        assert(snapshot.count == 2 && snapshot.lastTimeNs == 20000000);
        assert(snapshot.averageFps() == 100.0);
        exact(frames.statisticsSnapshot());
    } else {
        return 2;
    }
}
''')
        subprocess.run(['c++', '-std=c++20', '-pthread', '-Wall', '-Wextra', '-Werror',
                        '-I', str(Path(__file__).resolve().parents[1] / 'native'),
                        str(source), '-o', str(cls.binary)],
                       check=True, capture_output=True, text=True)

    def run_probe(self, name):
        subprocess.run([str(self.binary), name], check=True, timeout=10,
                       capture_output=True, text=True)

    def test_concurrent_callbacks_publish_complete_ordered_statistics(self):
        self.run_probe('concurrent')

    def test_reset_fences_callback_completion_and_older_presentations(self):
        self.run_probe('reset')

    def test_generation_order_and_invalid_timestamps_preserve_actual_evidence(self):
        self.run_probe('generation')

    def test_snapshot_retains_one_complete_observation(self):
        self.run_probe('snapshot')


class PresentationSnapshotBinding(unittest.TestCase):
    def test_older_abi9_library_without_snapshot_is_unavailable_and_actionable(self):
        from unittest import mock
        from desktop import native_deck

        library = mock.MagicMock()
        library.sb_deck_abi_version.return_value = 9
        library.sb_deck_is_supported.return_value = 1
        del library.sb_deck_display_stats
        with (mock.patch.object(native_deck, 'native_library_path', return_value=Path('/synthetic/deck')),
              mock.patch.object(native_deck.QGuiApplication, 'instance', return_value=object()),
              mock.patch.object(native_deck.QGuiApplication, 'platformName', return_value='cocoa'),
              mock.patch.object(native_deck.ctypes, 'CDLL', return_value=library)):
            self.assertFalse(native_deck.native_available())
            with self.assertRaisesRegex(RuntimeError, 'rebuild the native library'):
                native_deck._bind(Path('/synthetic/deck'))

    def test_current_snapshot_capability_binds_real_ctypes_outputs_in_one_call(self):
        import ctypes
        from types import SimpleNamespace
        from unittest import mock
        from desktop import native_deck

        calls, admitted = [], [True]
        prototype = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double))

        def snapshot(handle, count, fps, gap):
            calls.append(handle)
            if not admitted[0]:
                return 0
            count[0], fps[0], gap[0] = 3, 100.0, 10.0
            return 1

        library = mock.MagicMock()
        library.sb_deck_abi_version.return_value = 9
        library.sb_deck_is_supported.return_value = 1
        library.sb_deck_display_stats = prototype(snapshot)
        with (mock.patch.object(native_deck, 'native_library_path', return_value=Path('/synthetic/deck')),
              mock.patch.object(native_deck.QGuiApplication, 'instance', return_value=object()),
              mock.patch.object(native_deck.QGuiApplication, 'platformName', return_value='cocoa'),
              mock.patch.object(native_deck.ctypes, 'CDLL', return_value=library)):
            self.assertTrue(native_deck.native_available())
            self.assertIs(native_deck._bind(Path('/synthetic/deck')), library)
            backend = SimpleNamespace(_handle=77, _lib=library)
            self.assertEqual(native_deck.NativeDeckBackend.diagnostic_display_stats(backend),
                             (3, 100.0, 10.0))
            self.assertEqual(calls, [77])
            library.sb_deck_display_callback_count.assert_not_called()
            library.sb_deck_display_average_fps.assert_not_called()
            library.sb_deck_display_max_gap_ms.assert_not_called()
            admitted[0] = False
            self.assertEqual(native_deck.NativeDeckBackend.diagnostic_display_stats(backend),
                             (0, 0.0, 0.0))
            backend._handle = 0
            self.assertEqual(native_deck.NativeDeckBackend.diagnostic_display_stats(backend),
                             (0, 0.0, 0.0))
            self.assertEqual(calls, [77, 77])
