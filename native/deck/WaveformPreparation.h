#pragma once

// Upload-only display transfer, preview pixels and finest-range index construction.
#include "WaveformTypes.h"
#include <algorithm>
#include <cmath>
#include <limits>
#include <vector>

// Apply the display transfer before spatial reconstruction. Signed amplitudes
// preserve the close contour; a small continuous shoulder resolves quiet
// nonzero cells without lifting digital zero.
constexpr float kWaveformDisplayExponent = 1.0f;
constexpr float kWaveformDisplayScale = 0.84f;
constexpr float kWaveformVisibilityShoulder = 1.0f / 64.0f;
constexpr float kWaveformVisibilityKnee = 4.0f / 65535.0f;

static inline float displayWaveformHeight(uint16_t encodedHeight) {
    if (encodedHeight == 0) {
        return 0.0f;
    }
    const float linear = encodedHeight / 65535.0f;
    const float companded = std::pow(
        std::clamp(linear, 0.0f, 1.0f),
        kWaveformDisplayExponent);
    const float visibility = 1.0f - std::exp(
        -linear / kWaveformVisibilityKnee);
    return std::clamp(
        kWaveformDisplayScale * (companded
            + kWaveformVisibilityShoulder
                * (1.0f - companded) * visibility),
        0.0f, 1.0f);
}

static inline float displayWaveformHeight(float linearHeight) {
    const float bounded = std::clamp(linearHeight, 0.0f, 1.0f);
    return displayWaveformHeight(static_cast<uint16_t>(std::lround(
        bounded * 65535.0f)));
}


// A signed cache row has only 65,536 possible values. Preserve the exact
// scalar transfer once instead of repeating its transcendental math for every
// sample of a long set. C++ static initialization also serializes concurrent
// first uploads; the immutable table occupies 128 KiB for the process lifetime.
static inline const std::array<int16_t, 65536> &signedWaveformDisplayTable() {
    static const std::array<int16_t, 65536> values = [] {
        std::array<int16_t, 65536> result{};
        for (uint32_t index = 0; index < result.size(); ++index) {
            const int16_t encoded = static_cast<int16_t>(index);
            const float magnitude = std::abs(
                static_cast<int>(encoded)) / 32767.0f;
            const float displayed = displayWaveformHeight(magnitude);
            result[index] = static_cast<int16_t>(std::clamp(
                std::lround(std::copysign(
                    displayed * 32767.0f,
                    static_cast<float>(encoded))),
                -32767L, 32767L));
        }
        return result;
    }();
    return values;
}

static inline std::vector<uint8_t> threeBandOverviewPixels(const uint8_t *rows, size_t count) {
    if ((count && (!rows || count != 1200)) || (!count && rows)) return {};
    // Native PWV6 is a separate1200x25 preview: three stacked, opaque
    // layers in encoded display space. Prepare it outside the render lock.
    double maximum = 1.0;
    for (size_t i = 0; i < count; ++i) {
        const uint8_t *point = rows + 3*i;
        if (point[0] > 127 || point[1] > 127 || point[2] > 127) return {};
        maximum = std::max(maximum, point[0] + point[1]
            + 64.0*(1.0-std::cos(M_PI*point[2]/128.0)));
    }
    maximum = std::min(maximum, 128.0);
    std::vector<uint8_t> pixels(count * 25 * 4, 0);
    const std::array<std::array<double,3>,3> colors{{
        {{255.0,255.0,255.0}}, {{255.0,166.0,0.0}}, {{0.0,85.0,225.0}}}};
    for (size_t x = 0; x < count; ++x) {
        const uint8_t *point = rows + 3*x;
        const double low = 1.2*point[0];
        const double mid = low + 0.6*point[1];
        const double high = mid + 76.8*(1.0-std::cos(M_PI*point[2]/128.0));
        const std::array<double,3> tops{{
            std::clamp(24.0*(1.0-high/maximum),0.0,23.0),
            std::clamp(24.0*(1.0-mid/maximum),0.0,23.0),
            std::clamp(24.0*(1.0-low/maximum),0.0,23.0)}};
        for (size_t y = 0; y < 24; ++y) {
            std::array<double,4> color{};
            for (size_t layer = 0; layer < 3; ++layer) {
                const double coverage = std::clamp(
                    static_cast<double>(y+1)-std::max(static_cast<double>(y),tops[layer]),0.0,1.0);
                for (size_t channel = 0; channel < 3; ++channel) {
                    color[channel] = colors[layer][channel]*coverage + color[channel]*(1.0-coverage);
                }
                color[3] = 255.0*coverage + color[3]*(1.0-coverage);
            }
            for (size_t channel = 0; channel < 4; ++channel) {
                pixels[(y*count+x)*4+channel] = static_cast<uint8_t>(std::clamp(std::round(color[channel]),0.0,255.0));
            }
        }
    }
    return pixels;
}

