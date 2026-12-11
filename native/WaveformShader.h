#pragma once

#import <Foundation/Foundation.h>

// One source for the eagerly compiled waveform pipelines and offline math tests.
// Keep the shader literal byte-identical when changing its owning source file.
static inline NSString *soundboxWaveformShaderSource() {
    return @R"METAL(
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

inline uint mip_divisor(uint level) {
    return 1u << min(level, 30u);
}

inline float4 cubic_bspline_weights(float phase) {
    // Positive cubic B-spline reconstruction is deliberately spatial, not
    // temporal. Linear interpolation left a hard slope change at every
    // song-anchored mip sample; those corners were the "wiggly ends" visible
    // while the waveform moved. These weights retain one stable lattice,
    // never overshoot its positive envelope, and make both silhouette and
    // premultiplied RGB continuously differentiable as song phase advances.
    const float t = saturate(phase);
    const float t2 = t * t;
    const float t3 = t2 * t;
    return float4(
        (1.0 - 3.0 * t + 3.0 * t2 - t3) / 6.0,
        (4.0 - 6.0 * t2 + 3.0 * t3) / 6.0,
        (1.0 + 3.0 * t + 3.0 * t2 - 3.0 * t3) / 6.0,
        t3 / 6.0);
}

inline WaveTap wave_tap(
        const device WaveSample *samples,
        uint levelOffset, uint levelCount,
        uint baseAnchor, float baseLocal, uint level) {
    WaveTap result{0.0, float3(0.0), 0.0, 0.0};
    if (levelCount == 0) {
        return result;
    }
    const uint divisor = mip_divisor(level);
    const uint anchor = baseAnchor / divisor;
    const uint remainder = baseAnchor % divisor;
    const float local =
        (float(remainder) + baseLocal) / float(divisor);
    const int whole = int(floor(local));
    const int left = int(anchor) + whole;
    if (left < 0 || left >= int(levelCount)) {
        return result;
    }
    const float4 weights = cubic_bspline_weights(local - float(whole));
    for (int support = -1; support <= 2; ++support) {
        const uint index = levelOffset + uint(clamp(
            left + support, 0, int(levelCount) - 1));
        const WaveSample sample = samples[index];
        const float weight = weights[uint(support + 1)];
        result.height += sample.height * weight;
        result.weightedColor +=
            float3(sample.r, sample.g, sample.b)
            * sample.height * weight;
        result.colorWeight += sample.height * weight;
    }
    result.valid = 1.0;
    return result;
}

inline EnvelopeTap envelope_tap(
        const device AudioEnvelopeSample *samples,
        uint levelOffset, uint levelCount,
        uint baseAnchor, float baseLocal, uint divisor) {
    EnvelopeTap result{0.0, 0.0, 0.0, 0.0, 0.0};
    if (levelCount == 0) {
        return result;
    }
    const uint anchor = baseAnchor / divisor;
    const uint remainder = baseAnchor % divisor;
    const float local =
        (float(remainder) + baseLocal) / float(divisor);
    const int whole = int(floor(local));
    const int left = int(anchor) + whole;
    if (left < 0 || left >= int(levelCount)) {
        return result;
    }
    const float4 weights = cubic_bspline_weights(local - float(whole));
    for (int support = -1; support <= 2; ++support) {
        const uint index = levelOffset + uint(clamp(
            left + support, 0, int(levelCount) - 1));
        const float weight = weights[uint(support + 1)];
        result.upper += float(samples[index].upper) / 65535.0 * weight;
        result.lower += float(samples[index].lower) / 65535.0 * weight;
        result.minimum +=
            float(samples[index].minimum) / 32767.0 * weight;
        result.maximum +=
            float(samples[index].maximum) / 32767.0 * weight;
    }
    result.valid = 1.0;
    return result;
}

inline float2 envelope_support_max(
        const device AudioEnvelopeSample *samples,
        uint levelOffset, uint levelCount,
        uint baseAnchor, float baseLocal, uint divisor) {
    if (levelCount == 0) {
        return float2(0.0);
    }
    const uint anchor = baseAnchor / divisor;
    const uint remainder = baseAnchor % divisor;
    const float local =
        (float(remainder) + baseLocal) / float(divisor);
    const int left = int(anchor) + int(floor(local));
    if (left < 0 || left >= int(levelCount)) {
        return float2(0.0);
    }
    float2 result = float2(0.0);
    for (int support = -1; support <= 2; ++support) {
        const uint index = levelOffset + uint(clamp(
            left + support, 0, int(levelCount) - 1));
        result = max(
            result,
            float2(samples[index].upper, samples[index].lower) / 65535.0);
    }
    return result;
}

inline uint detail_lod(float footprint, uint mipCount) {
    // Keep the footprint-safe peak mip: selecting the sharper floor mip looked
    // detailed in a still but exposed a hairy, aliased contour in motion on
    // the exact real track. Fixed translation and an interpolating monotone
    // kernel remove phase redraw and slope corners; neither can make
    // above-Nyquist source detail displayable.
    return uint(clamp(
        ceil(log2(max(1.0, footprint))),
        0.0, float(mipCount - 1)));
}

inline uint audio_detail_lod(
        float footprint, constant uint *divisors, uint mipCount) {
    if (mipCount == 0) {
        return 0;
    }
    // A 6% tolerance lets a 2-cell level serve a 2.1-cell Retina pixel
    // instead of jumping to 3. The five-sample analytic profile absorbs that
    // tiny overlap while the next genuinely undersized level is rejected.
    const float required = max(1.0, footprint * 0.94);
    for (uint level = 0; level < mipCount; ++level) {
        if (float(divisors[level]) >= required) {
            return level;
        }
    }
    return mipCount - 1;
}

inline uint audio_detail_bound_lod(
        float span, constant uint *divisors, uint mipCount) {
    if (mipCount == 0) {
        return 0;
    }
    for (uint level = 0; level < mipCount; ++level) {
        if (float(divisors[level]) >= max(1.0, span)) {
            return level;
        }
    }
    return mipCount - 1;
}

inline float monotone_slope(float before, float after) {
    if (before * after <= 0.0) {
        return 0.0;
    }
    return 2.0 * before * after / (before + after);
}

inline float monotone_hermite(
        float before, float left, float right, float after, float phase) {
    const float d0 = left - before;
    const float d1 = right - left;
    const float d2 = after - right;
    const float m0 = monotone_slope(d0, d1);
    const float m1 = monotone_slope(d1, d2);
    const float t = saturate(phase);
    const float t2 = t * t;
    const float t3 = t2 * t;
    const float value =
        (2.0 * t3 - 3.0 * t2 + 1.0) * left
        + (t3 - 2.0 * t2 + t) * m0
        + (-2.0 * t3 + 3.0 * t2) * right
        + (t3 - t2) * m1;
    return clamp(value, min(left, right), max(left, right));
}

inline float3 monotone_hermite(
        float3 before, float3 left, float3 right, float3 after, float phase) {
    return float3(
        monotone_hermite(
            before.r, left.r, right.r, after.r, phase),
        monotone_hermite(
            before.g, left.g, right.g, after.g, phase),
        monotone_hermite(
            before.b, left.b, right.b, after.b, phase));
}

inline WaveTap sharp_wave_tap(
        const device WaveSample *samples,
        uint levelOffset, uint levelCount,
        uint baseAnchor, float baseLocal, uint level) {
    WaveTap result{0.0, float3(0.0), 0.0, 0.0};
    if (levelCount == 0) {
        return result;
    }
    const uint divisor = mip_divisor(level);
    const uint anchor = baseAnchor / divisor;
    const uint remainder = baseAnchor % divisor;
    const float local =
        (float(remainder) + baseLocal) / float(divisor);
    const int whole = int(floor(local));
    const int left = int(anchor) + whole;
    if (left < 0 || left >= int(levelCount)) {
        return result;
    }
    WaveSample support[4];
    for (int tap = -1; tap <= 2; ++tap) {
        support[tap + 1] = samples[levelOffset + uint(clamp(
            left + tap, 0, int(levelCount) - 1))];
    }
    const float phase = local - float(whole);
    result.height = monotone_hermite(
        support[0].height, support[1].height,
        support[2].height, support[3].height, phase);
    result.weightedColor = monotone_hermite(
        float3(support[0].r, support[0].g, support[0].b)
            * support[0].height,
        float3(support[1].r, support[1].g, support[1].b)
            * support[1].height,
        float3(support[2].r, support[2].g, support[2].b)
            * support[2].height,
        float3(support[3].r, support[3].g, support[3].b)
            * support[3].height,
        phase);
    result.colorWeight = result.height;
    result.valid = 1.0;
    return result;
}

inline float3 linear_wave_color(
        const device WaveSample *samples,
        uint levelOffset, uint levelCount,
        uint baseAnchor, float baseLocal, uint level) {
    if (levelCount == 0) {
        return float3(0.0);
    }
    const uint divisor = mip_divisor(level);
    const uint anchor = baseAnchor / divisor;
    const uint remainder = baseAnchor % divisor;
    const float local =
        (float(remainder) + baseLocal - 0.5) / float(divisor);
    const int cell = int(anchor) + int(floor(local));
    if (cell < 0 || cell >= int(levelCount)) {
        return float3(0.0);
    }
    const WaveSample a = samples[levelOffset + uint(cell)];
    const WaveSample b = samples[levelOffset + uint(min(cell + 1, int(levelCount) - 1))];
    return mix(float3(a.r, a.g, a.b), float3(b.r, b.g, b.b), local - floor(local));
}

inline float3 recover_rgb_color(
        float3 weightedColor, float colorWeight, float3 authoredColor) {
    // PWV5's five-bit height may round to zero while its RGB code and the
    // independent signed detail remain valid. Zero weight is missing color
    // evidence, not black. Positive weights must cancel exactly, even when tiny.
    return colorWeight > 0.0 ? weightedColor / colorWeight : authoredColor;
}

inline WaveTap linear_wave_tap(
        const device WaveSample *samples,
        uint levelOffset, uint levelCount,
        uint baseAnchor, float baseLocal, uint level) {
    WaveTap result{0.0, float3(0.0), 0.0, 0.0};
    if (levelCount == 0) {
        return result;
    }
    const uint divisor = mip_divisor(level);
    const uint anchor = baseAnchor / divisor;
    const uint remainder = baseAnchor % divisor;
    const float local =
        (float(remainder) + baseLocal) / float(divisor);
    const int left = int(anchor) + int(floor(local));
    if (left < 0 || left >= int(levelCount)) {
        return result;
    }
    const int right = min(left + 1, int(levelCount) - 1);
    const float phase = local - floor(local);
    const WaveSample leftSample =
        samples[levelOffset + uint(left)];
    const WaveSample rightSample =
        samples[levelOffset + uint(right)];
    result.height = mix(
        leftSample.height, rightSample.height, phase);
    result.weightedColor = mix(
        float3(leftSample.r, leftSample.g, leftSample.b)
            * leftSample.height,
        float3(rightSample.r, rightSample.g, rightSample.b)
            * rightSample.height,
        phase);
    result.colorWeight = result.height;
    result.valid = 1.0;
    return result;
}

inline WaveTap three_band_detail_tap(
        const device WaveSample *samples,
        uint levelOffset, uint levelCount,
        uint baseAnchor, float baseLocal, uint level,
        float pixelsPerSecond) {
    return linear_wave_tap(samples, levelOffset, levelCount,
        baseAnchor, baseLocal - 1.0, level);
}

inline EnvelopeTap sharp_envelope_tap(
        const device AudioEnvelopeSample *samples,
        uint levelOffset, uint levelCount,
        uint baseAnchor, float baseLocal, uint divisor) {
    EnvelopeTap result{0.0, 0.0, 0.0, 0.0, 0.0};
    if (levelCount == 0) {
        return result;
    }
    const uint anchor = baseAnchor / divisor;
    const uint remainder = baseAnchor % divisor;
    const float local =
        (float(remainder) + baseLocal) / float(divisor);
    const int whole = int(floor(local));
    const int left = int(anchor) + whole;
    if (left < 0 || left >= int(levelCount)) {
        return result;
    }
    float4 support[4];
    for (int tap = -1; tap <= 2; ++tap) {
        const AudioEnvelopeSample sample = samples[levelOffset + uint(clamp(
            left + tap, 0, int(levelCount) - 1))];
        support[tap + 1] = float4(
            float(sample.upper) / 65535.0,
            float(sample.lower) / 65535.0,
            float(sample.minimum) / 32767.0,
            float(sample.maximum) / 32767.0);
    }
    const float phase = local - float(whole);
    result.upper = monotone_hermite(
        support[0].x, support[1].x, support[2].x, support[3].x, phase);
    result.lower = monotone_hermite(
        support[0].y, support[1].y, support[2].y, support[3].y, phase);
    result.minimum = monotone_hermite(
        support[0].z, support[1].z, support[2].z, support[3].z, phase);
    result.maximum = monotone_hermite(
        support[0].w, support[1].w, support[2].w, support[3].w, phase);
    result.valid = 1.0;
    return result;
}

inline EnvelopeTap held_envelope_tap(
        const device AudioEnvelopeSample *samples,
        uint levelOffset, uint levelCount,
        uint baseAnchor, float baseLocal, uint divisor) {
    // Signed extrema stay on their authored song cells. The final profile
    // integral supplies spatial antialiasing; no temporal or neighbor blur.
    EnvelopeTap result{0.0, 0.0, 0.0, 0.0, 0.0};
    const int cell = int(baseAnchor / divisor) + int(floor(
        (float(baseAnchor % divisor) + baseLocal) / float(divisor)));
    if (cell < 0 || cell >= int(levelCount)) return result;
    const AudioEnvelopeSample sample = samples[levelOffset + uint(cell)];
    result.upper = float(sample.upper) / 65535.0;
    result.lower = float(sample.lower) / 65535.0;
    result.minimum = float(sample.minimum) / 32767.0;
    result.maximum = float(sample.maximum) / 32767.0;
    result.valid = 1.0;
    return result;
}

// The finest signed cells define one song-space curve at every zoom. A
// 32-cell range index accelerates only its integer knots; it never supplies
// a second contour or changes the source/time footprint.
inline float4 envelope_extrema(float4 value, AudioEnvelopeSample sample) {
    return float4(max(value.xy, float2(sample.upper, sample.lower)),
        min(value.z, float(sample.minimum)),
        max(value.w, float(sample.maximum)));
}

inline float4 finest_envelope_range(
        const device AudioEnvelopeSample *samples, uint levelOffset,
        uint first, uint last, uint rangeOffset, uint rangeLeafCount) {
    float4 value = float4(0.0, 0.0, 32767.0, -32768.0);
    if (rangeLeafCount == 0) {
        // Standalone render helpers may supply a finest stream without the
        // runtime-owned index. Production uploads always prepare the index.
        for (uint index = first; index <= last; ++index) {
            value = envelope_extrema(value, samples[levelOffset + index]);
        }
        return value;
    }
    uint begin = first;
    uint end = last + 1u;
    while (begin < end && (begin % 32u) != 0u) {
        value = envelope_extrema(value, samples[levelOffset + begin]);
        ++begin;
    }
    while (begin < end && (end % 32u) != 0u) {
        --end;
        value = envelope_extrema(value, samples[levelOffset + end]);
    }
    uint left = rangeLeafCount + begin / 32u;
    uint right = rangeLeafCount + end / 32u;
    while (left < right) {
        if ((left & 1u) != 0u) {
            value = envelope_extrema(value, samples[rangeOffset + left]);
            ++left;
        }
        if ((right & 1u) != 0u) {
            --right;
            value = envelope_extrema(value, samples[rangeOffset + right]);
        }
        left >>= 1u;
        right >>= 1u;
    }
    return value;
}

inline EnvelopeTap footprint_envelope_tap(
        const device AudioEnvelopeSample *samples,
        uint levelOffset, uint levelCount, uint divisor,
        uint baseAnchor, float baseLocal, float footprint,
        uint rangeOffset, uint rangeLeafCount) {
    EnvelopeTap result{0.0, 0.0, 0.0, 0.0, 0.0};
    if (levelCount == 0 || divisor == 0) return result;
    const float local = (float(baseAnchor % divisor) + baseLocal) / float(divisor);
    const int whole = int(floor(local));
    const int center = int(baseAnchor / divisor) + whole;
    if (center < 0 || center >= int(levelCount)) return result;
    const float phase = local - float(whole);
    // A finest packet already covers one source cell. Expand only the
    // excess physical-pixel footprint; final pixel coverage is integrated
    // once by the existing song-lattice profile, including close carriers.
    const float radius = max(0.0, footprint / float(divisor) - 1.0) * 0.5;
    const float begin = max(-float(center), phase - radius);
    const float end = min(float(levelCount - 1u - uint(center)), phase + radius);
    float4 bounds[2];
    for (uint side = 0; side < 2; ++side) {
        const float offset = side == 0 ? begin : end;
        const int step = int(floor(offset));
        const int index = clamp(center + step, 0, int(levelCount) - 1);
        const AudioEnvelopeSample left = samples[levelOffset + uint(index)];
        const AudioEnvelopeSample right = samples[levelOffset
            + uint(min(index + 1, int(levelCount) - 1))];
        bounds[side] = mix(float4(left.upper, left.lower, left.minimum, left.maximum),
            float4(right.upper, right.lower, right.minimum, right.maximum), offset - float(step));
    }
    float4 value = float4(max(bounds[0].xy, bounds[1].xy),
        min(bounds[0].z, bounds[1].z), max(bounds[0].w, bounds[1].w));
    const int first = max(0, center + int(ceil(begin)));
    const int last = min(int(levelCount) - 1, center + int(floor(end)));
    if (first <= last) {
        const float4 interior = finest_envelope_range(
            samples, levelOffset, uint(first), uint(last), rangeOffset, rangeLeafCount);
        value = float4(max(value.xy, interior.xy),
            min(value.z, interior.z), max(value.w, interior.w));
    }
    result.upper = value.x / 65535.0;
    result.lower = value.y / 65535.0;
    result.minimum = value.z / 32767.0;
    result.maximum = value.w / 32767.0;
    result.valid = 1.0;
    return result;
}

inline WaveAttribute linear_attribute(
        const device WaveAttribute *attributes, uint count, float coordinate) {
    const float bounded = clamp(
        coordinate, 0.0, max(0.0, float(count) - 1.0));
    const int left = int(floor(bounded));
    const int right = min(left + 1, int(count) - 1);
    const float phase = bounded - float(left);
    WaveAttribute result;
    result.colorAndUpper = mix(
        attributes[uint(left)].colorAndUpper,
        attributes[uint(right)].colorAndUpper,
        phase);
    result.lowerAndColorWeight = mix(
        attributes[uint(left)].lowerAndColorWeight,
        attributes[uint(right)].lowerAndColorWeight,
        phase);
    return result;
}

inline float signed_interval_occupancy(
        const device AudioEnvelopeSample *samples,
        uint fineOffset, uint fineCount, uint fineDivisor,
        uint coarseCell, uint coarseDivisor,
        float coarseMinimum, float coarseMaximum, float minimumWidth) {
    if (fineCount == 0 || fineDivisor == 0 || coarseDivisor <= fineDivisor) return 1.0;
    const uint begin = coarseCell * coarseDivisor;
    const uint end = begin + coarseDivisor;
    const uint first = begin / fineDivisor;
    const uint last = min(fineCount, (end + fineDivisor - 1u) / fineDivisor);
    // The accepted close ladders need at most three overlapping fine cells.
    if (first >= last || last - first > 4u) return 1.0;
    float fineArea = 0.0;
    float coveredSpan = 0.0;
    for (uint cell = first; cell < last; ++cell) {
        const uint left = max(begin, cell * fineDivisor);
        const uint right = min(end, (cell + 1u) * fineDivisor);
        const float overlap = float(right - left);
        const AudioEnvelopeSample fine = samples[fineOffset + cell];
        const float width = max(abs(float(fine.maximum) - float(fine.minimum)) / 32767.0, minimumWidth);
        fineArea += width * overlap;
        coveredSpan += overlap;
    }
    const float coarseWidth = max(abs(coarseMaximum - coarseMinimum), minimumWidth);
    return saturate(fineArea / max(coveredSpan * coarseWidth, 1e-8));
}

inline float wide_interval_occupancy(
        const device AudioEnvelopeSample *samples,
        uint fineOffset, uint fineCount, uint fineDivisor,
        uint coarseCell, uint coarseDivisor,
        float coarseMinimum, float coarseMaximum, float minimumWidth) {
    if (fineCount == 0 || fineDivisor == 0 || coarseDivisor <= fineDivisor) return 1.0;
    const uint begin = coarseCell * coarseDivisor;
    const uint end = begin + coarseDivisor;
    const uint first = begin / fineDivisor;
    const uint last = min(fineCount, (end + fineDivisor - 1u) / fineDivisor);
    if (first >= last || last - first > 256u) return 1.0;
    float area = 0.0;
    float span = 0.0;
    for (uint cell = first; cell < last; ++cell) {
        const float overlap = float(min(end, (cell + 1u) * fineDivisor)
            - max(begin, cell * fineDivisor));
        const AudioEnvelopeSample fine = samples[fineOffset + cell];
        area += max(abs(float(fine.maximum) - float(fine.minimum)) / 32767.0, minimumWidth) * overlap;
        span += overlap;
    }
    const float width = max(abs(coarseMaximum - coarseMinimum), minimumWidth);
    return saturate(area / max(span * width, 1e-8));
}

inline float3 interval_occupancy_color(
        float3 color, float occupancy,
        float3 background = float3(13.0, 14.0, 18.0) / 255.0) {
    return mix(background, color, occupancy);
}

// Native BLUE uses spectral ratio palettes and encoded-color gradients.
// Seven 10-dB anchors express each 61-entry ramp (within one display code).
// These fields never own geometry, opacity or the playback clock.
struct BluePalette { float3 outer; float3 inner; float2 radii; };
constant float3 kBlueOuterPurple[7] = {
    float3(51.000000, 134.000000, 206.000000),
    float3(60.000015, 89.000000, 192.000061),
    float3(67.000008, 70.999969, 198.000122),
    float3(70.000038, 60.999969, 234.000183),
    float3(80.000038, 59.999985, 255.000244),
    float3(80.000038, 59.999985, 255.000244),
    float3(80.000038, 59.999985, 255.000244)
};
constant float3 kBlueOuterCyan[7] = {
    float3(51.000000, 134.000000, 206.000000),
    float3(36.000000, 155.999969, 187.000061),
    float3(35.000015, 185.999969, 200.000092),
    float3(33.000008, 197.000031, 205.000092),
    float3(32.000023, 204.000000, 209.000031),
    float3(27.500015, 206.624969, 209.874969),
    float3(23.000008, 209.249939, 210.749908)
};
constant float3 kBlueInnerPurple[7] = {
    float3(255.000000, 255.000000, 255.000000),
    float3(220.000000, 255.000000, 255.000000),
    float3(91.999969, 133.000031, 255.000000),
    float3(68.999939, 94.000023, 218.000031),
    float3(64.999924, 87.000053, 209.000092),
    float3(63.999939, 94.000023, 212.000122),
    float3(62.999954, 100.999992, 215.000153)
};
constant float3 kBlueInnerCyan[7] = {
    float3(255.000000, 255.000000, 255.000000),
    float3(85.000000, 255.000000, 255.000000),
    float3(61.999973, 210.000000, 210.000000),
    float3(23.000000, 165.000000, 210.000000),
    float3(23.000000, 165.000000, 210.000000),
    float3(23.000000, 165.000000, 210.000000),
    float3(23.000000, 165.000000, 210.000000)
};

inline uint blue_db_index(float value) {
    return uint(clamp(rint(value), 0.0, 60.0));
}
inline float blue_db(float numerator, float denominator) {
    const float epsilon = 1.1920928955078125e-7;
    if (numerator <= epsilon) return denominator > epsilon ? -60.0 : 0.0;
    if (denominator <= epsilon) return 60.0;
    return clamp(20.0 * log10(numerator / denominator), -60.0, 60.0);
}
inline float3 blue_lut(constant float3 *table, uint index) {
    const uint left = min(index / 10u, 5u);
    return mix(table[left], table[left + 1u], float(index - left * 10u) * 0.1);
}
inline float3 blue_high_color(float mid, float high) {
    const float db = blue_db(mid, high);
    const float3 greenBlue = blue_lut(kBlueInnerCyan, blue_db_index(db));
    return float3(blue_lut(kBlueInnerCyan, blue_db_index(db + 5.0)).r,
                  greenBlue.g, greenBlue.b);
}
inline BluePalette native_blue_palette(float3 spectrum) {
    const float3 levels = max(spectrum, float3(0.0));
    const float a = levels.r, b = levels.g, c = levels.b;
    const float total = a + b + c;
    if (total <= 1.1920928955078125e-7) {
        // No spectral classification must not hide an audible interval.
        // A genuinely empty contour still premultiplies this color by zero.
        const float3 base = float3(51.0,134.0,206.0) / 255.0;
        return {base, base, float2(0.0)};
    }
    const float3 outer = a > b
        ? blue_lut(kBlueOuterPurple, blue_db_index(blue_db(a,b)))
        : blue_lut(kBlueOuterCyan, blue_db_index(blue_db(b,a)));
    float3 inner;
    if (a > b && b > c) inner = outer;
    else if (a > b && c > b)
        inner = blue_lut(kBlueInnerPurple, blue_db_index(blue_db(a,c)));
    else if (b >= a && b >= c)
        inner = a+c > 1.1920928955078125e-7
            ? mix(blue_lut(kBlueOuterCyan, blue_db_index(blue_db(b,a))),
                  blue_high_color(b,c), c/(a+c)) : outer;
    else inner = blue_high_color(b,c);
    return {saturate(floor(outer) / 255.0), saturate(floor(inner) / 255.0),
            float2((b+c)/total, c/total)};
}
inline float3 blue_interval_color(float3 outer, float3 inner, float2 radii,
        float radial, float antialiasRadius) {
    const float3 middle = (outer + inner) * 0.5;
    float3 color = mix(middle, outer, saturate(radial));
    const float aa = max(antialiasRadius, 1e-6);
    if (radii.x > 0.0) color = mix(color,
        mix(inner, middle, saturate(radial / radii.x)),
        saturate((radii.x + aa - radial)/(2.0*aa)));
    if (radii.y > 0.0) color = mix(color, inner,
        saturate((radii.y + aa - radial)/(2.0*aa)));
    return color;
}

inline float3 reference_wave_color(
        const device WaveSample *samples,
        const device AudioEnvelopeSample *detail,
        constant Uniforms &u, WaveAttributeClock clock,
        float secondOffset, float scale, bool rgbOccupancy = true) {
    // Sonny's reference is the 92 pt/s RGB display. Evaluate its palette on
    // the song clock at every zoom; geometry alone chooses a variable LOD.
    // Neither wider peak bins nor close-detail occupancy may brighten/dim it.
    const float referencePixels = 92.0;
    const uint level = detail_lod(u.samplesPerSecond / (referencePixels * scale), u.waveMipCount);
    const float local = clock.wavePhase + secondOffset * u.samplesPerSecond;
    const float offset = 0.5 * u.samplesPerSecond / (referencePixels * scale);
    const WaveTap center = wave_tap(samples,u.waveMipOffsets[level],u.waveMipCounts[level],clock.waveIndex,local,level);
    const WaveTap left = wave_tap(samples,u.waveMipOffsets[level],u.waveMipCounts[level],clock.waveIndex,local-offset,level);
    const WaveTap right = wave_tap(samples,u.waveMipOffsets[level],u.waveMipCounts[level],clock.waveIndex,local+offset,level);
    const bool neighbors = left.valid > 0.0 && right.valid > 0.0;
    const float3 weighted = neighbors ? (left.weightedColor + 2.0*center.weightedColor + right.weightedColor)*0.25 : center.weightedColor;
    const float weight = neighbors ? (left.colorWeight + 2.0*center.colorWeight + right.colorWeight)*0.25 : center.colorWeight;
    float3 color = recover_rgb_color(weighted,weight,
        linear_wave_color(samples,u.waveMipOffsets[level],u.waveMipCounts[level],clock.waveIndex,local,level));
    if (!rgbOccupancy || u.waveformMode != 2 || u.audioDetailSampleCount == 0 || u.audioDetailMipCount == 0) return color;
    const float footprint = u.audioDetailSamplesPerSecond / (referencePixels * scale);
    const uint detailLevel = audio_detail_lod(footprint,u.audioDetailMipDivisors,u.audioDetailMipCount);
    const uint divisor = u.audioDetailMipDivisors[detailLevel];
    const float detailLocal = clock.detailPhase + secondOffset*u.audioDetailSamplesPerSecond;
    const EnvelopeTap centerDetail = sharp_envelope_tap(detail,u.audioDetailMipOffsets[detailLevel],u.audioDetailMipCounts[detailLevel],clock.detailIndex,detailLocal,divisor);
    if (centerDetail.valid <= 0.0) return color;
    const EnvelopeTap leftDetail = sharp_envelope_tap(detail,u.audioDetailMipOffsets[detailLevel],u.audioDetailMipCounts[detailLevel],clock.detailIndex,detailLocal-footprint*1.5,divisor);
    const EnvelopeTap rightDetail = sharp_envelope_tap(detail,u.audioDetailMipOffsets[detailLevel],u.audioDetailMipCounts[detailLevel],clock.detailIndex,detailLocal+footprint*1.5,divisor);
    float minimum = centerDetail.minimum, maximum = centerDetail.maximum;
    if (leftDetail.valid > 0.0 && rightDetail.valid > 0.0) {
        minimum = min(minimum,(leftDetail.minimum+2.0*minimum+rightDetail.minimum)*0.25);
        maximum = max(maximum,(leftDetail.maximum+2.0*maximum+rightDetail.maximum)*0.25);
    }
    const int cell = int(clock.detailIndex/divisor) + int(floor((float(clock.detailIndex%divisor)+detailLocal)/float(divisor)));
    if (cell < 0) return color;
    const float halfHeight = max(4.0,(u.heightPoints-49.0)*0.5-4.0);
    const float occupancy = wide_interval_occupancy(detail,u.audioDetailMipOffsets[0],u.audioDetailMipCounts[0],u.audioDetailMipDivisors[0],uint(cell),divisor,minimum,maximum,1.0/(scale*halfHeight));
    const float3 background = display_srgb_to_linear(float3(13.0,14.0,18.0)/255.0);
    return linear_to_display_srgb(interval_occupancy_color(
        display_srgb_to_linear(color),mix(1.0,occupancy,0.25),background));
}

// Reference-area brightness for red-dominant RGB foreground only.
// Geometry, coverage, clocks and authored source palettes remain unchanged.
constant uint kRedReferenceMaxTaps = 128u;
inline uint red_reference_tap_count(float footprint, float referenceFootprint) {
    if (!isfinite(footprint) || !isfinite(referenceFootprint)
            || footprint <= 0.0 || referenceFootprint <= 0.0) return 0u;
    // Min/max of a finest piecewise-linear curve has corners at source knots.
    // Reference-footprint spacing alone undersamples those corners. Bound the
    // integration step to one quarter of a finest source cell as well.
    const float spacing = min(referenceFootprint * 0.5, 0.25);
    const float required = max(1.0, ceil(footprint / spacing));
    return required <= float(kRedReferenceMaxTaps) ? uint(required) : 0u;
}
inline float red_reference_primary_weight(float3 unbiasedAuthoredRGB) {
    const float competing = max(unbiasedAuthoredRGB.g, unbiasedAuthoredRGB.b);
    if (!all(isfinite(unbiasedAuthoredRGB)) || unbiasedAuthoredRGB.r <= 0.0
            || unbiasedAuthoredRGB.r <= competing) return 0.0;
    return saturate((unbiasedAuthoredRGB.r - competing) / unbiasedAuthoredRGB.r);
}
inline float red_reference_scale_gain(float areaGain, float3 unbiasedAuthoredRGB) {
    const float weight = red_reference_primary_weight(unbiasedAuthoredRGB);
    return 1.0 - weight * (1.0 - saturate(areaGain));
}
inline float3 red_reference_scale_linear_foreground(
        float3 encodedForeground, float3 unbiasedAuthoredRGB, float areaGain) {
    // Preserve exact +5..12/nonred bytes: no transfer round-trip on identity.
    const float gain = red_reference_scale_gain(areaGain, unbiasedAuthoredRGB);
    if (gain >= 1.0) return encodedForeground;
    return linear_to_display_srgb(display_srgb_to_linear(encodedForeground) * gain);
}
inline float red_reference_signed_area_gain(
        const device AudioEnvelopeSample *detail, constant Uniforms &u,
        uint anchor, float local, float footprint,
        float currentMinimum, float currentMaximum, float minimumSpan) {
    if (!isfinite(currentMinimum) || !isfinite(currentMaximum)
            || !isfinite(minimumSpan) || minimumSpan <= 0.0
            || u.audioDetailSampleCount == 0u || u.audioDetailMipCount == 0u
            || u.audioDetailMipCounts[0] == 0u || u.audioDetailMipDivisors[0] == 0u) return 1.0;
    const float referenceFootprint = u.audioDetailSamplesPerSecond
        / (128.0 * max(1.0, u.drawableScale));
    const uint count = red_reference_tap_count(footprint, referenceFootprint);
    // A zero count is explicitly unsupported; preflight must expose this.
    if (count == 0u) return 1.0;
    float referenceSum = 0.0;
    for (uint tap = 0u; tap < count; ++tap) {
        const float offset = ((float(tap) + 0.5) / float(count) - 0.5) * footprint;
        const EnvelopeTap sample = footprint_envelope_tap(detail,
            u.audioDetailMipOffsets[0], u.audioDetailMipCounts[0],
            u.audioDetailMipDivisors[0], anchor, local + offset,
            referenceFootprint, u.audioDetailRangeOffset, u.audioDetailRangeLeafCount);
        if (sample.valid <= 0.0) return 1.0;
        referenceSum += max(minimumSpan, sample.maximum - sample.minimum);
    }
    const float currentSpan = max(minimumSpan, currentMaximum - currentMinimum);
    return min(1.0, (referenceSum / float(count)) / currentSpan);
}
inline float red_reference_area_gain(
        const device AudioEnvelopeSample *detail, constant Uniforms &u,
        uint anchor, float local, float footprint,
        float currentMinimum, float currentMaximum, float minimumSpan) {
    // MAIN ONLY: exact reference/inward bypass, before any detail read.
    if (u.waveformMode != 2u || u.pixelsPerSecond >= 128.0) return 1.0;
    return red_reference_signed_area_gain(detail,u,anchor,local,footprint,
        currentMinimum,currentMaximum,minimumSpan);
}
inline float red_reference_overview_height(
        const device WaveSample *samples, constant Uniforms &u,
        uint anchor, float local, float footprint, uint level) {
    // Original eight midpoint samples / positive same-LOD reconstruction.
    float height = 0.0;
    for (uint tap = 0u; tap < 8u; ++tap) {
        const float offset = ((float(tap) + 0.5) / 8.0 - 0.5) * footprint;
        const WaveTap sample = wave_tap(samples,u.waveMipOffsets[level],
            u.waveMipCounts[level],anchor,local+offset,level);
        if (sample.valid <= 0.0) return -1.0;
        height += sample.height;
    }
    return height / 8.0;
}
inline float red_reference_overview_area_gain(
        const device WaveSample *samples, constant Uniforms &u,
        uint anchor, float local, float footprint, float minimumSpan) {
    // OVERVIEW ONLY: its own whole-track footprint, NEVER main pixelsPerSecond.
    if (u.waveformMode != 2u || u.sampleCount == 0u || u.waveMipCount == 0u
            || !isfinite(minimumSpan) || minimumSpan <= 0.0) return 1.0;
    const float referenceFootprint = u.samplesPerSecond
        / (128.0 * max(1.0, u.drawableScale));
    const uint count = red_reference_tap_count(footprint, referenceFootprint);
    if (count == 0u) return 1.0;
    const uint currentLevel = detail_lod(footprint,u.waveMipCount);
    const uint referenceLevel = detail_lod(referenceFootprint,u.waveMipCount);
    const float currentHeight = red_reference_overview_height(samples,u,anchor,local,footprint,currentLevel);
    if (currentHeight == -1.0) return 1.0;
    float referenceSum = 0.0;
    for (uint tap = 0u; tap < count; ++tap) {
        const float offset = ((float(tap)+0.5)/float(count)-0.5)*footprint;
        const float height = red_reference_overview_height(samples,u,anchor,local+offset,
            referenceFootprint,referenceLevel);
        if (height == -1.0) return 1.0;
        referenceSum += max(minimumSpan,2.0*height);
    }
    return min(1.0,(referenceSum/float(count))/max(minimumSpan,2.0*currentHeight));
}

inline WaveAttribute evaluate_wave_attribute(
        const device WaveSample *samples, constant Uniforms &u,
        const device AudioEnvelopeSample *audioDetailSamples,
        WaveAttributeClock clock, uint id, bool audioGeometry, bool displayColor) {
    const float scale = max(1.0, u.drawableScale);
    const float samplesPerPixel =
        max(1.0, u.waveAttributeSamplesPerPixel);
    const float secondOffset =
        float(id % kWaveAttributeClockBlock)
        / max(1.0, u.pixelsPerSecond * scale * samplesPerPixel);
    const float waveFootprint = u.samplesPerSecond
        / max(1.0, u.pixelsPerSecond * scale);
    const uint requestedWaveLevel = detail_lod(
        waveFootprint, u.waveMipCount);
    // Preserve original 150-Hz PWV7 rows at close zoom.
    const uint waveLevel = requestedWaveLevel;
    const WaveTap sharpWave = u.waveformMode == 3
        ? three_band_detail_tap(
            samples,
            u.waveMipOffsets[waveLevel],
            u.waveMipCounts[waveLevel],
            clock.waveIndex,
            clock.wavePhase + secondOffset * u.samplesPerSecond,
            waveLevel, u.pixelsPerSecond)
        : sharp_wave_tap(
            samples,
            u.waveMipOffsets[waveLevel],
            u.waveMipCounts[waveLevel],
            clock.waveIndex,
            clock.wavePhase + secondOffset * u.samplesPerSecond,
            waveLevel);
    if (sharpWave.valid == 0.0) {
        return {float4(0.0), float4(0.0)};
    }
    // Positive cubic reconstruction removes moving mip-lattice corners at
    // 24-384 px/s. At the close stops sharpWave owns geometry instead:
    // BLUE/RGB subsequently use linear signed detail, while 3BAND linearly
    // connects its independent PWV7 band samples. The latter is essential:
    // holding each row produces coarse stair steps instead of Rekordbox's
    // clean straight slopes. Zoom is fixed during playback, so the blend never
    // changes phase from frame to frame.
    const float stableKernel = 1.0 - smoothstep(
        384.0, 576.0, u.pixelsPerSecond);
    const WaveTap smoothWave = wave_tap(
        samples,
        u.waveMipOffsets[waveLevel],
        u.waveMipCounts[waveLevel],
        clock.waveIndex,
        clock.wavePhase + secondOffset * u.samplesPerSecond,
        waveLevel);
    // The renderer accepts only the thirteen canonical zoom levels. The
    // BLUE/RGB wide and midrange stops share the symmetric same-LOD
    // [1, 2, 1] reconstruction. Preserve 3BAND's independent wide profile
    // and the accepted close facets; never filter moving final pixels.
    const float midrangeFilter =
        (u.waveformMode != 3 || u.pixelsPerSecond >= 64.0) && u.pixelsPerSecond < 384.0
        ? 1.0 : 0.0;
    const float filterSeconds =
        0.5 / max(1.0, u.pixelsPerSecond * scale);
    const float waveFilterOffset =
        filterSeconds * u.samplesPerSecond;
    const float waveLocal =
        clock.wavePhase + secondOffset * u.samplesPerSecond;
    const WaveTap leftSmoothWave = wave_tap(
        samples,
        u.waveMipOffsets[waveLevel],
        u.waveMipCounts[waveLevel],
        clock.waveIndex,
        waveLocal - waveFilterOffset,
        waveLevel);
    const WaveTap rightSmoothWave = wave_tap(
        samples,
        u.waveMipOffsets[waveLevel],
        u.waveMipCounts[waveLevel],
        clock.waveIndex,
        waveLocal + waveFilterOffset,
        waveLevel);
    const float waveFilter = midrangeFilter
        * leftSmoothWave.valid * rightSmoothWave.valid;
    WaveTap stableWave = smoothWave;
    stableWave.height = mix(
        smoothWave.height,
        (leftSmoothWave.height
            + 2.0 * smoothWave.height
            + rightSmoothWave.height) * 0.25,
        waveFilter);
    stableWave.weightedColor = mix(
        smoothWave.weightedColor,
        (leftSmoothWave.weightedColor
            + 2.0 * smoothWave.weightedColor
            + rightSmoothWave.weightedColor) * 0.25,
        waveFilter);
    stableWave.colorWeight = mix(
        smoothWave.colorWeight,
        (leftSmoothWave.colorWeight
            + 2.0 * smoothWave.colorWeight
            + rightSmoothWave.colorWeight) * 0.25,
        waveFilter);
    if (u.waveformMode == 3 && midrangeFilter > 0.0) {
        // Retain each band's own center peak through the middle zooms, as
        // signed RGB already does. Keep PWV7's independent calibrated layers.
        stableWave.weightedColor = max(sharpWave.weightedColor, stableWave.weightedColor);
        stableWave.height = max(max(stableWave.weightedColor.r,
            stableWave.weightedColor.g), stableWave.weightedColor.b);
        stableWave.colorWeight = stableWave.height;
    }
    const float heightWeight = mix(
        sharpWave.colorWeight, stableWave.colorWeight, stableKernel);
    const float3 weightedColor = mix(
        sharpWave.weightedColor,
        stableWave.weightedColor,
        stableKernel);
    float3 color = weightedColor
        / max(heightWeight, 0.0001);
    if (displayColor && u.waveformMode != 3)
        color = reference_wave_color(samples,audioDetailSamples,u,clock,secondOffset,scale);
    float height = mix(
        sharpWave.height, stableWave.height, stableKernel);
    float upperHeight = height;
    // Before the mode streams arrive, the compact overview uses the legacy
    // symmetric surface (mode 0). Its lower side is a positive magnitude;
    // only BLUE/RGB's signed-interval renderer consumes a negative minimum.
    float lowerHeight = u.waveformMode == 1 || u.waveformMode == 2
        ? -height : height;
    // BLUE and RGB use close-resolution audio geometry together with their
    // authored PWV3/PWV5 amplitude and color. 3BAND remains three native
    // PWV7 layers and bypasses the audio contour.
    if (audioGeometry && u.waveformMode != 3
            && u.audioDetailSampleCount > 0
            && u.audioDetailMipCount > 0) {
        // BLUE and RGB both use the literal signed min/max trace at close
        // resolution. Filling separate positive/negative envelopes back to
        // zero creates a false center seam and solid mirrored lobes; the
        // signed interval preserves the actual carrier crossing instead.
        const float detailFootprint = u.audioDetailSamplesPerSecond
            / max(1.0, u.pixelsPerSecond * scale);
        const EnvelopeTap signedDetail = footprint_envelope_tap(
            audioDetailSamples, u.audioDetailMipOffsets[0],
            u.audioDetailMipCounts[0], u.audioDetailMipDivisors[0],
            clock.detailIndex,
            clock.detailPhase + secondOffset * u.audioDetailSamplesPerSecond,
            detailFootprint, u.audioDetailRangeOffset, u.audioDetailRangeLeafCount);
        if (signedDetail.valid > 0.0) {
            upperHeight = signedDetail.maximum;
            lowerHeight = signedDetail.minimum;
            height = max(abs(upperHeight), abs(lowerHeight));
        }
    }

    // Thicken only the main PWV7 display layers. Their relative heights,
    // reconstruction and independent contour remain native; caches stay intact.
    if (u.waveformMode == 3) {
        const float3 bands = min(color * height * 1.35, float3(1.0));
        height = max(max(bands.r, bands.g), bands.b);
        color = bands / max(height, 0.0001);
        upperHeight = lowerHeight = height;
    }
    // Store premultiplied RGB on the fixed lattice. Interpolating straight
    // color and height separately, then multiplying them in the fragment,
    // creates a quadratic signal whose five-point trapezoid changes slightly
    // with playback phase. Preserve the SAME weight alongside RGB: deriving
    // it again from interpolated signed bounds shrinks it at zero crossings
    // and where the dominant boundary changes, spuriously whitening colors.
    return {float4(color * height, upperHeight),
        float4(lowerHeight, height, 0.0, 0.0)};
}

kernel void wave_attribute_kernel(
        const device WaveSample *samples [[buffer(0)]],
        constant Uniforms &u [[buffer(1)]],
        const device AudioEnvelopeSample *audioDetailSamples [[buffer(4)]],
        device WaveAttribute *attributes [[buffer(5)]],
        const device WaveAttributeClock *clocks [[buffer(6)]],
        const device WaveSample *geometrySamples [[buffer(7)]],
        constant Uniforms &geometryUniforms [[buffer(8)]],
        device float4 *blueInnerAttributes [[buffer(9)]],
        uint id [[thread_position_in_grid]]) {
    if (id >= u.waveAttributeCount
            || u.sampleCount == 0 || u.waveMipCount == 0) return;
    const WaveAttributeClock clock = clocks[id / kWaveAttributeClockBlock];
    // PWV7 owns all three independent 3BAND contours, not RGB's audio trace.
    if (u.waveformMode == 3) {
        attributes[id] = evaluate_wave_attribute(
            samples, u, audioDetailSamples, clock, id, false, true);
        return;
    }
    // BLUE and RGB share the accepted RGB contour and song lattice.
    WaveAttribute geometry = evaluate_wave_attribute(
        geometrySamples, geometryUniforms, audioDetailSamples, clock, id, true,
        u.waveformMode == 0 || u.waveformMode == 2);
    if (u.waveformMode == 2u
            && u.pixelsPerSecond < 128.0 && geometry.lowerAndColorWeight.y > 0.0
            && u.audioDetailSampleCount > 0u && u.audioDetailMipCount > 0u) {
        const float scale = max(1.0, u.drawableScale);
        const float secondOffset = float(id % kWaveAttributeClockBlock)
            / max(1.0, u.pixelsPerSecond * scale * max(1.0, u.waveAttributeSamplesPerPixel));
        // Select the authored red family before the existing display occupancy
        // bias. Scale every linear foreground channel together; bounds and the
        // original color premultiplication weight remain byte-identical.
        const float3 authored = reference_wave_color(geometrySamples,
            audioDetailSamples, geometryUniforms, clock, secondOffset, scale, false);
        if (red_reference_primary_weight(authored) > 0.0) {
            const float footprint = u.audioDetailSamplesPerSecond
                / max(1.0, u.pixelsPerSecond * scale);
            const float local = clock.detailPhase
                + secondOffset * u.audioDetailSamplesPerSecond;
            const float halfHeight = max(4.0, (u.heightPoints - 49.0) * 0.5 - 2.0);
            const float areaGain = red_reference_area_gain(audioDetailSamples, u,
                clock.detailIndex, local, footprint, geometry.lowerAndColorWeight.x,
                geometry.colorAndUpper.a, 1.0 / (scale * halfHeight));
            if (red_reference_scale_gain(areaGain, authored) < 1.0) {
                const float weight = geometry.lowerAndColorWeight.y;
                const float3 foreground = geometry.colorAndUpper.rgb / weight;
                geometry.colorAndUpper.rgb = red_reference_scale_linear_foreground(
                    foreground, authored, areaGain) * weight;
            }
        }
    }
    if (u.waveformMode == 1) {
        const float scale = max(1.0, u.drawableScale);
        const float secondOffset = float(id % kWaveAttributeClockBlock)
            / max(1.0, u.pixelsPerSecond * scale * max(1.0, u.waveAttributeSamplesPerPixel));
        // Reuse the accepted, resident song-color field. PWV5 ratios are
        // display proxies for the native filters; no extra audio DSP is needed.
        const BluePalette palette = native_blue_palette(reference_wave_color(
            geometrySamples, audioDetailSamples, geometryUniforms,
            clock, secondOffset, scale, false));
        const float weight = geometry.lowerAndColorWeight.y;
        geometry.colorAndUpper.rgb = palette.outer * weight;
        geometry.lowerAndColorWeight.zw = palette.radii * weight;
        blueInnerAttributes[id] = float4(palette.inner * weight, weight);
    }
    attributes[id] = geometry;
}

// Precompute the miniature's independent whole-track reference once per
// immutable source/width/scale. Fragment work is one cached gain read per pixel.
kernel void rgb_red_overview_gain_kernel(
        const device WaveSample *samples [[buffer(0)]],
        constant Uniforms &u [[buffer(1)]],
        device float *gains [[buffer(9)]],
        uint id [[thread_position_in_grid]]) {
    if (id >= u.drawableWidthPixels) return;
    if (u.waveformMode != 2u
            || u.sampleCount == 0u || u.waveMipCount == 0u) {
        gains[id] = 1.0;return;
    }
    const float xPoints = (float(id) + 0.5) / max(1.0, u.drawableScale);
    const float position = clamp(xPoints / max(1.0, u.widthPoints),
        0.0, 0.999999) * float(u.sampleCount);
    const uint anchor = min(uint(floor(position)), u.sampleCount - 1u);
    const float local = position - floor(position);
    const float footprint = float(u.sampleCount) / max(1.0, float(u.drawableWidthPixels));
    // A zero-height authored PWV5 fallback remains explicitly uncalibrated;
    // the helper retains identity instead of guessing its signed-detail area.
    gains[id] = red_reference_overview_area_gain(samples, u, anchor, local,
        footprint, 1.0 / (11.0 * max(1.0, u.drawableScale)));
}

// Eight midpoint taps per physical pixel, at the footprint-matched LOD.
//
// kLodBias MUST STAY 0. It was 2 -- deliberately selecting a mip two levels
// sharper -- on the theory that supersampling "buys" mip bias and recovers
// real detail. That was wrong, and it is what made the middle zooms fuzzy.
// A negative bias puts four to eight independent envelope values under a
// single physical pixel, and a pixel cannot display more than about one.
// The surplus does not become detail; it becomes content above the pixel
// Nyquist, which turns into per-frame flicker as the song sweeps past. On a
// real track, measured as the share of coverage energy above the pixel
// Nyquist, bias 2 scored 0.062 mean / 0.147 worst against bias 0's
// 0.029 / 0.066 -- worse at every one of the thirteen zooms.
//
// Cubic reconstruction uses four positive-weight support samples per tap.
// Eight taps therefore retain the same 32 envelope reads as the old sixteen
// two-sample linear taps while removing the lattice corners. The taps feed
// `profile_coverage`; they never buy detail the display cannot show.
constant uint kIntegrationTaps = 8u;
constant float kLodBias = 0.0;

inline float integration_offset(uint tap, uint count) {
    // Symmetric midpoints across the footprint. count == 4 would reproduce
    // the original {-0.375, -0.125, 0.125, 0.375} pattern exactly.
    return (float(tap) + 0.5) / float(count) - 0.5;
}

inline uint biased_lod(float lodFootprint, uint mipCount) {
    // ONE level, never a blend of two.
    //
    // Mip levels are song-anchored maxima on power-of-two lattices, so level
    // N quantizes every 2^N bins and level N+1 every 2^(N+1). Blending their
    // coverage scrolls two differently-quantized lattices at the same speed
    // and they beat against each other. The artifact tracked the fractional
    // part of the LOD exactly: at 32/64/128/256/576 px/s it lands near 0.62
    // and the edges were bad, while at 24/48/92/184/384 px/s it lands near
    // 0.05, one level dominates, and they were clean.
    //
    // Continuous blending only ever protected zoom *transitions*, and zoom is
    // thirteen fixed steps, so the footprint -- and this level -- is constant
    // for the whole of playback.
    // CEIL, not floor or round. Mip levels are powers of two but the thirteen
    // zoom steps are not, so flooring strands every other zoom at ~1.54
    // envelope values per pixel while its neighbours sit at ~1.03, and even
    // rounding leaves up to 1.41. Above one value per pixel the surplus is
    // undisplayable: it is the hairy comb along the contour that rewrites
    // itself every frame, measured on a real recording at 4.7 pixels of
    // column-to-column edge jump. Ceiling guarantees at most one envelope
    // value per physical pixel (ratio 0.5..1.0), which is the only density a
    // pixel can hold still. Measured aliasing across all thirteen zooms:
    // floor 0.029 mean / 0.066 worst, round 0.021 / 0.066, ceil 0.012 / 0.032.
    return uint(clamp(
        ceil(log2(max(1.0, lodFootprint)) - kLodBias),
        0.0, float(mipCount - 1)));
}

inline float profile_coverage(
        thread const float *heights, uint count,
        float distance, float heightScale, float antialias) {
    // Exact area coverage of the piecewise-linear silhouette across the
    // pixel, rather than the mean of N independent per-tap tests.
    //
    // Averaging is what made the contour wiggle. One tap's analytic band is
    // only about 1% of full height, so every tap is effectively a binary
    // inside/outside test, and the mean of eight of those can only take nine
    // values. As playback slides the taps, they cross the threshold one at a
    // time and the edge snaps 2/8 -> 3/8 -> 2/8 at every zoom. Integrating
    // the linear segment between adjacent taps instead makes coverage a
    // continuous function of the tap heights, so the edge glides.
    if (count < 2) {
        return 0.0;
    }
    const float scale = max(heightScale, 1e-5);
    const float threshold = distance / scale;
    const float band = max(antialias / scale, 1e-6);
    float total = 0.0;
    for (uint i = 0; i + 1 < count; ++i) {
        const float lo = min(heights[i], heights[i + 1]);
        const float hi = max(heights[i], heights[i + 1]);
        // A flat segment falls back to a one-pixel vertical antialias band;
        // a sloped one uses its exact linear crossing point.
        total += saturate(
            (hi + band - threshold) / max(hi - lo, 2.0 * band));
    }
    return total / float(count - 1);
}

inline float positioned_profile_coverage(
        thread const float *heights,
        thread const float *positions,
        uint count,
        float distance, float heightScale, float antialias) {
    if (count < 2 || count > kAttributeProfileCapacity) {
        return 0.0;
    }
    const float scale = max(heightScale, 1e-5);
    const float threshold = distance / scale;
    const float band = max(antialias / scale, 1e-6);
    float total = 0.0;
    float totalSpan = 0.0;
    for (uint i = 0; i + 1 < count; ++i) {
        const float span = max(0.0, positions[i + 1] - positions[i]);
        const float lo = min(heights[i], heights[i + 1]);
        const float hi = max(heights[i], heights[i + 1]);
        total += span * saturate(
            (hi + band - threshold) / max(hi - lo, 2.0 * band));
        totalSpan += span;
    }
    return total / max(totalSpan, 1e-6);
}

inline CoverageMoments clipped_linear_coverage_moments(
        float valueAtZero, float valueAtOne,
        float begin, float end) {
    // Integrate clamp(valueAtZero + t * slope, 0, 1) and its first
    // moment exactly over [begin, end]. The two clamp crossings partition
    // the interval into at most three constant/linear pieces.
    CoverageMoments result{0.0, 0.0};
    const float slope = valueAtOne - valueAtZero;
    float points[4] = {begin, end, end, end};
    uint pointCount = 2;
    if (abs(slope) > 1e-7) {
        const float zeroCrossing = -valueAtZero / slope;
        const float oneCrossing = (1.0 - valueAtZero) / slope;
        if (zeroCrossing > begin && zeroCrossing < end) {
            points[pointCount++] = zeroCrossing;
        }
        if (oneCrossing > begin && oneCrossing < end) {
            points[pointCount++] = oneCrossing;
        }
    }
    for (uint i = 1; i < pointCount; ++i) {
        const float value = points[i];
        uint insertion = i;
        while (insertion > 0 && points[insertion - 1] > value) {
            points[insertion] = points[insertion - 1];
            --insertion;
        }
        points[insertion] = value;
    }
    for (uint i = 0; i + 1 < pointCount; ++i) {
        const float left = points[i];
        const float right = points[i + 1];
        const float midpoint = (left + right) * 0.5;
        const float midpointValue =
            valueAtZero + slope * midpoint;
        if (midpointValue <= 0.0) {
            continue;
        }
        const float span = right - left;
        if (midpointValue >= 1.0) {
            result.area += span;
            result.firstMoment += span * midpoint;
            continue;
        }
        // Integrate around the local midpoint. Subtracting global squares
        // and cubes loses precision on tiny pieces near t=1, corrupting
        // their color centroid even when the coverage itself looks stable.
        const float area = midpointValue * span;
        result.area += area;
        result.firstMoment += area * midpoint
            + slope * span * span * span / 12.0;
    }
    return result;
}

// Exact area of a linear layer through one finite vertical pixel. Keeping
// this separate protects the established RGB/BLUE interval arithmetic.
inline float mean_clamped_linear(float first, float last) {
    const float lo = min(first,last), hi = max(first,last);
    if (hi <= 0.0) return 0.0;
    if (lo >= 1.0) return 1.0;
    if (hi-lo <= 1e-7) return saturate((first+last)*0.5);
    const float begin = max(lo,0.0), end = min(hi,1.0);
    const float linearArea = max(0.0,end-begin)*(end+begin)*0.5;
    return saturate((linearArea+max(0.0,hi-max(lo,1.0)))/(hi-lo));
}
inline float three_band_layer_area(float first, float last,
        float distance, float heightScale, float antialias) {
    const float scale = max(heightScale,1e-5);
    const float width = max(2.0*antialias/scale,1e-6);
    const float bottom = (distance-antialias)/scale;
    first=max(first,0.0); last=max(last,0.0);
    return max(0.0,
        mean_clamped_linear((first-bottom)/width,(last-bottom)/width)
        - mean_clamped_linear((-first-bottom)/width,(-last-bottom)/width));
}
inline float3 three_band_membership_color(uint membership) {
    switch (membership) {
        case 1u: return float3(0.0,85.0,225.0)/255.0;
        case 2u: return float3(255.0,166.0,0.0)/255.0;
        case 3u: return float3(180.0,105.0,10.0)/255.0;
        case 4u: return float3(1.0);
        case 5u: return float3(210.0,220.0,250.0)/255.0;
        case 6u: return float3(255.0,240.0,215.0)/255.0;
        case 7u: return float3(245.0,235.0,215.0)/255.0;
        default: return float3(0.0);
    }
}
inline IntervalSurface resolve_three_band_surface(
        thread const float *lows, thread const float *mids,
        thread const float *highs, thread const float *positions,
        uint count, float distance, float heightScale, float antialias) {
    IntervalSurface result{0.0,float3(0.0)};
    if (count < 2 || count > kAttributeProfileCapacity) return result;
    float3 smallest=float3(INFINITY), largest=float3(0.0);
    for (uint i=0;i<count;++i) {
        const float3 value=max(float3(lows[i],mids[i],highs[i]),float3(0.0));
        smallest=min(smallest,value); largest=max(largest,value);
    }
    const bool3 full=smallest > 0.0 && smallest*heightScale >= distance+antialias;
    const bool3 empty=largest <= 0.0 || largest*heightScale <= distance-antialias;
    if (all(full || empty)) {
        const uint membership=(full.r?1u:0u)|(full.g?2u:0u)|(full.b?4u:0u);
        result.coverage=membership?1.0:0.0;
        result.premultipliedColor=three_band_membership_color(membership);
        return result;
    }
    float areas[7]={0.0,0.0,0.0,0.0,0.0,0.0,0.0};
    float totalSpan=0.0;
    for (uint i=0;i+1<count;++i) {
        const float span=max(0.0,positions[i+1]-positions[i]);
        if (span<=0.0) continue;
        totalSpan+=span;
        const float3 first=max(float3(lows[i],mids[i],highs[i]),float3(0.0));
        const float3 last=max(float3(lows[i+1],mids[i+1],highs[i+1]),float3(0.0));
        // Every pair crossing partitions the minima into linear pieces.
        // Intersections are areas of min(layer heights), not products of
        // independently averaged coverages, which invent false overlap colors.
        float points[5]={0.0,1.0,1.0,1.0,1.0}; uint pointCount=2;
        for (uint a=0;a<3;++a) for (uint b=a+1;b<3;++b) {
            const float start=first[a]-first[b];
            const float slope=(last[a]-last[b])-start;
            if (abs(slope)>1e-7) {
                const float crossing=-start/slope;
                if (crossing>0.0 && crossing<1.0) points[pointCount++]=crossing;
            }
        }
        for (uint n=1;n<pointCount;++n) {
            const float value=points[n];uint insertion=n;
            while (insertion>0 && points[insertion-1]>value) {
                points[insertion]=points[insertion-1];--insertion;
            }
            points[insertion]=value;
        }
        for (uint n=0;n+1<pointCount;++n) {
            const float pieceSpan=(points[n+1]-points[n])*span;
            if (pieceSpan<=0.0) continue;
            const float3 begin=mix(first,last,points[n]);
            const float3 end=mix(first,last,points[n+1]);
            for (uint membership=1;membership<8;++membership) {
                float h0=INFINITY,h1=INFINITY;
                for (uint channel=0;channel<3;++channel) if (membership&(1u<<channel)) {
                    h0=min(h0,begin[channel]);h1=min(h1,end[channel]);
                }
                areas[membership-1]+=pieceSpan*three_band_layer_area(
                    h0,h1,distance,heightScale,antialias);
            }
        }
    }
    const float inverse=1.0/max(totalSpan,1e-6);
    for (uint i=0;i<7;++i) areas[i]*=inverse;
    const float low=areas[0],mid=areas[1],lowMid=areas[2],high=areas[3];
    const float lowHigh=areas[4],midHigh=areas[5],allBands=areas[6];
    result.coverage=saturate(low+mid+high-lowMid-lowHigh-midHigh+allBands);
    const float3 lowColor=three_band_membership_color(1u);
    const float3 midColor=three_band_membership_color(2u);
    const float3 highColor=three_band_membership_color(4u);
    const float3 lowMidColor=three_band_membership_color(3u);
    const float3 lowHighColor=three_band_membership_color(5u);
    const float3 midHighColor=three_band_membership_color(6u);
    result.premultipliedColor=clamp(
        low*lowColor+mid*midColor+high*highColor
        +lowMid*(lowMidColor-lowColor-midColor)
        +lowHigh*(lowHighColor-lowColor-highColor)
        +midHigh*(midHighColor-midColor-highColor)
        +allBands*(three_band_membership_color(7u)-lowMidColor-lowHighColor-midHighColor
            +lowColor+midColor+highColor),float3(0.0),float3(result.coverage));
    return result;
}

inline float4 linear_blue_inner(const device float4 *values, uint count, float position) {
    const float bounded = clamp(position, 0.0, float(count - 1));
    const uint left = uint(floor(bounded));
    return mix(values[left], values[min(left+1u,count-1u)], bounded-float(left));
}

inline IntervalSurface resolve_interval_surface(
        thread const float *minimums,
        thread const float *maximums,
        thread const float3 *encodedColors,
        thread const float *positions,
        uint count, float signedPosition,
        float heightScale, float antialias,
        bool blueMode,
        thread const float3 *blueInnerColors = nullptr,
        thread const float2 *blueRadii = nullptr) {
    IntervalSurface result{0.0, float3(0.0)};
    if (count < 2 || count > kAttributeProfileCapacity
            || (blueMode && (blueInnerColors == nullptr || blueRadii == nullptr))) {
        return result;
    }
    // Full minimum stroke is one physical pixel (two AA half-widths),
    // independent of Retina scale. A fixed point width bloats thin carriers.
    const float minimumHalfWidth =
        antialias / max(heightScale, 1e-5);
    const float band =
        max(antialias / max(heightScale, 1e-5), 1e-6);

    float totalSpan = 0.0;
    for (uint segment = 0; segment + 1 < count; ++segment) {
        const float segmentSpan =
            max(0.0, positions[segment + 1] - positions[segment]);
        if (segmentSpan <= 0.0) {
            continue;
        }
        totalSpan += segmentSpan;
        const float low0 = min(
            minimums[segment], maximums[segment]);
        const float high0 = max(
            minimums[segment], maximums[segment]);
        const float low1 = min(
            minimums[segment + 1], maximums[segment + 1]);
        const float high1 = max(
            minimums[segment + 1], maximums[segment + 1]);
        const float center0 = (low0 + high0) * 0.5;
        const float center1 = (low1 + high1) * 0.5;
        const float halfWidth0 = max(
            (high0 - low0) * 0.5, minimumHalfWidth);
        const float halfWidth1 = max(
            (high1 - low1) * 0.5, minimumHalfWidth);
        const float lower0 = center0 - halfWidth0;
        const float lower1 = center1 - halfWidth1;
        const float upper0 = center0 + halfWidth0;
        const float upper1 = center1 + halfWidth1;
        // RGB and BLUE integrate display channels before the final decode.
        // Independent 3BAND layers use their own fragment path below.
        const float3 color0 = saturate(encodedColors[segment]);
        const float3 color1 = saturate(encodedColors[segment + 1]);

        // Split at every change in coverage or BLUE's radial/color branch.
        // The color integral must follow the visible part of the pixel, not
        // evaluate a nonlinear field only at its coverage centroid.
        float points[16] = {0.0, 1.0};
        uint pointCount = 2;
        const float centerSlope = center1 - center0;
        if (abs(centerSlope) > 1e-7) {
            const float crossing = (signedPosition - center0) / centerSlope;
            if (crossing > 0.0 && crossing < 1.0) points[pointCount++] = crossing;
        }
        if (blueMode) {
            const float2 bands0 = blueMode ? blueRadii[segment] : float2(0.0);
            const float2 bands1 = blueMode ? blueRadii[segment+1] : float2(0.0);
            const float starts[10] = {
                lower0-band, lower0, lower0+band,
                upper0-band, upper0, upper0+band,
                center0-halfWidth0*bands0.x, center0+halfWidth0*bands0.x,
                center0-halfWidth0*bands0.y, center0+halfWidth0*bands0.y};
            const float ends[10] = {
                lower1-band, lower1, lower1+band,
                upper1-band, upper1, upper1+band,
                center1-halfWidth1*bands1.x, center1+halfWidth1*bands1.x,
                center1-halfWidth1*bands1.y, center1+halfWidth1*bands1.y};
            for (uint cut = 0; cut < (blueMode ? 10u : 6u); ++cut) {
                const float slope = ends[cut] - starts[cut];
                if (abs(slope) <= 1e-7) continue;
                const float crossing = (signedPosition - starts[cut]) / slope;
                if (crossing > 0.0 && crossing < 1.0) points[pointCount++] = crossing;
            }
        }
        for (uint i = 1; i < pointCount; ++i) {
            const float value = points[i];
            uint insertion = i;
            while (insertion > 0 && points[insertion - 1] > value) {
                points[insertion] = points[insertion - 1];
                --insertion;
            }
            points[insertion] = value;
        }
        for (uint piece = 0; piece + 1 < pointCount; ++piece) {
            const float begin = points[piece];
            const float end = points[piece + 1];
            if (end <= begin) {
                continue;
            }
            const float midpoint = (begin + end) * 0.5;
            const float localCenter =
                mix(center0, center1, midpoint);
            const bool upperBoundary =
                signedPosition >= localCenter;
            const float value0 = upperBoundary
                ? (upper0 + band - signedPosition) / (2.0 * band)
                : (-lower0 + band + signedPosition) / (2.0 * band);
            const float value1 = upperBoundary
                ? (upper1 + band - signedPosition) / (2.0 * band)
                : (-lower1 + band + signedPosition) / (2.0 * band);
            const CoverageMoments moments =
                clipped_linear_coverage_moments(
                    value0, value1, begin, end);
            if (moments.area <= 0.0) {
                continue;
            }
            result.coverage += moments.area * segmentSpan;
            if (!blueMode) {
                // PWV5 color and signed coverage are both piecewise linear
                // over this song-space segment. Integrate display channels
                // jointly so a hidden tap cannot tint a visible one.
                result.premultipliedColor +=
                    (color0 * moments.area
                        + (color1 - color0) * moments.firstMoment)
                    * segmentSpan;
                continue;
            }
            // Gauss-Legendre integrates the smooth color field on each
            // branch. Coverage remains the exact clipped linear integral.
            const float nodes[4] = {
                -0.8611363116, -0.3399810436, 0.3399810436, 0.8611363116};
            const float weights[4] = {
                0.3478548451, 0.6521451549, 0.6521451549, 0.3478548451};
            const float halfSpan = (end - begin) * 0.5;
            for (uint tap = 0; tap < 4; ++tap) {
                const float position = midpoint + halfSpan * nodes[tap];
                const float center = mix(center0, center1, position);
                const float halfWidth = mix(halfWidth0, halfWidth1, position);
                const float radial = saturate(
                    abs(signedPosition - center) / max(halfWidth, 1e-5));
                const float coverage = saturate(mix(value0, value1, position));
                const float3 encoded = blue_interval_color(
                    mix(color0, color1, position),
                    mix(blueInnerColors[segment], blueInnerColors[segment+1], position),
                    mix(blueRadii[segment], blueRadii[segment+1], position),
                    radial, band/max(halfWidth,1e-5));
                result.premultipliedColor += encoded
                    * (coverage * weights[tap] * halfSpan * segmentSpan);
            }
        }
    }
    const float normalization = 1.0 / max(totalSpan, 1e-6);
    result.coverage = saturate(result.coverage * normalization);
    result.premultipliedColor *= normalization;
    return result;
}

inline WaveSurface integrated_wave_level(
        const device WaveSample *samples,
        uint levelOffset, uint levelCount, uint level,
        uint baseAnchor, float baseLocal, float sampleFootprint,
        float distance, float heightScale, float antialias) {
    WaveSurface result{0.0, float3(0.0), 0.0, 0.0};
    // Integrate the song surface over each physical output pixel. Sampling
    // only its center aliases dense contours and adjacent RGB rows as the
    // fractional playback phase advances. These song-anchored midpoint taps
    // are shared by every zoom and by the selected song-anchored mip level.
    // Weights stay flat: a box across the pixel is exact area coverage, and
    // is what keeps a moving contour crisp rather than smeared.
    const uint tapCount = kIntegrationTaps;
    float heights[kIntegrationTaps];
    uint gathered = 0;
    float totalWeight = 0.0;
    for (uint tap = 0; tap < tapCount; ++tap) {
        const float offset = integration_offset(tap, tapCount);
        const float weight = 1.0;
        const WaveTap sample = wave_tap(
            samples, levelOffset, levelCount,
            baseAnchor,
            baseLocal + offset * sampleFootprint,
            level);
        if (sample.valid == 0.0) {
            continue;
        }
        heights[gathered++] = sample.height;
        result.weightedColor += sample.weightedColor * weight;
        result.colorWeight += sample.colorWeight * weight;
        totalWeight += weight;
        result.valid = 1.0;
    }
    if (totalWeight > 0.0) {
        result.weightedColor /= totalWeight;
        result.colorWeight /= totalWeight;
    }
    result.coverage = profile_coverage(
        heights, gathered, distance, heightScale, antialias);
    return result;
}

inline float integrated_envelope_level(
        const device AudioEnvelopeSample *samples,
        uint levelOffset, uint levelCount, uint divisor,
        uint baseAnchor, float baseLocal, float sampleFootprint,
        bool upperSide,
        float distance, float heightScale, float antialias) {
    const uint tapCount = kIntegrationTaps;
    float heights[kIntegrationTaps];
    uint gathered = 0;
    for (uint tap = 0; tap < tapCount; ++tap) {
        const float offset = integration_offset(tap, tapCount);
        const EnvelopeTap sample = envelope_tap(
            samples, levelOffset, levelCount,
            baseAnchor,
            baseLocal + offset * sampleFootprint,
            divisor);
        if (sample.valid > 0.0) {
            heights[gathered++] =
                upperSide ? sample.upper : sample.lower;
        }
    }
    return profile_coverage(
        heights, gathered, distance, heightScale, antialias);
}

inline float envelope_span_bound(
        const device AudioEnvelopeSample *samples,
        constant uint *offsets, constant uint *counts,
        constant uint *divisors, uint mipCount,
        uint baseAnchor, float baseLocal, float span, bool upperSide) {
    // Every pyramid level is a song-anchored maximum, so one coarse level
    // whose bins are at least as wide as the integration span bounds every
    // tap taken inside it. Probing both span endpoints covers the whole
    // window wherever the query lands inside a bin. This is exact, never
    // clips a real contour, and lets the wide close-zoom tap budget stay
    // affordable: fragments above the envelope cost two reads, not ninety.
    if (mipCount == 0) {
        return 0.0;
    }
    const uint coarse = audio_detail_bound_lod(
        span, divisors, mipCount);
    const float halfSpan = span * 0.5;
    float bound = 0.0;
    for (uint side = 0; side < 2; ++side) {
        const float2 supportMax = envelope_support_max(
            samples, offsets[coarse], counts[coarse],
            baseAnchor,
            baseLocal + (side == 0 ? -halfSpan : halfSpan),
            divisors[coarse]);
        bound = max(bound, upperSide ? supportMax.x : supportMax.y);
    }
    return bound;
}

inline WaveSurface filtered_wave_surface(
        const device WaveSample *samples,
        constant uint *offsets, constant uint *counts, uint mipCount,
        uint baseAnchor, float baseLocal,
        float lodFootprint, float integrationFootprint,
        float distance, float heightScale, float antialias) {
    WaveSurface result{0.0, float3(0.0), 0.0, 0.0};
    if (mipCount == 0) {
        return result;
    }
    // Geometry and RGB share one song-anchored level. Peak mips retain
    // transients; energy-integrated RGB mips stop adjacent colors from
    // alternating as a minified physical pixel moves.
    const uint level = biased_lod(lodFootprint, mipCount);
    return integrated_wave_level(
        samples, offsets[level], counts[level], level,
        baseAnchor, baseLocal, integrationFootprint,
        distance, heightScale, antialias);
}

inline float filtered_envelope_coverage(
        const device AudioEnvelopeSample *samples,
        constant uint *offsets, constant uint *counts,
        constant uint *divisors, uint mipCount,
        uint baseAnchor, float baseLocal,
        float lodFootprint, float integrationFootprint,
        bool upperSide,
        float distance, float heightScale, float antialias) {
    if (mipCount == 0) {
        return 0.0;
    }
    const float bound = envelope_span_bound(
        samples, offsets, counts, divisors, mipCount,
        baseAnchor, baseLocal, integrationFootprint, upperSide);
    if (distance > bound * heightScale + antialias) {
        return 0.0;
    }
    const uint level = audio_detail_lod(
        lodFootprint, divisors, mipCount);
    return integrated_envelope_level(
        samples, offsets[level], counts[level], divisors[level],
        baseAnchor, baseLocal, integrationFootprint,
        upperSide,
        distance, heightScale, antialias);
}

inline WaveSurface overview_wave_surface(
        const device WaveSample *samples,
        const device AudioEnvelopeSample *audioDetailSamples,
        constant Uniforms &u, float position, float footprint,
        float distance, float antialias) {
    const uint anchor = min(uint(floor(position)), u.sampleCount - 1);
    const float phase = position - floor(position);
    WaveSurface surface = filtered_wave_surface(
        samples, u.waveMipOffsets, u.waveMipCounts, u.waveMipCount,
        anchor, phase, footprint, footprint, distance, 11.0, antialias);
    if (surface.colorWeight > 0.0 || u.threeBandActive != 0
            || u.audioDetailSampleCount == 0 || u.audioDetailMipCount == 0) {
        return surface;
    }
    // Imported PWV5 height can quantize to zero with valid authored hue and
    // audible signed detail. The main lane already uses that independent
    // geometry; use it here too rather than treating compact zero as silence.
    const float ratio = u.audioDetailSamplesPerSecond / u.samplesPerSecond;
    const float audioPosition = position * ratio;
    const uint audioAnchor = uint(floor(audioPosition));
    const float audioPhase = audioPosition - floor(audioPosition);
    const float audioFootprint = footprint * ratio;
    const uint boundLevel = audio_detail_bound_lod(
        audioFootprint, u.audioDetailMipDivisors, u.audioDetailMipCount);
    const float2 bound = envelope_support_max(
        audioDetailSamples, u.audioDetailMipOffsets[boundLevel],
        u.audioDetailMipCounts[boundLevel], audioAnchor, audioPhase,
        u.audioDetailMipDivisors[boundLevel]);
    if (max(bound.x, bound.y) <= 0.0) {
        surface.coverage = 0.0;
        return surface;
    }
    const float upper = filtered_envelope_coverage(
        audioDetailSamples, u.audioDetailMipOffsets, u.audioDetailMipCounts,
        u.audioDetailMipDivisors, u.audioDetailMipCount, audioAnchor, audioPhase,
        audioFootprint, audioFootprint, true, distance, 11.0, antialias);
    const float lower = filtered_envelope_coverage(
        audioDetailSamples, u.audioDetailMipOffsets, u.audioDetailMipCounts,
        u.audioDetailMipDivisors, u.audioDetailMipCount, audioAnchor, audioPhase,
        audioFootprint, audioFootprint, false, distance, 11.0, antialias);
    surface.coverage = max(upper, lower);
    const uint colorLevel = biased_lod(footprint, u.waveMipCount);
    surface.weightedColor = linear_wave_color(
        samples, u.waveMipOffsets[colorLevel], u.waveMipCounts[colorLevel],
        anchor, phase, colorLevel);
    surface.colorWeight = 1.0;
    return surface;
}

// Native3BAND preview is a static1200x25 encoded, premultiplied image.
// Its source-row23 baseline is intentional; it never affects main silence.
inline float4 three_band_preview_image(const device uchar4 *pixels,
        uint count,float x,float y) {
    if (y<0.0 || y>=25.0) return float4(0.0);
    const float column=clamp(x*float(count)-0.5,0.0,float(count-1));
    const float row=clamp(y-0.5,0.0,24.0);
    const uint x0=uint(floor(column)),x1=min(x0+1u,count-1u);
    const uint y0=uint(floor(row)),y1=min(y0+1u,24u);
    return mix(mix(float4(pixels[y0*count+x0]),float4(pixels[y0*count+x1]),fract(column)),
               mix(float4(pixels[y1*count+x0]),float4(pixels[y1*count+x1]),fract(column)),fract(row))/255.0;
}
inline float4 three_band_overview_fragment(
        const device WaveSample *samples, constant Uniforms &u,
        float position, float footprint, float y, float antialias,
        float3 background) {
    // Missing native PWV6 uses resident detail without late I/O or repaint.
    // This derived fallback keeps the same stacked layout, not false overlaps.
    const uint anchor=min(uint(floor(position)),u.sampleCount-1);
    const uint level=biased_lod(footprint,u.waveMipCount);
    const WaveTap sample=wave_tap(samples,u.waveMipOffsets[level],u.waveMipCounts[level],
        anchor,position-floor(position),level);
    const float3 raw=max(sample.weightedColor,float3(0.0))*float3(160.0,64.0/0.43,160.0);
    const float low=1.2*raw.r;
    const float mid=low+0.6*raw.g;
    const float high=mid+76.8*(1.0-cos(M_PI_F*min(raw.b,127.0)/128.0));
    const float3 tops=clamp(24.0*(1.0-float3(high,mid,low)/128.0),float3(0.0),float3(23.0));
    if (y<0.0 || y>=25.0) return float4(display_srgb_to_linear(background),1.0);
    float3 color=background;
    const float3 coverage=saturate((y-tops+antialias)/max(2.0*antialias,1e-6))
        *saturate((24.0-y+antialias)/max(2.0*antialias,1e-6));
    color=mix(color,float3(1.0),coverage.r);
    color=mix(color,float3(255.0,166.0,0.0)/255.0,coverage.g);
    color=mix(color,float3(0.0,85.0,225.0)/255.0,coverage.b);
    return float4(display_srgb_to_linear(color),1.0);
}

constant float3 kBlueOverviewPalette[8] = {
    float3(16,96,152), float3(16,128,184), float3(8,144,248), float3(16,184,232),
    float3(120,192,224), float3(144,192,248), float3(144,192,248), float3(208,232,248)
};
inline BlueOverviewSample blue_overview_sample(const device BlueOverviewSample *samples,
        uint count, float position) {
    const float point = clamp(position * float(count) - 0.5, 0.0, float(count-1));
    const uint left = uint(floor(point));
    const BlueOverviewSample a = samples[left], b = samples[min(left+1u,count-1u)];
    const float phase = point - float(left);
    return {mix(a.outer,b.outer,phase), mix(a.front,b.front,phase),
        mix(a.r,b.r,phase), mix(a.g,b.g,phase), mix(a.b,b.b,phase)};
}
inline float3 native_blue_overview_color(BlueOverviewSample sample,
        float distance, float antialias, float3 background) {
    // Native preview paints a white underlayer, then its independent blue
    // palette with half-opacity tips and an opaque center. All of this is
    // color: the existing overview surface still owns coverage and height.
    const float radial = distance / 11.0;
    const float band = max(antialias / 11.0, 1e-6);
    const float front = sample.front > 0.0
        ? saturate((sample.front+band-radial)/(2.0*band)) : 0.0;
    const float3 under = mix(background, float3(1.0), front*0.5);
    const float strength = 1.0 - 0.5 * saturate(radial/max(sample.outer,1e-5));
    return mix(under, float3(sample.r,sample.g,sample.b), strength);
}

fragment float4 wave_surface_fragment(
        Out in [[stage_in]],
        const device WaveSample *samples [[buffer(0)]],
        constant Uniforms &u [[buffer(1)]],
        const device AudioEnvelopeSample *audioDetailSamples [[buffer(4)]],
        const device WaveAttribute *attributes [[buffer(5)]],
        const device BlueOverviewSample *blueOverview [[buffer(6)]],
        const device float4 *blueInnerAttributes [[buffer(7)]],
        const device uchar4 *threeBandOverviewImage [[buffer(8)]],
        const device float *rgbRedOverviewGains [[buffer(9)]]) {
    const float scale = max(1.0, u.drawableScale);
    const float xPoints = in.position.x / scale;
    const float yPoints = in.position.y / scale;
    const float3 encodedBackground = float3(
        13.0 / 255.0, 14.0 / 255.0, 18.0 / 255.0);
    const float3 background = display_srgb_to_linear(encodedBackground);
    if (u.frameTraceMarkerActive != 0) {
        // Two tiny repeated Gray-code strips bind a photographed panel frame
        // to this exact submitted drawable. Ten Gray bits cover the bounded
        // 600-frame trace; the alternating parity cell exposes an exposure
        // that blended adjacent 120 Hz refreshes. Repeating the code at both
        // main-lane edges also reveals a rolling-shutter phase change.
        const float markerHeight = max(4.0, round(4.0 * scale));
        const float markerGap = max(2.0, round(2.0 * scale));
        const float mainTop = 49.0 * scale;
        const float mainBottom = u.heightPoints * scale;
        const bool markerRow =
            (in.position.y >= mainTop + markerGap
                && in.position.y < mainTop + markerGap + markerHeight)
            || (in.position.y >= mainBottom - markerGap - markerHeight
                && in.position.y < mainBottom - markerGap);
        if (markerRow) {
            const uint cellWidth = max(8u, uint(round(6.0 * scale)));
            const uint cellCount = 14u;
            const uint codeWidth = cellWidth * cellCount;
            const uint groupSpan = codeWidth + cellWidth * 2u;
            const uint localX = uint(floor(in.position.x)) % groupSpan;
            if (localX >= codeWidth) {
                return float4(background, 1.0);
            }
            const uint cell = localX / cellWidth;
            const uint sequence = u.frameTraceSequence & 1023u;
            const uint gray = sequence ^ (sequence >> 1u);
            bool on = cell == 0u || cell == cellCount - 1u;
            if (cell == 2u) {
                on = (sequence & 1u) != 0u;
            } else if (cell >= 3u && cell < 13u) {
                on = ((gray >> (cell - 3u)) & 1u) != 0u;
            }
            return float4(on ? float3(1.0) : background, 1.0);
        }
    }
    const float antialias = 0.5 / scale;
    if (yPoints < 28.0) {
        if (u.sampleCount == 0 || u.waveMipCount == 0) {
            discard_fragment();
        }
        const float position =
            clamp(
                xPoints / max(1.0, u.widthPoints),
                0.0, 0.999999)
            * float(u.sampleCount);
        const float footprint =
            float(u.sampleCount)
            / max(1.0, float(u.drawableWidthPixels));
        const float distance = abs(yPoints - 14.0);
        if (u.threeBandActive != 0) {
            if (u.threeBandOverviewCount>0) {
                const float4 color=three_band_preview_image(threeBandOverviewImage,
                    u.threeBandOverviewCount,xPoints/max(u.widthPoints,1.0),yPoints-1.0);
                return float4(display_srgb_to_linear(encodedBackground*(1.0-color.a)+color.rgb),1.0);
            }
            return three_band_overview_fragment(samples,u,position,footprint,
                                                yPoints-1.0,antialias,encodedBackground);
        }
        const WaveSurface surface = overview_wave_surface(
            samples, audioDetailSamples, u, position, footprint,
            distance, antialias);
        if (surface.valid == 0.0 || surface.coverage <= 0.0
                || surface.colorWeight <= 0.0) {
            discard_fragment();
        }
        // Positive amplitude weights cancel exactly, including quiet tails.
        // Zero weight is silence: leave the background instead of painting
        // an antialiased black center line where no waveform exists.
        const float3 encodedColor =
            surface.weightedColor
            / surface.colorWeight;
        if (u.waveformMode == 1) {
            BlueOverviewSample palette;
            if (u.blueOverviewCount > 0) {
                palette = blue_overview_sample(blueOverview, u.blueOverviewCount,
                    xPoints / max(u.widthPoints,1.0));
            } else {
                // Non-native/absent previews retain a complete resident palette.
                // They never trigger a late color promotion or another analysis.
                const uint index = min(7u, uint(round(
                    saturate((encodedColor.g-0.07)/0.78)*7.0)));
                const float3 color = kBlueOverviewPalette[index] / 255.0;
                palette = {1.0, 0.0, color.r, color.g, color.b};
            }
            const float3 color = native_blue_overview_color(
                palette, distance, antialias, encodedBackground);
            return float4(display_srgb_to_linear(mix(encodedBackground, color,
                vivid_wave_coverage(surface.coverage))), 1.0);
        }
        if (u.waveformMode == 2) {
            float3 rgbForeground = encodedColor;
            if (u.drawableWidthPixels > 0u) {
                const uint column = min(uint(floor(in.position.x)), u.drawableWidthPixels - 1u);
                rgbForeground = red_reference_scale_linear_foreground(encodedColor,
                    encodedColor, rgbRedOverviewGains[column]);
            }
            // Match the main RGB lane: help only faint coverage and blend in
            // display space. The old full-range cubic + linear-light blend
            // brightened already-visible overview columns as well as tails.
            float coverage = saturate(surface.coverage);
            if (coverage < 0.18) {
                const float fade = 1.0 - coverage / 0.18;
                coverage *= 1.0 + 1.5 * fade * fade;
            }
            return float4(display_srgb_to_linear(
                mix(encodedBackground, rgbForeground, coverage)), 1.0);
        }
        const float3 color = display_srgb_to_linear(encodedColor);
        return float4(mix(
            background, color,
            vivid_wave_coverage(surface.coverage)), 1.0);
    }
    if (yPoints < 49.0) {
        discard_fragment();
    }
    const float waveCenter = 49.0 + (u.heightPoints - 49.0) * 0.5;
    const float distance = abs(yPoints - waveCenter);
    // BLUE/RGB keep one vertical scale while zoom changes only time/detail.
    // Preserve the independent PWV7 and legacy surfaces' existing headroom.
    const float verticalPadding = u.waveformMode == 1 || u.waveformMode == 2
        ? 2.0 : mix(2.0, 4.0, smoothstep(256.0, 384.0, u.pixelsPerSecond));
    const float heightScale =
        max(4.0, (u.heightPoints - 49.0) * 0.5 - verticalPadding);
    if (u.waveAttributeValid != 0 && u.waveAttributeCount >= 2) {
        // Height and hue live on one fixed, oversampled global song
        // lattice. Interpolate those attributes first, then perform vertical
        // antialiasing once at the drawable. Unlike a translated RGBA
        // waveform this never refilters coverage. BLUE follows RGB's accepted
        // display phase; independent 3BAND layers retain continuous motion.
        const float samplesPerPixel =
            max(1.0, u.waveAttributeSamplesPerPixel);
        const float tileX =
            float(u.waveAttributeCount) * 0.5
            + (in.position.x - float(u.drawableWidthPixels) * 0.5)
                * samplesPerPixel
            + u.waveAttributeCurrentOffset;
        const float leftTile = tileX - samplesPerPixel * 0.5;
        const float rightTile = tileX + samplesPerPixel * 0.5;
        if (leftTile < 0.0
                || rightTile + 1.0
                    >= float(u.waveAttributeCount)) {
            discard_fragment();
        }
        // Integrate the fixed song profile over exactly one physical pixel.
        // The pixel endpoints plus every integer
        // attribute-lattice knot inside it are the complete piecewise-linear
        // profile. Fixed quarter-pixel probes miss one moving knot whenever
        // the song phase is fractional, causing colors and tips to pulse.
        // Every mode and zoom uses these complete corners. The former fixed
        // probes at mid/wide stops missed fractional-phase peaks. Source LOD
        // is conservative even at 24..48; the final footprint stays one pixel.
        float tilePositions[kAttributeProfileCapacity];
        float profilePositions[kAttributeProfileCapacity];
        uint profileCount = 0;
        tilePositions[profileCount++] = leftTile;
        const float firstKnot = floor(leftTile) + 1.0;
        for (uint i = 0; i + 2 < kAttributeProfileCapacity; ++i) {
            const float knot = firstKnot + float(i);
            if (knot >= rightTile) {
                break;
            }
            tilePositions[profileCount++] = knot;
        }
        tilePositions[profileCount++] = rightTile;
        float heights[kAttributeProfileCapacity];
        float outerHeights[kAttributeProfileCapacity];
        float midHeights[kAttributeProfileCapacity];
        float highHeights[kAttributeProfileCapacity];
        float lowHeights[kAttributeProfileCapacity];
        float blueMinimums[kAttributeProfileCapacity];
        float blueMaximums[kAttributeProfileCapacity];
        float3 attributeColors[kAttributeProfileCapacity];
        float3 intervalEncodedColors[kAttributeProfileCapacity];
        float3 blueInnerColors[kAttributeProfileCapacity];
        float2 blueRadii[kAttributeProfileCapacity];
        float3 weightedColor = float3(0.0);
        float colorWeight = 0.0;
        const float signedPosition =
            (waveCenter - yPoints) / max(heightScale, 1e-5);
        for (uint i = 0; i < profileCount; ++i) {
            profilePositions[i] =
                (tilePositions[i] - leftTile)
                / max(samplesPerPixel, 1e-5);
            const WaveAttribute attribute = linear_attribute(
                attributes, u.waveAttributeCount, tilePositions[i]);
            const float upperHeight = attribute.colorAndUpper.a;
            const float lowerHeight = attribute.lowerAndColorWeight.x;
            const float outerHeight = max(abs(upperHeight), abs(lowerHeight));
            const float sideHeight =
                yPoints <= waveCenter ? upperHeight : lowerHeight;
            heights[i] = sideHeight;
            outerHeights[i] = outerHeight;
            blueMinimums[i] = lowerHeight;
            blueMaximums[i] = upperHeight;
            // Keep each native PWV7 layer's height for independent coverage.
            lowHeights[i] = attribute.colorAndUpper.r;
            midHeights[i] = attribute.colorAndUpper.g;
            highHeights[i] = attribute.colorAndUpper.b;
            attributeColors[i] = attribute.colorAndUpper.rgb;
            intervalEncodedColors[i] =
                attribute.colorAndUpper.rgb
                    / max(attribute.lowerAndColorWeight.y, 0.0001);
            if (u.waveformMode == 1) {
                blueInnerColors[i] = linear_blue_inner(
                    blueInnerAttributes, u.waveAttributeCount, tilePositions[i]).rgb
                    / max(attribute.lowerAndColorWeight.y, 0.0001);
                blueRadii[i] = attribute.lowerAndColorWeight.zw
                    / max(attribute.lowerAndColorWeight.y, 0.0001);
            }


        }
        for (uint i = 0; i + 1 < profileCount; ++i) {
            const float span =
                profilePositions[i + 1] - profilePositions[i];
            weightedColor +=
                (attributeColors[i] + attributeColors[i + 1])
                * (0.5 * span);
            colorWeight +=
                (outerHeights[i] + outerHeights[i + 1])
                * (0.5 * span);
        }
        if (u.waveformMode == 1 || u.waveformMode == 2) {
            IntervalSurface interval = resolve_interval_surface(
                blueMinimums, blueMaximums, intervalEncodedColors,
                profilePositions, profileCount,
                signedPosition, heightScale, antialias,
                u.waveformMode == 1,
                blueInnerColors, blueRadii);
            if (interval.coverage > 0.0
                    && interval.coverage < 0.18) {
                // Help only genuinely faint subpixel detail, regardless of hue.
                // The smooth, monotonic shoulder joins exact area at 18%:
                // no visibility floor, no broad occupied-column opacity boost.
                const float fade = 1.0 - interval.coverage / 0.18;
                const float faintCoverage = interval.coverage * (1.0 + 1.5 * fade * fade);
                interval.premultipliedColor *= faintCoverage / interval.coverage;
                interval.coverage = faintCoverage;
            }
            if (interval.coverage <= 0.0) {
                discard_fragment();
            }
            // Visible color comes from the pointwise interval intersection.
            // Preserve the joint integral and conditional color, including the
            // shared faint-only visibility shoulder at every zoom.
            // Blend display colors once, then decode for the sRGB attachment.
            return float4(display_srgb_to_linear(
                encodedBackground * (1.0 - interval.coverage)
                    + interval.premultipliedColor), 1.0);
        }
        const float coverage = positioned_profile_coverage(
            heights, profilePositions, profileCount,
            distance, heightScale, antialias);
        if (u.threeBandActive == 0 && coverage <= 0.0) {
            discard_fragment();
        }
        if (u.threeBandActive != 0) {
            const IntervalSurface surface=resolve_three_band_surface(
                lowHeights,midHeights,highHeights,profilePositions,profileCount,
                distance,heightScale,antialias);
            if (surface.coverage<=0.0) discard_fragment();
            return float4(display_srgb_to_linear(encodedBackground*(1.0-surface.coverage)
                +surface.premultipliedColor),1.0);
        }
        const float3 encodedColor =
            weightedColor / max(colorWeight, 0.0001);
        const float3 color = display_srgb_to_linear(encodedColor);
        return float4(mix(
            background, color,
            saturate(coverage)), 1.0);
    }
    const float secondOffset =
        (xPoints - u.widthPoints * 0.5)
        / max(1.0, u.pixelsPerSecond);
    const float waveLocal =
        u.waveCurrentPhase + secondOffset * u.samplesPerSecond;
    const float waveSpatialFootprint =
        u.samplesPerSecond
        / max(1.0, u.pixelsPerSecond * scale);
    // The integration window is the physical pixel and nothing else. A
    // temporal shutter was tried here and removed: the eye tracks a scrolling
    // waveform, so under smooth pursuit the waveform is stationary on the
    // retina and rendered blur simply smears it. The display's own
    // sample-and-hold already supplies the unavoidable persistence blur.
    const float waveIntegrationFootprint = waveSpatialFootprint;
    const WaveSurface colorSurface = filtered_wave_surface(
        samples, u.waveMipOffsets, u.waveMipCounts, u.waveMipCount,
        u.waveCurrentIndex, waveLocal,
        waveSpatialFootprint, waveIntegrationFootprint,
        distance, heightScale, antialias);
    if (colorSurface.valid == 0.0) {
        discard_fragment();
    }
    const float3 encodedColor =
        colorSurface.weightedColor
        / max(colorSurface.colorWeight, 0.0001);
    const float3 color = display_srgb_to_linear(encodedColor);
    float coverage = colorSurface.coverage;
    if (u.audioDetailSampleCount > 0
            && u.audioDetailMipCount > 0) {
        const float audioLocal =
            u.audioDetailCurrentPhase
            + secondOffset * u.audioDetailSamplesPerSecond;
        const float audioSpatialFootprint = u.audioDetailSamplesPerSecond
            / max(1.0, u.pixelsPerSecond * scale);
        const float audioIntegrationFootprint = audioSpatialFootprint;
        coverage = filtered_envelope_coverage(
            audioDetailSamples,
            u.audioDetailMipOffsets, u.audioDetailMipCounts,
            u.audioDetailMipDivisors,
            u.audioDetailMipCount,
            u.audioDetailCurrentIndex, audioLocal,
            audioSpatialFootprint, audioIntegrationFootprint,
            yPoints <= waveCenter,
            distance, heightScale, antialias);
    }
    if (coverage <= 0.0) {
        discard_fragment();
    }
    return float4(mix(
        background, color,
        saturate(coverage)), 1.0);
}
inline float relative_beat_x_points(
        GridVertex beat, GridVertex cue, constant Uniforms &u) {
    const float wholeMillis = beat.songMillis >= cue.songMillis
        ? float(beat.songMillis - cue.songMillis)
        : -float(cue.songMillis - beat.songMillis);
    return (wholeMillis + beat.songMillisPhase - cue.songMillisPhase)
        * (u.pixelsPerSecond / 1000.0);
}

inline float projected_beat_center_x_points(
        GridVertex beat, constant Uniforms &u) {
    const float wholeMillis = beat.songMillis >= u.currentMillis
        ? float(beat.songMillis - u.currentMillis)
        : -float(u.currentMillis - beat.songMillis);
    return u.widthPoints * 0.5
        + (wholeMillis + beat.songMillisPhase - u.currentMillisPhase)
            * (u.pixelsPerSecond / 1000.0);
}

inline float bottom_beat_marker_depth_points(
        uint beatKind, float distancePoints, float cueHalfWidth,
        constant Uniforms &u) {
    const bool downbeat = beatKind == 2u;
    float halfWidth;
    float depth;
    if (u.pixelsPerSecond <= 128.0) {
        const float focus = smoothstep(24.0, 128.0, u.pixelsPerSecond);
        halfWidth = downbeat ? 0.55 + 0.15 * focus : 0.45 + 0.125 * focus;
        depth = (downbeat ? 4.0 : 3.0) + 3.0 * focus;
    } else {
        const float markerScale = downbeat
            ? 0.55 + 0.45 * smoothstep(128.0, 256.0, u.pixelsPerSecond)
            : 0.5 + 0.5 * smoothstep(64.0, 384.0, u.pixelsPerSecond);
        halfWidth = 4.0 * markerScale;
        depth = 5.0 * markerScale;
    }
    // Bound the bottom fragment strip, covering both horizontal AA fringes.
    const float safety = 1.0 / max(1.0, u.drawableScale);
    return distancePoints <= halfWidth + cueHalfWidth + safety
        ? depth : 0.0;
}

inline uint first_beat_at_or_after(
        uint cueMillis, const device GridVertex *beatGrid, uint count) {
    uint first = 0u;
    uint last = count;
    while (first < last) {
        const uint middle = first + (last - first) / 2u;
        if (beatGrid[middle * kBeatGridVerticesPerBeat].songMillis < cueMillis) {
            first = middle + 1u;
        } else {
            last = middle;
        }
    }
    return first;
}

inline float cue_bottom_marker_depth_points(
        GridVertex cue, float cueHalfWidth,
        const device GridVertex *beatGrid, constant Uniforms &u) {
    const uint first = first_beat_at_or_after(cue.songMillis, beatGrid, u.beatGridCount);
    // Beat packets are sorted by rounded song time. Search only the small
    // screen-space overlap window; no full-grid traversal or copied grid is needed.
    const float radius = 4.0 + cueHalfWidth + 1.0 / max(1.0, u.drawableScale);
    float maximumDepth = 0.0;
    for (uint index = first; index < u.beatGridCount; ++index) {
        const GridVertex beat = beatGrid[index * kBeatGridVerticesPerBeat];
        const float distance = relative_beat_x_points(beat, cue, u);
        if (distance > radius) break;
        maximumDepth = max(maximumDepth, bottom_beat_marker_depth_points(
            beat.beatKind, abs(distance), cueHalfWidth, u));
    }
    uint index = first;
    while (index > 0u) {
        --index;
        const GridVertex beat = beatGrid[index * kBeatGridVerticesPerBeat];
        const float distance = relative_beat_x_points(beat, cue, u);
        if (distance < -radius) break;
        maximumDepth = max(maximumDepth, bottom_beat_marker_depth_points(
            beat.beatKind, abs(distance), cueHalfWidth, u));
    }
    return maximumDepth;
}

inline bool bottom_beat_marker_covers_point(
        uint beatKind, float relativeX, float depthFromBottom,
        constant Uniforms &u) {
    const bool downbeat = beatKind == 2u;
    const float scale = max(1.0, u.drawableScale);
    if (u.pixelsPerSecond <= 128.0) {
        const float focus = smoothstep(24.0, 128.0, u.pixelsPerSecond);
        const float halfWidth = downbeat
            ? 0.55 + 0.15 * focus : 0.45 + 0.125 * focus;
        const float growth = 3.0 * focus;
        const float tick = 1.0 - smoothstep(
            downbeat ? 3.5 : 2.5, downbeat ? 4.0 : 3.0,
            depthFromBottom - growth);
        const float horizontal = saturate(
            halfWidth * scale + 0.5 - abs(relativeX * scale));
        return tick > 0.0 && horizontal > 0.0;
    }
    const float markerScale = downbeat
        ? 0.55 + 0.45 * smoothstep(128.0, 256.0, u.pixelsPerSecond)
        : 0.5 + 0.5 * smoothstep(64.0, 384.0, u.pixelsPerSecond);
    const float depth = 5.0 * markerScale;
    const float halfWidth = 4.0 * markerScale;
    // Match the existing bottom triangle's -.01 base and inward apex.
    return depthFromBottom >= 0.01 && depthFromBottom <= depth
        && abs(relativeX) <= halfWidth * (depth - depthFromBottom) / (depth - 0.01);
}

inline bool cue_bottom_marker_covers_fragment(
        uint cueMillis, float cueHalfWidth, float2 pixelPosition,
        const device GridVertex *beatGrid, constant Uniforms &u) {
    GridVertex cue{};
    cue.songMillis = cueMillis;
    const uint first = first_beat_at_or_after(cueMillis, beatGrid, u.beatGridCount);
    const float scale = max(1.0, u.drawableScale);
    const float fragmentX = pixelPosition.x / scale;
    const float depthFromBottom = u.heightPoints - pixelPosition.y / scale;
    const float radius = 4.0 + cueHalfWidth + 1.0 / scale;
    for (uint index = first; index < u.beatGridCount; ++index) {
        const GridVertex beat = beatGrid[index * kBeatGridVerticesPerBeat];
        const float distance = relative_beat_x_points(beat, cue, u);
        if (distance > radius) break;
        if (bottom_beat_marker_covers_point(
                beat.beatKind, fragmentX - projected_beat_center_x_points(beat, u),
                depthFromBottom, u)) return true;
    }
    uint index = first;
    while (index > 0u) {
        --index;
        const GridVertex beat = beatGrid[index * kBeatGridVerticesPerBeat];
        const float distance = relative_beat_x_points(beat, cue, u);
        if (distance < -radius) break;
        if (bottom_beat_marker_covers_point(
                beat.beatKind, fragmentX - projected_beat_center_x_points(beat, u),
                depthFromBottom, u)) return true;
    }
    return false;
}

vertex Out grid_vertex(const device GridVertex *v [[buffer(0)]],
                       constant Uniforms &u [[buffer(1)]],
                       const device uint *hotCueMillis [[buffer(2)]],
                       const device GridVertex *beatGrid [[buffer(3)]],
                       uint id [[vertex_id]]) {
    GridVertex p = v[id];
    float gridInterior = 0.0;
    float outlinePoints = 0.0;
    float tickGrowthPoints = 0.0;
    float cueBottomDepth = 0.0;
    uint bottomMarkerKind = 0u;
    const bool gridLine = p.beatKind == 1u || p.beatKind == 2u;
    if (gridLine) {
        uint firstCue = 0u;
        uint lastCue = u.hotCueCount;
        while (firstCue < lastCue) {
            const uint middle = firstCue + (lastCue - firstCue) / 2u;
            if (hotCueMillis[middle] < p.songMillis) firstCue = middle + 1u;
            else lastCue = middle;
        }
        if (firstCue < u.hotCueCount && hotCueMillis[firstCue] == p.songMillis
                && u.pixelsPerSecond > 128.0) {
            p.a = 0.0;
        }
        const bool downbeat = p.beatKind == 2u;
        const float zoomFocus = smoothstep(64.0, 384.0, u.pixelsPerSecond);
        const float contrastFocus = smoothstep(128.0, 256.0, u.pixelsPerSecond);
        float extraHalfWidth = downbeat
            ? 0.45 * contrastFocus : p.lineHalfWidthPoints * zoomFocus;
        if (u.pixelsPerSecond <= 128.0) {
            const float tickFocus = smoothstep(24.0, 128.0, u.pixelsPerSecond);
            extraHalfWidth = (downbeat ? 0.15 : 0.125) * tickFocus;
            tickGrowthPoints = 3.0 * tickFocus;
        }
        outlinePoints = 0.5 * contrastFocus;
        const float expansion = extraHalfWidth + outlinePoints;
        const float edgeShift = p.lineDistancePoints < 0.0 ? -expansion : expansion;
        // Expand geometry and its analytic coordinate together, preserving
        // the core's phase and the fixed antialiasing fringe outside its rim.
        p.xOffsetPixels += edgeShift;
        p.lineDistancePoints += edgeShift;
        p.lineHalfWidthPoints += extraHalfWidth;
        gridInterior = u.pixelsPerSecond <= 128.0
            ? 0.0 : mix(downbeat ? 0.92 : 0.88, 1.0, contrastFocus);
        // Colored triangles retain beat identity; the stem stays readable
        // over every waveform palette with a white core and thin dark rim.
        if (u.pixelsPerSecond <= 128.0) {
            p.r = 1.0;
            p.g = downbeat ? 55.0 / 255.0 : 1.0;
            p.b = downbeat ? 88.0 / 255.0 : 1.0;
        } else {
            p.r = 1.0; p.g = 1.0; p.b = 1.0;
        }
    } else if (p.beatKind == 4u || p.beatKind == 5u) {
        // Wide views retain only colored stem ticks. Inward views grow
        // triangles with their guide cores, without moving either outer base.
        if (u.pixelsPerSecond <= 128.0) {
            p.a = 0.0;
        } else {
            if (p.yPixels < 0.0) bottomMarkerKind = p.beatKind == 5u ? 2u : 1u;
            const float markerScale = p.beatKind == 5u
                ? 0.55 + 0.45 * smoothstep(128.0, 256.0, u.pixelsPerSecond)
                : 0.5 + 0.5 * smoothstep(64.0, 384.0, u.pixelsPerSecond);
            p.xOffsetPixels *= markerScale;
            if (p.yPixels > 49.0) p.yPixels = 49.0 + (p.yPixels - 49.0) * markerScale;
            else if (p.yPixels < -0.01) p.yPixels *= markerScale;
        }
    } else if (p.beatKind == 3u) {
        // Match the widest white guide core at every zoom, retaining the
        // same analytic fringe and exact fractional timing center.
        const float cueHalfWidth = 0.55 + 0.45
            * smoothstep(128.0, 256.0, u.pixelsPerSecond);
        const float expansion = cueHalfWidth - p.lineHalfWidthPoints;
        const float edgeShift = p.lineDistancePoints < 0.0 ? -expansion : expansion;
        p.xOffsetPixels += edgeShift;
        p.lineDistancePoints += edgeShift;
        p.lineHalfWidthPoints = cueHalfWidth;
        cueBottomDepth = cue_bottom_marker_depth_points(
            p, cueHalfWidth, beatGrid, u);
    }
    const float deltaMillis =
        float(int(p.songMillis) - int(u.currentMillis))
        + p.songMillisPhase - u.currentMillisPhase;
    float x = p.overview != 0
        ? (float(p.songMillis) / max(1.0, u.durationSeconds * 1000.0)
           * u.widthPoints + p.xOffsetPixels)
        : (u.widthPoints * 0.5
           + deltaMillis * (u.pixelsPerSecond / 1000.0)
           + p.xOffsetPixels);
    float y = p.yPixels < 0.0
        ? u.heightPoints + p.yPixels
        : min(p.yPixels, u.heightPoints);
    if (bottomMarkerKind > 0u) {
        // A conservative carrier contains the complete logical triangle.
        // Shared fragment coverage, not GPU edge quantization, owns its pixels.
        const float fringe = 1.0 / max(1.0, u.drawableScale);
        if (p.xOffsetPixels < 0.0) x -= fringe;
        else if (p.xOffsetPixels > 0.0) x += fringe;
        y += p.xOffsetPixels == 0.0 ? -fringe : fringe;
    }
    Out o;
    o.position = float4(x / u.widthPoints * 2.0 - 1.0,
                        1.0 - y / u.heightPoints * 2.0, 0, 1);
    o.color = float4(p.r, p.g, p.b, p.a);
    o.lineDistancePixels =
        p.lineDistancePoints * max(1.0, u.drawableScale);
    o.lineHalfWidthPixels =
        p.lineHalfWidthPoints * max(1.0, u.drawableScale);
    o.lineOutlinePixels = outlinePoints * max(1.0, u.drawableScale);
    o.tickGrowthPoints = tickGrowthPoints;
    o.laneY = y - 49.0;
    o.laneHeight = max(0.0, u.heightPoints - 49.0);
    // Cue stems and marker shapes never inherit the beat-grid tick mask.
    o.beatStyle = float2(gridInterior, gridLine ? float(p.beatKind) : 0.0);
    o.markerMillis = p.beatKind == 3u || bottomMarkerKind > 0u ? p.songMillis : 0u;
    o.cueBottomDepth = cueBottomDepth;
    o.bottomMarkerKind = bottomMarkerKind;
    return o;
}
fragment float4 deck_fragment(Out in [[stage_in]],
                              constant Uniforms &u [[buffer(1)]],
                              const device GridVertex *beatGrid [[buffer(9)]]) {
    if (in.bottomMarkerKind > 0u) {
        GridVertex marker{};
        marker.songMillis = in.markerMillis;
        const float scale = max(1.0, u.drawableScale);
        if (!bottom_beat_marker_covers_point(in.bottomMarkerKind,
                in.position.x / scale - projected_beat_center_x_points(marker, u),
                u.heightPoints - in.position.y / scale, u)) {
            discard_fragment();
        }
    }
    if (in.cueBottomDepth > 0.0
            && in.laneY >= in.laneHeight - in.cueBottomDepth
            && cue_bottom_marker_covers_fragment(in.markerMillis,
                in.lineHalfWidthPixels / max(1.0, u.drawableScale),
                in.position.xy, beatGrid, u)) {
        discard_fragment();
    }
    float alpha = in.color.a;
    float3 color = display_srgb_to_linear(in.color.rgb);
    if (in.beatStyle.y > 0.0) {
        // Both guide kinds use edge ticks in the six widest views. Close
        // views retain their existing independent contrast and tick profiles.
        const bool downbeat = in.beatStyle.y > 1.5;
        const float edgeDistance = min(in.laneY, in.laneHeight - in.laneY)
            - in.tickGrowthPoints;
        const float tick = 1.0 - smoothstep(
            downbeat ? 3.5 : 2.5, downbeat ? 4.0 : 3.0, edgeDistance);
        const float interior = in.beatStyle.x;
        alpha *= max(tick, interior);
        if (alpha <= 0.0) discard_fragment();
    }
    if (in.lineHalfWidthPixels > 0.0) {
        const float coreCoverage = saturate(
            in.lineHalfWidthPixels + 0.5 - abs(in.lineDistancePixels));
        const float coverage = saturate(
            in.lineHalfWidthPixels + in.lineOutlinePixels + 0.5
            - abs(in.lineDistancePixels));
        if (in.lineOutlinePixels > 0.0) {
            const float3 rim = display_srgb_to_linear(float3(5.0, 6.0, 8.0) / 255.0);
            color = (color * coreCoverage + rim * (coverage - coreCoverage))
                / max(coverage, 1e-6);
        }
        alpha *= coverage;
    }
    return float4(color, alpha);
}
)METAL";
}
