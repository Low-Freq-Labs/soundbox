R"METAL(inline float relative_beat_x_points(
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
)METAL"
