#include "Deck.h"
#include <algorithm>
#include <cmath>

bool SBDeck::buildBeatGeometry(
    const double *beatSeconds, const uint8_t *beatInBar, size_t beatCount,
    std::vector<GridVertex> &grid, std::vector<BeatPosition> &positions) {
    if (beatCount && !beatSeconds) return false;
    if (beatCount > std::numeric_limits<uint32_t>::max()
            / kBeatGridVerticesPerBeat) {
        return false;
    }
    const size_t firstVertex = grid.size();
    grid.reserve(beatCount * kBeatGridVerticesPerBeat);
    positions.reserve(beatCount);
    uint32_t bar = 0;
    double previous = -1.0;
    for (size_t i = 0; i < beatCount; ++i) {
        const double t = beatSeconds[i];
        if (!std::isfinite(t) || t < 0.0 || t <= previous) return false;
        previous = t;
        uint8_t beat = beatInBar ? beatInBar[i]
                                 : static_cast<uint8_t>(i % 4 + 1);
        if (beat < 1 || beat > 4) beat = static_cast<uint8_t>(i % 4 + 1);
        const bool downbeat = beat == 1;
        // Native rekordbox numbering: opening partial bar 0; first full
        // downbeat starts bar 1. Preserve all preceding source beats.
        if (downbeat) ++bar;
        const uint32_t millis = static_cast<uint32_t>(std::clamp(
            std::llround(t * 1000.0), 0LL,
            static_cast<long long>(std::numeric_limits<uint32_t>::max())));
        positions.push_back({t, bar, beat});
        addBeatGrid(grid, millis, downbeat, beatSeconds, beatCount, i);
    }
    return grid.size() - firstVertex == beatCount * kBeatGridVerticesPerBeat;
}

bool SBDeck::rulerPosition(double seconds, BeatPosition &result) const {
    if (!std::isfinite(seconds)) return false;
    auto found = std::upper_bound(beatPositions_.begin(), beatPositions_.end(), seconds,
        [](double t, const BeatPosition &p) { return t < p.seconds; });
    if (found == beatPositions_.begin()) return false;
    result = *std::prev(found);
    if (!beatCountMode_) return true;
    if (beatPositions_.size() < 2 || seconds > beatPositions_.back().seconds) return false;
    const auto cue = std::upper_bound(memoryCueSeconds_.begin(), memoryCueSeconds_.end(), seconds);
    if (cue == memoryCueSeconds_.end() || *cue > beatPositions_.back().seconds) return false;
    const auto phase = [this](double t) {
        auto next = std::upper_bound(beatPositions_.begin(), beatPositions_.end(), t,
            [](double value, const BeatPosition &p) { return value < p.seconds; });
        auto current = std::prev(next);
        const double index = std::distance(beatPositions_.begin(), current);
        return next == beatPositions_.end() ? index
            : index + (t-current->seconds)/(next->seconds-current->seconds);
    };
    const uint32_t remaining = static_cast<uint32_t>(std::max(0.0, std::ceil(phase(*cue)-phase(seconds)-1e-9)));
    result.bar = beatCountMode_ == 2 ? remaining : remaining / 4;
    result.beat = beatCountMode_ == 2 ? 255 : remaining % 4;
    return true;
}

bool SBDeck::gridPosition(double seconds, uint32_t *bar, uint8_t *beat) {
    if (!bar || !beat) return false;
    std::lock_guard<std::mutex> lock(renderMutex_);
    BeatPosition result{};
    if (!rulerPosition(seconds, result)) return false;
    *bar = result.bar;
    *beat = result.beat;
    return true;
}

void SBDeck::setBeatCountMode(uint32_t mode) {
    std::lock_guard<std::mutex> lock(renderMutex_);
    beatCountMode_ = std::min(mode, 2u);
}

