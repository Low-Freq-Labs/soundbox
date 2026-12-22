#pragma once

// Shared lifetime spans GPU completion, drawable presentation and deck teardown.
#import <Metal/Metal.h>
#include <condition_variable>
#include <cstdint>
#include <mutex>
#include <memory>
#include <limits>
#include <vector>

constexpr uint64_t kMaxFrameTraceBytes = 512ull * 1024ull * 1024ull;
constexpr uint32_t kMaxFrameTraceFrames = 600;

struct FrameTraceRecord {
    uint32_t sequence = 0;
    uint64_t generation = 0;
    uint64_t drawableID = 0;
    uint64_t sourceFrame = 0;
    double callbackTime = 0.0;
    double commitTime = 0.0;
    double targetTimestamp = 0.0;
    double targetPresentationTimestamp = 0.0;
    double presentedCallbackTime = 0.0;
    double actualPresentedTime = 0.0;
    double gpuStartTime = 0.0;
    double gpuEndTime = 0.0;
    float pixelsPerSecond = 0.0f;
    float drawableScale = 0.0f;
    float attributeOffset = 0.0f;
    uint32_t waveformMode = 0;
    uint32_t textureWidth = 0;
    uint32_t textureHeight = 0;
    uint32_t cropOriginX = 0;
    uint32_t cropOriginY = 0;
    bool gpuCompleted = false;
    bool presentationCompleted = false;
};

struct FrameTraceState {
    std::mutex mutex;
    std::condition_variable completed;
    bool active = true;
    uint32_t maxFrames = 0;
    uint32_t submittedFrames = 0;
    uint32_t gpuCompletedFrames = 0;
    uint32_t presentationCompletedFrames = 0;
    uint32_t cropWidth = 0;
    uint32_t cropHeight = 0;
    uint32_t bytesPerRow = 0;
    uint64_t frameStride = 0;
    id<MTLBuffer> pixels = nil;
    std::vector<FrameTraceRecord> records;
};


struct FrameTraceSubmission {
    std::shared_ptr<FrameTraceState> state;
    uint32_t index = std::numeric_limits<uint32_t>::max();

    bool valid() const {
        return index != std::numeric_limits<uint32_t>::max();
    }
};