static inline bool audioDetailRangeLayout(
        size_t originalCount, size_t finestCount,
        AudioDetailRangeLayout &layout) {
    const size_t maximumCount = std::numeric_limits<uint32_t>::max();
    if (!originalCount || !finestCount || finestCount > originalCount
            || originalCount > maximumCount) {
        return false;
    }
    if (finestCount > std::numeric_limits<int32_t>::max()) {
        return false;
    }
    const size_t blockCount = 1 + (finestCount - 1) / kAudioDetailRangeBlockSize;
    size_t leafCount = 1;
    while (leafCount < blockCount) {
        leafCount *= 2;
    }
    const size_t treeCount = 2 * leafCount;
    if (treeCount > maximumCount - originalCount
            || originalCount + treeCount
                > std::numeric_limits<size_t>::max() / sizeof(AudioEnvelopeSample)) {
        return false;
    }
    layout.offset = static_cast<uint32_t>(originalCount);
    layout.leafCount = static_cast<uint32_t>(leafCount);
    layout.sampleCount = originalCount + treeCount;
    return true;
}

static inline AudioEnvelopeSample mergeAudioEnvelope(
        const AudioEnvelopeSample &left, const AudioEnvelopeSample &right) {
    return {
        std::max(left.upper, right.upper),
        std::max(left.lower, right.lower),
        std::min(left.minimum, right.minimum),
        std::max(left.maximum, right.maximum),
    };
}

static inline bool buildAudioDetailRangeIndex(
        AudioEnvelopeSample *samples, uint32_t finestOffset, uint32_t finestCount,
        const AudioDetailRangeLayout &layout,
        const std::atomic<uint64_t> &generation, uint64_t expectedGeneration) {
    // Only this finest stream defines the reconstructed curve. Irregular
    // source mip divisors need not share its cells, so they cannot supply
    // exact range queries. A small block tree bounds the shader's work while
    // retaining every original mip and sharing its one Metal allocation.
    AudioEnvelopeSample *tree = samples + layout.offset;
    constexpr AudioEnvelopeSample empty{
        0, 0, std::numeric_limits<int16_t>::max(),
        std::numeric_limits<int16_t>::min(),
    };
    const auto obsolete = [&] {
        return expectedGeneration
            && generation.load(std::memory_order_acquire) != expectedGeneration;
    };
    for (size_t index = 0; index < 2 * size_t(layout.leafCount); ++index) {
        if ((index & 4095) == 0 && obsolete()) {
            return false;
        }
        tree[index] = empty;
    }
    for (size_t index = 0; index < finestCount; ++index) {
        if ((index & 4095) == 0 && obsolete()) {
            return false;
        }
        AudioEnvelopeSample &block =
            tree[layout.leafCount + index / kAudioDetailRangeBlockSize];
        block = mergeAudioEnvelope(block, samples[finestOffset + index]);
    }
    for (size_t node = layout.leafCount - 1; node > 0; --node) {
        if ((node & 4095) == 0 && obsolete()) {
            return false;
        }
        tree[node] = mergeAudioEnvelope(tree[node * 2], tree[node * 2 + 1]);
    }
    return !obsolete();
}