bool SBDeck::setGrid(
    uint64_t expectedGeneration, const double *beatSeconds,
    const uint8_t *beatInBar, size_t beatCount, bool pinned) {
    std::vector<GridVertex> grid;
    std::vector<BeatPosition> positions;
    if (!buildBeatGeometry(beatSeconds, beatInBar, beatCount, grid, positions)) {
        return false;
    }
    id<MTLBuffer> buffer = grid.empty() ? nil
        : [device_ newBufferWithBytes:grid.data()
            length:grid.size() * sizeof(GridVertex)
            options:MTLResourceStorageModeShared];
    if (!grid.empty() && !buffer) return false;
    std::lock_guard<std::mutex> lock(renderMutex_);
    if (expectedGeneration && renderGeneration_.load(std::memory_order_acquire)
            != expectedGeneration) return false;
    gridBuffer_ = buffer;
    gridVertexCount_ = grid.size();
    beatPositions_ = std::move(positions);
    gridOverrideActive_ = pinned;
    // Wave buffers, cached attributes, cues and the audio clock are intact.
    return true;
}

bool SBDeck::setSessionCue(uint32_t positionMillis, bool active) {
    std::vector<GridVertex> marker;
    if (active) {
        constexpr float r = 0.941f;
        constexpr float g = 0.541f;
        constexpr float b = 0.098f;
        // One transient upward orange arrow in both scales. It remains
        // separate from imported hot/memory cue storage and deliberately
        // has no vertical stem through either waveform.
        addGridTriangle(
            marker, positionMillis, 0.0f,
            0.0f, kOverviewHeight - 10.0f,
            -5.5f, kOverviewHeight,
            5.5f, kOverviewHeight,
            r, g, b, 1.0f, true);
        addGridTriangle(
            marker, positionMillis, 0.0f,
            0.0f, -10.0f,
            -5.5f, -0.01f,
            5.5f, -0.01f,
            r, g, b, 1.0f);
    }
    id<MTLBuffer> buffer = marker.empty() ? nil
        : [device_ newBufferWithBytes:marker.data()
            length:marker.size() * sizeof(GridVertex)
            options:MTLResourceStorageModeShared];
    if (!marker.empty() && !buffer) {
        setError(-45, "Metal session-cue buffer allocation failed");
        return false;
    }
    std::lock_guard<std::mutex> lock(renderMutex_);
    sessionCueBuffer_ = buffer;
    sessionCueVertexCount_ = marker.size();
    return true;
}

