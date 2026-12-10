#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <mutex>

// Shared with Metal's presented handlers, which may outlive the deck. Only
// control/display/Metal threads use this state; the audio callback never does.
class SBPausedPresentation {
public:
    enum class Action { Draw, AwaitPresentation, Pause };
    struct Ticket {
        uint64_t generation = 0;
        uint64_t epoch = 0;
        uint64_t submission = 0;
        bool continuous = false;
    };
    struct Decision {
        Action action;
        Ticket ticket{};
    };

    void beginGeneration(uint64_t generation) {
        std::lock_guard<std::mutex> lock(mutex_);
        generation_ = generation;
        requestLocked();
    }

    void request() {
        std::lock_guard<std::mutex> lock(mutex_);
        requestLocked();
    }

    Decision beginDraw(bool continuous, double now) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (continuous) {
            return {Action::Draw,
                {generation_, requestedEpoch_, ++submission_, true}};
        }
        if (acknowledgedEpoch_ == requestedEpoch_) {
            return {Action::Pause};
        }
        if (awaiting_) {
            if (now < acknowledgementDeadline_) {
                return {Action::AwaitPresentation};
            }
            // An absent handler is bounded too. Do not leave a hidden or
            // unavailable surface driving the display link indefinitely.
            scheduleRetryLocked(now);
            return {Action::Pause};
        }
        if (retryAt_ > now) {
            return {Action::Pause};
        }
        retryAt_ = 0;
        return {Action::Draw,
            {generation_, requestedEpoch_, ++submission_, false}};
    }

    void submitted(Ticket ticket, double now, double target) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!currentLocked(ticket) || ticket.continuous
                || acknowledgedEpoch_ == requestedEpoch_) {
            return;
        }
        awaiting_ = true;
        pendingSubmission_ = ticket.submission;
        ++attempts_;
        const double latest = std::isfinite(target) ? target + 0.034 : now;
        acknowledgementDeadline_ = std::clamp(latest, now + 0.100, now + 0.250);
    }

    void unavailable(Ticket ticket, double now) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (currentLocked(ticket) && !ticket.continuous
                && acknowledgedEpoch_ != requestedEpoch_) {
            scheduleRetryLocked(now);
        }
    }

    void presented(Ticket ticket, double actualTime, double now) {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!currentLocked(ticket)) {
            return;
        }
        if (std::isfinite(actualTime) && actualTime > 0) {
            acknowledgedEpoch_ = requestedEpoch_;
            awaiting_ = false;
            attempts_ = 0;
            retryAt_ = 0;
            backoff_ = 0;
            return;
        }
        if (!awaiting_ || ticket.submission != pendingSubmission_) {
            return;
        }
        awaiting_ = false;
        if (attempts_ >= 8) {
            scheduleRetryLocked(now);
        }
    }

    bool retryDue(double now) const {
        std::lock_guard<std::mutex> lock(mutex_);
        return acknowledgedEpoch_ != requestedEpoch_
            && retryAt_ > 0 && retryAt_ <= now;
    }

private:
    bool currentLocked(Ticket ticket) const {
        return ticket.generation == generation_
            && ticket.epoch == requestedEpoch_;
    }

    void requestLocked() {
        ++requestedEpoch_;
        awaiting_ = false;
        attempts_ = 0;
        backoff_ = 0;
        retryAt_ = 0;
    }

    void scheduleRetryLocked(double now) {
        constexpr std::array<double, 4> delays = {0.100, 0.250, 0.500, 1.000};
        retryAt_ = now + delays[backoff_];
        backoff_ = std::min(backoff_ + 1, delays.size() - 1);
        awaiting_ = false;
        attempts_ = 0;
    }

    mutable std::mutex mutex_;
    uint64_t generation_ = 0;
    uint64_t requestedEpoch_ = 1;
    uint64_t acknowledgedEpoch_ = 0;
    uint64_t submission_ = 0;
    uint64_t pendingSubmission_ = 0;
    bool awaiting_ = false;
    unsigned attempts_ = 0;
    size_t backoff_ = 0;
    double acknowledgementDeadline_ = 0;
    double retryAt_ = 0;
};
