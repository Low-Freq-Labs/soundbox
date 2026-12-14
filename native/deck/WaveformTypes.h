#pragma once

// Host layouts mirrored by the Metal shader; changing a field changes both sides.
#import <Metal/Metal.h>
#include <array>
#include <cstdint>

constexpr float kPixelsPerSecond = 92.0f;
constexpr std::array<float, 13> kZoomLevels = {
    24.0f, 32.0f, 48.0f, 64.0f, 92.0f, 128.0f, 184.0f,
    256.0f, 384.0f, 576.0f, 864.0f, 1152.0f, 1500.0f,
};
constexpr float kOverviewHeight = 28.0f;
constexpr float kRulerTop = 31.0f;
constexpr float kZoomTop = 49.0f;
constexpr size_t kWaveMipLevels = 32;
constexpr std::array<uint32_t, 18> kAudioDetailMipDivisors = {
    1, 2, 3, 4, 5, 6, 8, 9, 13,
    18, 25, 35, 50, 66, 99, 132, 192, 256,
};
constexpr float kWaveAttributeSmoothSamplesPerPixel = 4.0f;
constexpr NSUInteger kWaveAttributeMarginPixels = 4096;
constexpr NSUInteger kWaveAttributeClockBlock = 128;
struct WaveSample {
    float height;
    float r;
    float g;
    float b;
};

struct DisplayWaveform {
    id<MTLBuffer> buffer = nil;
    NSUInteger sampleCount = 0;
    float samplesPerSecond = 0.0f;
    std::array<uint32_t, kWaveMipLevels> mipOffsets{};
    std::array<uint32_t, kWaveMipLevels> mipCounts{};
    size_t mipCount = 0;
};

// Palette metadata only; neither extent supplies the visible waveform mask.
struct BlueOverviewSample { float outer; float front; float r; float g; float b; };

struct AudioEnvelopeSample {
    uint16_t upper;
    uint16_t lower;
    int16_t minimum;
    int16_t maximum;
};

constexpr size_t kAudioDetailRangeBlockSize = 32;

struct AudioDetailRangeLayout {
    uint32_t offset = 0;
    uint32_t leafCount = 0;
    size_t sampleCount = 0;
};

struct GridVertex {
    uint32_t songMillis;
    float songMillisPhase;
    float xOffsetPixels;
    float yPixels;
    float r;
    float g;
    float b;
    float a;
    uint32_t overview;
    float lineDistancePoints;
    float lineHalfWidthPoints;
    float beatSpacingSeconds = 0.0f;
    uint32_t beatKind = 0;
};

// One stem rectangle and two edge triangles form each immutable beat packet.
constexpr size_t kBeatGridVerticesPerBeat = 12;

struct BeatPosition {
    double seconds;
    uint32_t bar;
    uint8_t beat;
};

using PresentedFrameState = SBPresentedFrameState<>;

struct WaveAttributeClock {
    uint32_t waveIndex;
    float wavePhase;
    uint32_t detailIndex;
    float detailPhase;
};

struct Uniforms {
    float currentSeconds;
    uint32_t currentMillis;
    float currentMillisPhase;
    float pixelsPerSecond;
    float widthPoints;
    float heightPoints;
    float samplesPerSecond;
    uint32_t sampleCount;
    uint32_t waveCurrentIndex;
    float waveCurrentPhase;
    uint32_t waveMipCount;
    uint32_t waveMipOffsets[kWaveMipLevels];
    uint32_t waveMipCounts[kWaveMipLevels];
    float drawableScale;
    uint32_t drawableWidthPixels;
    float durationSeconds;
    float detailSamplesPerSecond;
    uint32_t detailSampleCount;
    float audioDetailSamplesPerSecond;
    uint32_t audioDetailSampleCount;
    uint32_t audioDetailCurrentIndex;
    float audioDetailCurrentPhase;
    uint32_t audioDetailMipCount;
    uint32_t audioDetailMipOffsets[kWaveMipLevels];
    uint32_t audioDetailMipCounts[kWaveMipLevels];
    uint32_t audioDetailMipDivisors[kWaveMipLevels];
    uint32_t waveAttributeCount;
    float waveAttributeCurrentOffset;
    float waveAttributeSamplesPerPixel;
    uint32_t waveAttributeValid;
    uint32_t threeBandActive;
    uint32_t waveformMode;
    uint32_t frameTraceMarkerActive;
    uint32_t frameTraceSequence;
    uint32_t blueOverviewCount;
    uint32_t threeBandOverviewCount;
    uint32_t audioDetailRangeOffset;
    uint32_t audioDetailRangeLeafCount;
    uint32_t hotCueCount;
    uint32_t beatGridCount;
};
static_assert(sizeof(Uniforms) == 780);
#include "../RGBRedOverviewState.h"