bool SBDeck::setCues(
    const uint32_t *positions,
    const uint8_t *kinds,
    const uint8_t *slots,
    const uint8_t *rgb,
    size_t count) {
    if (!positions || !kinds || !slots || !rgb || !count) {
        std::lock_guard<std::mutex> lock(renderMutex_);
        cueBuffer_ = nil;
        hotCueBuffer_ = nil;
        hotCueCount_ = 0;
        cueVertexCount_ = 0;
        cueMarkerCount_ = 0;
        memoryCueSeconds_.clear();
        return true;
    }
    std::vector<GridVertex> markers;
    markers.reserve(count * 420);
    size_t markerCount = 0;
    std::vector<double> memoryCues;
    std::vector<uint32_t> hotCueMillis;
    for (size_t i = 0; i < count; ++i) {
        const uint32_t t = positions[i];
        const bool hot = kinds[i] == 1;
        if (!hot) memoryCues.push_back(t / 1000.0);
        const uint8_t slot = slots[i];
        if (hot && slot > 7) {
            continue;
        }
        const float r = hot ? rgb[i * 3] / 255.0f : 1.0f;
        const float g = hot ? rgb[i * 3 + 1] / 255.0f : 0.204f;
        const float b = hot ? rgb[i * 3 + 2] / 255.0f : 0.204f;
        if (hot) {
            hotCueMillis.push_back(t);
            // Whole-track marker: cue-colored identity, black one-point
            // box, and a song-absolute stem into the mini waveform.
            addGridRect(markers, t, 0.0f, -0.5f, 15.0f,
                        0.5f, kOverviewHeight - 1.0f,
                        r, g, b, 1.0f, true);
            addGridRect(markers, t, 0.0f, -9.0f, 0.0f,
                        9.0f, 15.0f, 0.02f, 0.024f, 0.031f, 1.0f, true);
            addGridRect(markers, t, 0.0f, -8.0f, 1.0f,
                        8.0f, 14.0f, r, g, b, 1.0f, true);
            addCueLetter(
                markers, t, slot, -2.5f, 3.5f,
                0.02f, 0.024f, 0.031f, 1.0f, true);

            // Scrolling marker: the same identity box plus an exact cue
            // line through the main waveform and beat grid.
            const size_t stemStart = markers.size();
            addGridRect(markers, t, 0.0f, -0.5f, kZoomTop + 17.0f,
                        0.5f, 4096.0f, r, g, b, 1.0f, false, true);
            // Kind 3 widens only the main cue stem; grid opacity/ticks
            // never apply to it, or to the unchanged cue flag/overview.
            for (size_t vertex = stemStart; vertex < markers.size(); ++vertex) {
                markers[vertex].beatKind = 3u;
            }
            addGridRect(markers, t, 0.0f, -11.0f, kZoomTop,
                        11.0f, kZoomTop + 17.0f,
                        0.02f, 0.024f, 0.031f, 1.0f);
            addGridRect(markers, t, 0.0f, -10.0f, kZoomTop + 1.0f,
                        10.0f, kZoomTop + 16.0f, r, g, b, 1.0f);
            addCueLetter(
                markers, t, slot, -2.5f, kZoomTop + 5.0f,
                0.02f, 0.024f, 0.031f, 1.0f, false);
        } else {
            // Memory cues intentionally share one red visual identity.
            addGridTriangle(
                markers, t, 0.0f,
                0.0f, kOverviewHeight - 11.0f,
                -6.0f, kOverviewHeight,
                6.0f, kOverviewHeight,
                r, g, b, 1.0f, true);
            // Negative y coordinates are resolved from the bottom by the
            // shader. Keep the base effectively on the final pixel edge
            // so a coincident red downbeat cannot peek out underneath.
            addGridTriangle(
                markers, t, 0.0f,
                0.0f, -11.0f, -6.0f, -0.01f, 6.0f, -0.01f,
                r, g, b, 1.0f, false);
        }
        ++markerCount;
    }
    std::sort(hotCueMillis.begin(), hotCueMillis.end());
    hotCueMillis.erase(std::unique(hotCueMillis.begin(), hotCueMillis.end()),
                       hotCueMillis.end());
    id<MTLBuffer> hotCueBuffer = hotCueMillis.empty() ? nil
        : [device_ newBufferWithBytes:hotCueMillis.data()
            length:hotCueMillis.size() * sizeof(uint32_t)
            options:MTLResourceStorageModeShared];
    if (!hotCueMillis.empty() && !hotCueBuffer) {
        setError(-44, "Metal hot-cue position buffer allocation failed");
        return false;
    }
    id<MTLBuffer> buffer = markers.empty() ? nil
        : [device_ newBufferWithBytes:markers.data()
            length:markers.size() * sizeof(GridVertex)
            options:MTLResourceStorageModeShared];
    if (!markers.empty() && !buffer) {
        setError(-44, "Metal cue-marker buffer allocation failed");
        return false;
    }
    std::lock_guard<std::mutex> lock(renderMutex_);
    cueBuffer_ = buffer;
    hotCueBuffer_ = hotCueBuffer;
    hotCueCount_ = static_cast<uint32_t>(hotCueMillis.size());
    cueVertexCount_ = markers.size();
    cueMarkerCount_ = markerCount;
    std::sort(memoryCues.begin(), memoryCues.end());
    memoryCueSeconds_ = std::move(memoryCues);
    return true;
}

