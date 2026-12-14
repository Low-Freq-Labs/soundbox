R"METAL(
#include <metal_stdlib>
using namespace metal;
struct WaveSample { float height; float r; float g; float b; };
struct BlueOverviewSample { float outer; float front; float r; float g; float b; };
struct AudioEnvelopeSample {
    ushort upper;
    ushort lower;
    short minimum;
    short maximum;
};
struct GridVertex { uint songMillis; float songMillisPhase;
                    float xOffsetPixels; float yPixels;
                    float r; float g; float b; float a;
                    uint overview;
                    float lineDistancePoints;
                    float lineHalfWidthPoints;
                    float beatSpacingSeconds; uint beatKind; };
struct Uniforms { float currentSeconds;
                  uint currentMillis; float currentMillisPhase;
                  float pixelsPerSecond;
                  float widthPoints; float heightPoints;
                  float samplesPerSecond; uint sampleCount;
                  uint waveCurrentIndex; float waveCurrentPhase;
                  uint waveMipCount;
                  uint waveMipOffsets[32];
                  uint waveMipCounts[32];
                  float drawableScale; uint drawableWidthPixels;
                  float durationSeconds;
                  float detailSamplesPerSecond; uint detailSampleCount;
                  float audioDetailSamplesPerSecond;
                  uint audioDetailSampleCount;
                  uint audioDetailCurrentIndex;
                  float audioDetailCurrentPhase;
                  uint audioDetailMipCount;
                  uint audioDetailMipOffsets[32];
                  uint audioDetailMipCounts[32];
                  uint audioDetailMipDivisors[32];
                  uint waveAttributeCount;
                  float waveAttributeCurrentOffset;
                  float waveAttributeSamplesPerPixel;
                  uint waveAttributeValid;
                  uint threeBandActive;
                  uint waveformMode;
                  uint frameTraceMarkerActive;
                  uint frameTraceSequence;
                  uint blueOverviewCount;
                  uint threeBandOverviewCount;
                  uint audioDetailRangeOffset;
                  uint audioDetailRangeLeafCount;
                  uint hotCueCount;
                  uint beatGridCount;
                  };
constant uint kBeatGridVerticesPerBeat = 12u;
constant uint kAttributeProfileCapacity = 7u;
struct Out {
    float4 position [[position]];
    float4 color;
    float lineDistancePixels;
    float lineHalfWidthPixels;
    float lineOutlinePixels [[flat]];
    float tickGrowthPoints [[flat]];
    float laneY;
    float laneHeight [[flat]];
    float2 beatStyle [[flat]];
    uint markerMillis [[flat]];
    float cueBottomDepth [[flat]];
    uint bottomMarkerKind [[flat]];
};
struct WaveTap {
    float height;
    float3 weightedColor;
    float colorWeight;
    float valid;
};
struct EnvelopeTap {
    float upper;
    float lower;
    float minimum;
    float maximum;
    float valid;
};
struct WaveSurface {
    float coverage;
    float3 weightedColor;
    float colorWeight;
    float valid;
};
struct CoverageMoments {
    float area;
    float firstMoment;
};
struct IntervalSurface {
    float coverage;
    float3 premultipliedColor;
};
constant uint kWaveAttributeClockBlock = 128u;
struct WaveAttributeClock {
    uint waveIndex; float wavePhase;
    uint detailIndex; float detailPhase;
};
struct WaveAttribute {
    float4 colorAndUpper;
    // Keep the premultiplication weight independent of signed geometry.
    float4 lowerAndColorWeight;
};
inline float vivid_wave_coverage(float coverage) {
    // Keep thin contours bright without a nonzero visibility floor. A hard
    // floor makes a subpixel edge jump from background straight to vivid
    // color as it crosses a pixel, which reads as shimmer and shaking during
    // otherwise continuous motion. This cubic ease-out is continuous at both
    // ends, preserves full interior color, and changes only compositing—not
    // waveform height, timing, LOD, or hue.
    const float value = saturate(coverage);
    const float inverse = 1.0 - value;
    return 1.0 - inverse * inverse * inverse;
}
inline float3 display_srgb_to_linear(float3 value) {
    const float3 lower = value / 12.92;
    const float3 upper = pow(
        (value + 0.055) / 1.055, float3(2.4));
    return select(upper, lower, value <= float3(0.04045));
}
inline float3 linear_to_display_srgb(float3 value) {
    value = saturate(value);
    const float3 lower = value * 12.92;
    const float3 upper = 1.055 * pow(value, float3(1.0 / 2.4)) - 0.055;
    return select(upper, lower, value <= float3(0.0031308));
}
vertex Out wave_surface_vertex(uint id [[vertex_id]]) {
    const float2 positions[3] = {
        float2(-1.0, -1.0), float2(3.0, -1.0), float2(-1.0, 3.0)
    };
    Out o;
    o.position = float4(positions[id], 0.0, 1.0);
    o.color = float4(0.0);
    o.lineDistancePixels = 0.0;
    o.lineHalfWidthPixels = 0.0;
    o.lineOutlinePixels = 0.0;
    o.tickGrowthPoints = 0.0;
    o.laneY = 0.0;
    o.laneHeight = 0.0;
    o.beatStyle = float2(0.0);
    o.markerMillis = 0u;
    o.cueBottomDepth = 0.0;
    o.bottomMarkerKind = 0u;
    return o;
}

)METAL"
