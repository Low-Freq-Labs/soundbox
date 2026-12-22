#pragma once

#include <cmath>
#include <cstdint>
#include <mutex>

struct SBPresentationStatistics {
    uint64_t count = 0;
    uint64_t firstTimeNs = 0;
    uint64_t lastTimeNs = 0;
    uint64_t maxGapNs = 0;
    uint64_t errorCount = 0;
    int64_t errorSumUs = 0;
    int64_t errorSumSqUs = 0;
    int64_t errorMaxAbsUs = 0;

    double averageFps() const {
        return count > 1 && lastTimeNs > firstTimeNs
            ? (count - 1) * 1e9 / static_cast<double>(lastTimeNs - firstTimeNs)
            : 0.0;
    }
};

// Presentation admission, statistics and reset are one transaction. Separate
// atomic fields permit a callback to pass admission, then publish an older
// last-time after a newer callback or half-publish across a reset. The mutex
// parameter lets the standalone concurrency test control that actual boundary.
template<class Mutex = std::mutex>
struct SBPresentedFrameState {
    mutable Mutex mutex;
    uint64_t generation = 0;
    double latestTime = 0.0;
    uint64_t latestFrame = 0;
    uint64_t latestSeek = 0;
    double scheduledTarget = 0.0;
    uint64_t scheduledFrame = 0;
    uint64_t scheduledSeek = 0;

    void recordPresentation(uint64_t submittedGeneration, uint64_t submittedFrame,
                            double actualTime, double submittedTarget, uint64_t submittedSeek = 0) {
        if (!std::isfinite(actualTime) || actualTime <= 0.0) {
            return;
        }
        std::lock_guard<Mutex> lock(mutex);
        if (generation != submittedGeneration || actualTime < latestTime) {
            return;
        }
        latestTime = actualTime;
        latestFrame = submittedFrame;
        latestSeek = submittedSeek;
        // An already presented drawable can deliver its handler after reset.
        // It remains valid transport evidence, but is outside the new window.
        if (actualTime <= statisticsNotBefore_) {
            return;
        }
        const uint64_t actualNs = static_cast<uint64_t>(std::llround(actualTime * 1e9));
        if (statistics_.count == 0) {
            statistics_.firstTimeNs = actualNs;
        }
        if (statistics_.lastTimeNs && actualNs > statistics_.lastTimeNs) {
            const uint64_t gap = actualNs - statistics_.lastTimeNs;
            if (gap > statistics_.maxGapNs) {
                statistics_.maxGapNs = gap;
            }
        }
        statistics_.lastTimeNs = actualNs;
        ++statistics_.count;
        if (std::isfinite(submittedTarget) && submittedTarget > 0.0) {
            const int64_t errorUs = static_cast<int64_t>(std::llround(
                (actualTime - submittedTarget) * 1e6));
            ++statistics_.errorCount;
            statistics_.errorSumUs += errorUs;
            statistics_.errorSumSqUs += errorUs * errorUs;
            const int64_t magnitude = std::abs(errorUs);
            if (magnitude > statistics_.errorMaxAbsUs) {
                statistics_.errorMaxAbsUs = magnitude;
            }
        }
    }

    void resetStatistics(double notBefore) {
        std::lock_guard<Mutex> lock(mutex);
        statistics_ = {};
        statisticsNotBefore_ = std::isfinite(notBefore) && notBefore > 0.0
            ? notBefore : 0.0;
    }

    SBPresentationStatistics statisticsSnapshot() const {
        std::lock_guard<Mutex> lock(mutex);
        return statistics_;
    }

private:
    SBPresentationStatistics statistics_;
    double statisticsNotBefore_ = 0.0;
};