void SBDeck::addBeatGrid(
    std::vector<GridVertex> &v, uint32_t millis, bool downbeat,
    const double *beats, size_t count, size_t index) {
    // Use local spacing, not a guessed constant BPM: variable-tempo grids
    // get the same visual density policy without changing any timestamp.
    double spacing = count > 1
        ? (index + 1 < count ? beats[index + 1] - beats[index]
                            : beats[index] - beats[index - 1])
        : 0.0;
    if (!std::isfinite(spacing) || spacing < 0.0) spacing = 0.0;
    const size_t first = v.size();
    const float halfWidth = downbeat ? 0.55f : 0.45f;
    addGridRect(v, millis, 0.0f, -halfWidth, kZoomTop,
                halfWidth, 4096.0f,
                downbeat ? 1.0f : 82.0f / 255.0f,
                downbeat ? 0.22f : 88.0f / 255.0f,
                downbeat ? 0.34f : 103.0f / 255.0f,
                1.0f, false, true);
    for (size_t i = first; i < v.size(); ++i) {
        v[i].beatSpacingSeconds = static_cast<float>(spacing);
        v[i].beatKind = downbeat ? 2u : 1u;
    }
    const size_t markerStart = v.size();
    if (downbeat) {
        addGridTriangle(v, millis, 0.0f,
                        -4.0f, kZoomTop, 4.0f, kZoomTop,
                        0.0f, kZoomTop + 5.0f,
                        1.0f, 0.22f, 0.34f, 1.0f);
        addGridTriangle(v, millis, 0.0f,
                        -4.0f, -0.01f, 4.0f, -0.01f,
                        0.0f, -5.0f,
                        1.0f, 0.22f, 0.34f, 1.0f);
    } else {
        addGridTriangle(v, millis, 0.0f,
                        -4.0f, kZoomTop, 4.0f, kZoomTop,
                        0.0f, kZoomTop + 5.0f,
                        125.0f / 255.0f, 132.0f / 255.0f,
                        148.0f / 255.0f, 1.0f);
        addGridTriangle(v, millis, 0.0f,
                        -4.0f, -0.01f, 4.0f, -0.01f,
                        0.0f, -5.0f,
                        125.0f / 255.0f, 132.0f / 255.0f,
                        148.0f / 255.0f, 1.0f);
    }
    for (size_t i = markerStart; i < v.size(); ++i) {
        v[i].beatKind = downbeat ? 5u : 4u;
    }
}

void SBDeck::addGridRect(
    std::vector<GridVertex> &v, uint32_t tMillis, float tPhase,
    float x0, float y0, float x1, float y1,
    float r, float g, float b, float a, bool overview,
    bool analyticVertical) {
    const uint32_t absolute = overview ? 1u : 0u;
    const float center = (x0 + x1) * 0.5f;
    const float halfWidth = (x1 - x0) * 0.5f;
    // The ordinary triangle rasterizer tests only pixel centers, so a
    // one-point timing line otherwise snaps between whole Retina pixels
    // while the waveform underneath moves fractionally. Expand the
    // geometry by one physical-pixel-safe half point and carry its signed
    // local coordinate to the fragment shader for exact box coverage.
    const float fringe = analyticVertical ? 0.5f : 0.0f;
    const float drawX0 = x0 - fringe;
    const float drawX1 = x1 + fringe;
    const float lineHalf = analyticVertical ? halfWidth : 0.0f;
    const float lineX0 = analyticVertical ? drawX0 - center : 0.0f;
    const float lineX1 = analyticVertical ? drawX1 - center : 0.0f;
    GridVertex p0{
        tMillis, tPhase, drawX0, y0, r, g, b, a, absolute,
        lineX0, lineHalf};
    GridVertex p1{
        tMillis, tPhase, drawX1, y0, r, g, b, a, absolute,
        lineX1, lineHalf};
    GridVertex p2{
        tMillis, tPhase, drawX1, y1, r, g, b, a, absolute,
        lineX1, lineHalf};
    GridVertex p3{
        tMillis, tPhase, drawX0, y1, r, g, b, a, absolute,
        lineX0, lineHalf};
    v.insert(v.end(), {p0, p1, p2, p0, p2, p3});
}

void SBDeck::addGridTriangle(
    std::vector<GridVertex> &v, uint32_t tMillis, float tPhase,
    float x0, float y0, float x1, float y1, float x2, float y2,
    float r, float g, float b, float a, bool overview) {
    const uint32_t absolute = overview ? 1u : 0u;
    v.insert(v.end(), {
        {tMillis, tPhase, x0, y0, r, g, b, a, absolute, 0.0f, 0.0f},
        {tMillis, tPhase, x1, y1, r, g, b, a, absolute, 0.0f, 0.0f},
        {tMillis, tPhase, x2, y2, r, g, b, a, absolute, 0.0f, 0.0f},
    });
}

