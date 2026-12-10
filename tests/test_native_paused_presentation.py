"""Actual presentation, dirty epochs and bounded hidden-surface retry ownership."""
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
UNIT = r'''
#include "PausedPresentation.h"
#include <cstdio>
#include <cstdlib>
#include <functional>
#include <future>
#include <memory>
#include <string>
#include <thread>

using State = SBPausedPresentation;
using Action = State::Action;
void require(bool condition, int line) {
    if (!condition) {
        std::fprintf(stderr, "paused presentation failed at line %d\n", line);
        std::exit(1);
    }
}
#define CHECK(expression) require((expression), __LINE__)

State::Ticket submit(State &state, double now = 1.0, double target = 1.04,
                     bool continuous = false) {
    const auto decision = state.beginDraw(continuous, now);
    CHECK(decision.action == Action::Draw);
    state.submitted(decision.ticket, now, target);
    return decision.ticket;
}

int main(int argc, const char **argv) {
    CHECK(argc == 2);
    const std::string scenario = argv[1];
    State state;
    state.beginGeneration(7);
    if (scenario == "acknowledgement") {
        const auto frame = submit(state);
        CHECK(state.beginDraw(false,1.01).action == Action::AwaitPresentation);
        CHECK(state.beginDraw(false,1.08).action == Action::AwaitPresentation);
        state.presented(frame,1.04,1.045);
        CHECK(state.beginDraw(false,1.05).action == Action::Pause);
        CHECK(!state.retryDue(100));
    } else if (scenario == "dropped-backoff") {
        double now = 1.0;
        const double delays[] = {.100,.250,.500,1.000,1.000,1.000};
        for (const double delay : delays) {
            for (unsigned attempt = 0; attempt < 8; ++attempt) {
                const auto frame = submit(state,now,now+.04);
                state.presented(frame,0,now);
            }
            CHECK(state.beginDraw(false,now).action == Action::Pause);
            CHECK(!state.retryDue(now+delay-.001));
            CHECK(state.beginDraw(false,now+delay-.001).action == Action::Pause);
            CHECK(state.retryDue(now+delay+.001));
            now += delay+.001;
        }
    } else if (scenario == "missing-handler") {
        submit(state);
        CHECK(state.beginDraw(false,1.099).action == Action::AwaitPresentation);
        CHECK(state.beginDraw(false,1.101).action == Action::Pause);
        CHECK(!state.retryDue(1.200));
        CHECK(state.retryDue(1.202));
        CHECK(state.beginDraw(false,1.202).action == Action::Draw);
        // An implausible presentation target cannot extend an awake burst forever.
        State distant;
        submit(distant,1.0,10000.0);
        CHECK(distant.beginDraw(false,1.251).action == Action::Pause);
    } else if (scenario == "new-request") {
        for (unsigned attempt = 0; attempt < 8; ++attempt) {
            const auto frame = submit(state);
            state.presented(frame,0,1.0);
        }
        CHECK(state.beginDraw(false,1.01).action == Action::Pause);
        state.request();
        CHECK(!state.retryDue(100));
        const auto fresh = submit(state,1.01,1.05);
        state.presented(fresh,1.05,1.051);
        CHECK(state.beginDraw(false,1.06).action == Action::Pause);
    } else if (scenario == "unavailable") {
        const auto missing = state.beginDraw(false,1.0);
        CHECK(missing.action == Action::Draw);
        state.unavailable(missing.ticket,1.0);
        CHECK(state.beginDraw(false,1.05).action == Action::Pause);
        CHECK(state.retryDue(1.101));
        state.request(); // Show/resize or grouped-upload completion wakes immediately.
        const auto ready = submit(state,1.051,1.09);
        state.unavailable(missing.ticket,1.06); // An older draw cannot delay the new request.
        CHECK(state.beginDraw(false,1.07).action == Action::AwaitPresentation);
        state.presented(ready,1.09,1.095);
        CHECK(state.beginDraw(false,1.10).action == Action::Pause);
    } else if (scenario == "stale-generation") {
        const auto old = submit(state);
        state.beginGeneration(8);
        const auto fresh = submit(state,1.01,1.05);
        state.presented(old,1.04,1.045);
        state.presented(old,0,1.046);
        CHECK(state.beginDraw(false,1.06).action == Action::AwaitPresentation);
        state.presented(fresh,1.05,1.061);
        CHECK(state.beginDraw(false,1.07).action == Action::Pause);
    } else if (scenario == "stale-epoch") {
        const auto old = submit(state);
        state.request();
        const auto fresh = submit(state,1.01,1.05);
        state.presented(old,1.04,1.045);
        state.presented(old,0,1.046);
        CHECK(state.beginDraw(false,1.06).action == Action::AwaitPresentation);
        state.presented(fresh,1.05,1.061);
        CHECK(state.beginDraw(false,1.07).action == Action::Pause);
    } else if (scenario == "aborted-draw") {
        // Grouped upload starts after admission; renderer skips submission.
        CHECK(state.beginDraw(false,1.0).action == Action::Draw);
        const auto frame = submit(state,1.01,1.05);
        state.presented(frame,1.05,1.06);
        CHECK(state.beginDraw(false,1.07).action == Action::Pause);
    } else if (scenario == "continuous") {
        const auto playing = submit(state,1.0,1.04,true);
        state.presented(playing,1.04,1.045);
        CHECK(state.beginDraw(true,1.06).action == Action::Draw);
        state.request(); // Release/pause owes its own final frame.
        const auto released = submit(state,1.06,1.10);
        state.presented(playing,1.07,1.075);
        CHECK(state.beginDraw(false,1.08).action == Action::AwaitPresentation);
        state.presented(released,1.10,1.105);
        CHECK(state.beginDraw(false,1.11).action == Action::Pause);
        CHECK(state.beginDraw(true,1.12).action == Action::Draw);
    } else if (scenario == "shutdown") {
        auto owner = std::make_shared<State>();
        const auto ticket = submit(*owner);
        std::weak_ptr<State> weak = owner;
        std::promise<void> release;
        auto released = release.get_future();
        std::thread callback([retained=owner,ticket,&released] {
            released.wait();
            retained->presented(ticket,1.04,1.05);
            CHECK(retained->beginDraw(false,1.06).action == Action::Pause);
        });
        owner.reset();
        CHECK(!weak.expired());
        release.set_value();
        callback.join();
        CHECK(weak.expired());
    } else {
        return 2;
    }
}
'''


