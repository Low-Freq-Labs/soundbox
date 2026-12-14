#pragma once

// Single decoder producer and realtime audio consumer; no callback allocation.
#include <atomic>
#include <cstdint>
#include <vector>

constexpr uint32_t kRingFrames = 1u << 20;
constexpr uint32_t kRingMask = kRingFrames - 1;
constexpr uint32_t kDecodeChunk = 8192;
constexpr uint32_t kStartThreshold = 4096;
struct AudioRing {
    std::vector<float> left = std::vector<float>(kRingFrames);
    std::vector<float> right = std::vector<float>(kRingFrames);
    std::atomic<uint64_t> read{0};
    std::atomic<uint64_t> write{0};

    uint64_t available() const {
        return write.load(std::memory_order_acquire)
             - read.load(std::memory_order_acquire);
    }

    uint64_t freeSpace() const {
        return kRingFrames - available();
    }

    void clear() {
        read.store(0, std::memory_order_release);
        write.store(0, std::memory_order_release);
    }
};