void SBDeck::addCueLetter(
    std::vector<GridVertex> &v, uint32_t tMillis, uint8_t slot,
    float baseX, float baseY,
    float r, float g, float b, float a, bool overview) {
    static constexpr uint8_t glyphs[8][7] = {
        {0x0e,0x11,0x11,0x1f,0x11,0x11,0x11}, // A
        {0x1e,0x11,0x11,0x1e,0x11,0x11,0x1e}, // B
        {0x0f,0x10,0x10,0x10,0x10,0x10,0x0f}, // C
        {0x1e,0x11,0x11,0x11,0x11,0x11,0x1e}, // D
        {0x1f,0x10,0x10,0x1e,0x10,0x10,0x1f}, // E
        {0x1f,0x10,0x10,0x1e,0x10,0x10,0x10}, // F
        {0x0f,0x10,0x10,0x17,0x11,0x11,0x0f}, // G
        {0x11,0x11,0x11,0x1f,0x11,0x11,0x11}, // H
    };
    const uint8_t glyph = std::min<uint8_t>(slot, 7);
    for (uint8_t row = 0; row < 7; ++row) {
        for (uint8_t column = 0; column < 5; ++column) {
            if (!(glyphs[glyph][row] & (1u << (4 - column)))) {
                continue;
            }
            addGridRect(
                v, tMillis, 0.0f,
                baseX + column, baseY + row,
                baseX + column + 1.0f, baseY + row + 1.0f,
                r, g, b, a, overview);
        }
    }
}

void SBDeck::addGridText(
    std::vector<GridVertex> &v,
    uint32_t tMillis, float tPhase, const std::string &text,
    float baseX, float baseY,
    float r, float g, float b, float a) {
    static constexpr uint8_t masks[10] = {
        0x3f, 0x06, 0x5b, 0x4f, 0x66,
        0x6d, 0x7d, 0x07, 0x7f, 0x6f
    };
    for (char ch : text) {
        if (ch == '.') {
            addGridRect(
                v, tMillis, tPhase,
                baseX, baseY + 9, baseX + 2, baseY + 11,
                r, g, b, a);
            baseX += 3.0f;
            continue;
        }
        if (ch < '0' || ch > '9') {
            continue;
        }
        const uint8_t mask = masks[ch - '0'];
        if (mask & 0x01) addGridRect(v, tMillis, tPhase, baseX + 1, baseY,
            baseX + 5, baseY + 1, r,g,b,a);
        if (mask & 0x02) addGridRect(v, tMillis, tPhase, baseX + 5, baseY + 1,
            baseX + 6, baseY + 5, r,g,b,a);
        if (mask & 0x04) addGridRect(v, tMillis, tPhase, baseX + 5, baseY + 6,
            baseX + 6, baseY + 10, r,g,b,a);
        if (mask & 0x08) addGridRect(v, tMillis, tPhase, baseX + 1, baseY + 10,
            baseX + 5, baseY + 11, r,g,b,a);
        if (mask & 0x10) addGridRect(v, tMillis, tPhase, baseX, baseY + 6,
            baseX + 1, baseY + 10, r,g,b,a);
        if (mask & 0x20) addGridRect(v, tMillis, tPhase, baseX, baseY + 1,
            baseX + 1, baseY + 5, r,g,b,a);
        if (mask & 0x40) addGridRect(v, tMillis, tPhase, baseX + 1, baseY + 5,
            baseX + 5, baseY + 6, r,g,b,a);
        baseX += 8.0f;
    }
}

