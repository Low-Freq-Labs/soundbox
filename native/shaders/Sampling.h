R"METAL(inline uint mip_divisor(uint level) {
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
)METAL"
