R"METAL(inline WaveSurface overview_wave_surface(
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

constant uint kSurfaceWaveformMode [[function_constant(0)]];
constant uint kSurfaceThreeBandActive [[function_constant(1)]];

// Unspecified selectors stay uniform-driven. RGB specializes only the
// inactive 3BAND flag. Palette, footprint and coverage math stays shared.
inline uint surface_waveform_mode(constant Uniforms &u) {
    return is_function_constant_defined(kSurfaceWaveformMode)
        ? kSurfaceWaveformMode : u.waveformMode;
}
inline uint surface_three_band_active(constant Uniforms &u) {
    return is_function_constant_defined(kSurfaceThreeBandActive)
        ? kSurfaceThreeBandActive : u.threeBandActive;
}

inline bool wave_trace_row(float y, float scale, float heightPoints) {
    const float markerHeight = max(4.0, round(4.0 * scale));
    const float markerGap = max(2.0, round(2.0 * scale));
    const float mainTop = 49.0 * scale;
    const float mainBottom = heightPoints * scale;
    return
        (y >= mainTop + markerGap
            && y < mainTop + markerGap + markerHeight)
        || (y >= mainBottom - markerGap - markerHeight
            && y < mainBottom - markerGap);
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
        if (wave_trace_row(in.position.y, scale, u.heightPoints)) {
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
        if (surface_three_band_active(u) != 0) {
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
        if (surface_waveform_mode(u) == 1) {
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
        if (surface_waveform_mode(u) == 2) {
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
    const float verticalPadding = surface_waveform_mode(u) == 1 || surface_waveform_mode(u) == 2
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
            if (surface_waveform_mode(u) == 1) {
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
        if (surface_waveform_mode(u) == 1 || surface_waveform_mode(u) == 2) {
            IntervalSurface interval = resolve_interval_surface(
                blueMinimums, blueMaximums, intervalEncodedColors,
                profilePositions, profileCount,
                signedPosition, heightScale, antialias,
                surface_waveform_mode(u) == 1,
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
            // Private RGB alpha marks fully covered pixels for the colour filter.
            // BLUE writes directly to the opaque drawable.
            const float alpha = surface_waveform_mode(u) == 2 && interval.coverage < 1.0
                ? 0.0 : 1.0;
            return float4(display_srgb_to_linear(
                encodedBackground * (1.0 - interval.coverage)
                    + interval.premultipliedColor), alpha);
        }
        const float coverage = positioned_profile_coverage(
            heights, profilePositions, profileCount,
            distance, heightScale, antialias);
        if (surface_three_band_active(u) == 0 && coverage <= 0.0) {
            discard_fragment();
        }
        if (surface_three_band_active(u) != 0) {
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

// Smooth colour only where the whole kernel fits inside the waveform.
// Preserve the shared BLUE/RGB pixel integral at peaks and across gaps.
fragment float4 rgb_resolve_fragment(
        Out in [[stage_in]], texture2d<float, access::read> surface [[texture(0)]],
        constant Uniforms &u [[buffer(1)]]) {
    const uint2 p = uint2(in.position.xy);
    const float4 pixel = surface.read(p);
    const float4 center = float4(pixel.rgb, 1.0);
    if (pixel.a == 0.0) return center;
    const float scale = max(1.0, u.drawableScale);
    if (in.position.y < 49.0 * scale) return center;
    if (u.frameTraceMarkerActive != 0u
        && wave_trace_row(in.position.y, scale, u.heightPoints)) return center;
    const uint left = max(1u, p.x) - 1u;
    const uint right = min(p.x + 1u, surface.get_width() - 1u);
    const float4 a = surface.read(uint2(left, p.y));
    const float4 b = surface.read(uint2(right, p.y));
    if (a.a == 0.0 || b.a == 0.0) return center;
    // Wider horizontal filters reduce shimmer in alternating lines.
    // At 92 the binomial result also supplies the red protection below.
    const bool wide = u.pixelsPerSecond == 92.0 || u.pixelsPerSecond >= 864.0;
    if (wide || u.pixelsPerSecond == 128.0 || u.pixelsPerSecond == 576.0) {
        const uint last = surface.get_width() - 1u;
        const float3 middle = linear_to_display_srgb(center.rgb);
        const float3 nearPair = linear_to_display_srgb(a.rgb) + linear_to_display_srgb(b.rgb);
        const float4 nextLeft = surface.read(uint2(max(2u, p.x) - 2u, p.y));
        const float4 nextRight = surface.read(uint2(min(p.x + 2u, last), p.y));
        if (nextLeft.a == 0.0 || nextRight.a == 0.0) return center;
        const float3 nextPair = linear_to_display_srgb(nextLeft.rgb)
            + linear_to_display_srgb(nextRight.rgb);
        if (u.pixelsPerSecond == 576.0) {
            // Five taps keep the fine peaks sharper than the wider 128 filter.
            const float3 filtered = (nextPair + 4.0 * nearPair + 6.0 * middle) / 16.0;
            return float4(display_srgb_to_linear(filtered), 1.0);
        }
        const float4 farLeft = surface.read(uint2(max(3u, p.x) - 3u, p.y));
        const float4 farRight = surface.read(uint2(min(p.x + 3u, last), p.y));
        if (farLeft.a == 0.0 || farRight.a == 0.0) return center;
        const float3 endpoints = linear_to_display_srgb(farLeft.rgb)
            + linear_to_display_srgb(farRight.rgb);
        // At 128 average six pixels with half weight at the two endpoints.
        const float3 filtered = wide
            ? (endpoints + 6.0 * nextPair + 15.0 * nearPair + 20.0 * middle) / 64.0
            : (endpoints + 2.0 * (nextPair + nearPair + middle)) / 12.0;
        if (u.pixelsPerSecond == 92.0 || u.pixelsPerSecond == 128.0) {
            // Measure red across the neighborhood so dark gaps within a
            // red stripe pattern receive the same protection as its peaks.
            const float3 precise = (nearPair + 2.0 * middle) * 0.25;
            const float protect = smoothstep(0.025, 0.19, filtered.r - max(filtered.g, filtered.b));
            return float4(display_srgb_to_linear(mix(precise, filtered, protect)), 1.0);
        }
        return float4(display_srgb_to_linear(filtered), 1.0);
    }
    if (all(a.rgb == center.rgb) && all(b.rgb == center.rgb)) return center;
    const float3 encoded = (linear_to_display_srgb(a.rgb)
        + 2.0 * linear_to_display_srgb(center.rgb)
        + linear_to_display_srgb(b.rgb)) * 0.25;
    return float4(display_srgb_to_linear(encoded), 1.0);
}
)METAL"
