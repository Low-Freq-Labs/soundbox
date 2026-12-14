R"METAL(struct BluePalette { float3 outer; float3 inner; float2 radii; };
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

)METAL"
