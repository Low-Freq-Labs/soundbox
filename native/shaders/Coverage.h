R"METAL(constant uint kIntegrationTaps = 8u;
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
            // Between crossings the three centered layers are nested.
            // Every intersection is the smaller layer throughout this piece.
            // Take minima here, before combining pieces with different orders.
            const float lowArea=pieceSpan*three_band_layer_area(
                begin.r,end.r,distance,heightScale,antialias);
            const float midArea=pieceSpan*three_band_layer_area(
                begin.g,end.g,distance,heightScale,antialias);
            const float highArea=pieceSpan*three_band_layer_area(
                begin.b,end.b,distance,heightScale,antialias);
            areas[0]+=lowArea;
            areas[1]+=midArea;
            areas[2]+=min(lowArea,midArea);
            areas[3]+=highArea;
            areas[4]+=min(lowArea,highArea);
            areas[5]+=min(midArea,highArea);
            areas[6]+=min(lowArea,min(midArea,highArea));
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

        // Linear edges cannot re-enter the pixel between two endpoints
        // on the same side. A fully covered RGB segment has a linear
        // palette, so its exact integral is the endpoint mean. BLUE still
        // needs its radial palette integration even at full coverage.
        if (signedPosition > max(upper0, upper1) + band
                || signedPosition < min(lower0, lower1) - band) {
            continue;
        }
        if (!blueMode && signedPosition < min(upper0, upper1) - band
                && signedPosition > max(lower0, lower1) + band) {
            result.coverage += segmentSpan;
            result.premultipliedColor += (color0 + (color1 - color0) * 0.5) * segmentSpan;
            continue;
        }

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

)METAL"