class NativePausedPresentation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix='soundbox-paused-presentation-test-')
        cls.addClassCleanup(cls.directory.cleanup)
        unit = Path(cls.directory.name) / 'paused.cpp'
        unit.write_text(UNIT)
        cls.executable = unit.with_suffix('')
        subprocess.run(['clang++', '-O2', '-std=c++20', '-pthread',
                        '-I', str(ROOT / 'native'), str(unit), '-o', str(cls.executable)],
                       check=True, capture_output=True)

    def run_scenario(self, name):
        subprocess.run([str(self.executable), name], check=True, capture_output=True)

    def test_paused_stop_waits_for_actual_acknowledgement(self):
        self.run_scenario('acknowledgement')

    def test_dropped_frames_back_off_to_one_bounded_burst_per_second(self):
        self.run_scenario('dropped-backoff')

    def test_missing_callbacks_and_distant_targets_have_bounded_awake_time(self):
        self.run_scenario('missing-handler')

    def test_new_dirty_request_bypasses_hidden_surface_backoff(self):
        self.run_scenario('new-request')

    def test_unavailable_drawable_geometry_or_upload_defers_without_losing_new_wake(self):
        self.run_scenario('unavailable')

    def test_stale_generation_cannot_acknowledge_or_cancel_current_frame(self):
        self.run_scenario('stale-generation')

    def test_stale_same_generation_request_cannot_acknowledge_newer_changes(self):
        self.run_scenario('stale-epoch')

    def test_grouped_upload_can_abort_admitted_frame_without_losing_repaint(self):
        self.run_scenario('aborted-draw')

    def test_continuous_playback_and_preview_keep_drawing_until_final_release(self):
        self.run_scenario('continuous')

    def test_late_callback_owns_only_shared_presentation_state_after_shutdown(self):
        self.run_scenario('shutdown')