id<MTLBuffer> SBDeck::prepareOverlayBuffer(
    const Uniforms &uniforms, const BeatPosition *beat,
    NSUInteger &vertexCount) {
    const uint32_t tMillis = uniforms.currentMillis;
    const float tPhase = uniforms.currentMillisPhase;
    std::vector<GridVertex> &v = overlayScratch_;
    v.clear();
    if (v.capacity() < 512) {
        v.reserve(512);
    }
    // Quiet dividers keep overview, ruler, and detail visually separate.
    addGridRect(
        v, tMillis, tPhase,
        -uniforms.widthPoints * 0.5f, kOverviewHeight,
        uniforms.widthPoints * 0.5f, kOverviewHeight + 1.0f,
        0.18f, 0.20f, 0.24f, 0.72f);
    addGridRect(
        v, tMillis, tPhase,
        -uniforms.widthPoints * 0.5f, kZoomTop - 1.0f,
        uniforms.widthPoints * 0.5f, kZoomTop,
        0.18f, 0.20f, 0.24f, 0.72f);
    if (uniforms.durationSeconds > 0.0f) {
        const float overviewX = std::clamp(
            uniforms.currentSeconds / uniforms.durationSeconds,
            0.0f, 1.0f) * uniforms.widthPoints;
        const float offset = overviewX - uniforms.widthPoints * 0.5f;
        addGridRect(
            v, tMillis, tPhase, offset - 0.6f, 1.0f,
            offset + 0.6f, kOverviewHeight - 1.0f,
            0.09f, 0.78f, 1.0f, 1.0f);
    }
    addGridRect(v, tMillis, tPhase, -0.6f, kZoomTop, 0.6f,
                uniforms.heightPoints,
                0.09f, 0.78f, 1.0f, 1.0f);
    GridVertex a{
        tMillis, tPhase, -5, kZoomTop, .09f,.78f,1,1,0,0,0};
    GridVertex b{
        tMillis, tPhase, 5, kZoomTop, .09f,.78f,1,1,0,0,0};
    GridVertex c{
        tMillis, tPhase, 0, kZoomTop + 7, .09f,.78f,1,1,0,0,0};
    v.insert(v.end(), {a,b,c});
    if (beat) {
        const std::string barText = std::to_string(beat->bar);
        const std::string label =
            beat->beat == 255 ? barText : barText + "." + std::to_string(beat->beat);
        const float labelX =
            -(static_cast<float>(barText.size()) * 8.0f + 1.0f);
        addGridText(
            v, tMillis, tPhase, label, labelX, kRulerTop + 3.0f,
            0.09f, 0.78f, 1.0f, 1.0f);
    }
    const auto addButton = [&](float x0, bool plus, bool enabled) {
        const float left = x0 - uniforms.widthPoints * 0.5f;
        const float top = kRulerTop + 1.0f;
        const float bottom = kZoomTop - 1.0f;
        const float dim = enabled ? 1.0f : 0.38f;
        addGridRect(v, tMillis, tPhase, left, top, left + 26, bottom,
                    .067f, .075f, .098f, .94f);
        addGridRect(v, tMillis, tPhase, left, top, left + 26, top + 1,
                    .32f, .35f, .40f, dim);
        addGridRect(v, tMillis, tPhase, left, bottom - 1, left + 26, bottom,
                    .32f, .35f, .40f, dim);
        addGridRect(v, tMillis, tPhase, left, top, left + 1, bottom,
                    .32f, .35f, .40f, dim);
        addGridRect(v, tMillis, tPhase, left + 25, top, left + 26, bottom,
                    .32f, .35f, .40f, dim);
        addGridRect(v, tMillis, tPhase,
                    left + 9, top + 7, left + 17, top + 8,
                    .82f, .84f, .88f, dim);
        if (plus) {
            addGridRect(v, tMillis, tPhase,
                        left + 12.5f, top + 3.5f,
                        left + 13.5f, top + 11.5f,
                        .82f, .84f, .88f, dim);
        }
    };
    addButton(0.0f, false, uniforms.pixelsPerSecond > 24.1f);
    addButton(30.0f, true, uniforms.pixelsPerSecond < 1535.9f);
    // Inline setVertexBytes is limited to 4 KB. Copy this complete packet
    // into its own buffer; the command buffer retains it while in flight.
    id<MTLBuffer> buffer = [device_ newBufferWithBytes:v.data()
        length:v.size() * sizeof(GridVertex)
        options:MTLResourceStorageModeShared];
    vertexCount = buffer ? v.size() : 0;
    return buffer;
}

void SBDeck::drawPlayhead(
    id<MTLRenderCommandEncoder> encoder, id<MTLBuffer> buffer,
    NSUInteger vertexCount) {
    [encoder setRenderPipelineState:gridPipeline_];
    [encoder setVertexBuffer:buffer offset:0 atIndex:0];
    [encoder drawPrimitives:MTLPrimitiveTypeTriangle
                vertexStart:0 vertexCount:vertexCount];
}
