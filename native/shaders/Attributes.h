R"METAL(inline WaveAttribute evaluate_wave_attribute(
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
        // Share RGB attack timing before applying the independent BLUE palette.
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
)METAL"
