#include "Deck.h"
#include "WaveformPreparation.h"

bool SBDeck::beginTrack(uint64_t generation) {
    renderGeneration_.store(generation, std::memory_order_release);
    pausedPresentation_->beginGeneration(generation);
    previewActive_.store(false, std::memory_order_release);
    {
        std::lock_guard<std::mutex> lock(presentedFrames_->mutex);
        presentedFrames_->generation = generation;
        presentedFrames_->latestTime = 0.0;
        presentedFrames_->latestFrame = 0;
        presentedFrames_->scheduledTarget = 0.0;
        presentedFrames_->scheduledFrame = 0;
        scheduledPose_ = {};
        heldPose_ = {};
    }
    std::lock_guard<std::mutex> lock(renderMutex_);
    waveBuffer_ = nil;
    detailBuffer_ = nil;
    audioDetailBuffer_ = nil;
    blueOverviewBuffer_ = nil;
    threeBandOverviewBuffer_ = nil;
    blueOverviewCount_ = 0;
    threeBandOverviewCount_ = 0;
    gridBuffer_ = nil;
    gridOverrideActive_ = false;
    cueBuffer_ = nil;
    hotCueBuffer_ = nil;
    hotCueCount_ = 0;
    sessionCueBuffer_ = nil;
    waveSampleCount_ = 0;
    detailSampleCount_ = 0;
    audioDetailSampleCount_ = 0;
    gridVertexCount_ = 0;
    cueVertexCount_ = 0;
    sessionCueVertexCount_ = 0;
    cueMarkerCount_ = 0;
    memoryCueSeconds_.clear();
    waveSamplesPerSecond_ = 0;
    waveMipCount_ = 0;
    waveMipOffsets_.fill(0);
    waveMipCounts_.fill(0);
    detailSamplesPerSecond_ = 0;
    audioDetailSamplesPerSecond_ = 0;
    audioDetailMipCount_ = 0;
    audioDetailMipOffsets_.fill(0);
    audioDetailMipCounts_.fill(0);
    audioDetailMipDivisors_.fill(0);
    audioDetailRangeOffset_ = 0;
    audioDetailRangeLeafCount_ = 0;
    threeBandActive_ = false;
    displayWaveformActive_ = false;
    for (DisplayWaveform &waveform : displayWaveforms_) {
        waveform = DisplayWaveform{};
    }
    beatPositions_.clear();
    waveformRevision_.fetch_add(1, std::memory_order_acq_rel);
    return true;
}

void SBDeck::beginWaveformUpdate() {
    waveformUpdateDepth_.fetch_add(1, std::memory_order_acq_rel);
}

void SBDeck::endWaveformUpdate() {
    uint32_t depth =
        waveformUpdateDepth_.load(std::memory_order_acquire);
    while (depth > 0
            && !waveformUpdateDepth_.compare_exchange_weak(
                depth, depth - 1, std::memory_order_acq_rel)) {
    }
    requestDisplay();
}

float SBDeck::setZoom(float pixelsPerSecond) {
    const auto nearest = std::min_element(
        kZoomLevels.begin(),
        kZoomLevels.end(),
        [pixelsPerSecond](float left, float right) {
            return std::abs(left - pixelsPerSecond)
                < std::abs(right - pixelsPerSecond);
        });
    const float applied = *nearest;
    zoomPixelsPerSecond_.store(
        applied, std::memory_order_release);
    requestDisplay();
    return applied;
}

bool SBDeck::setAnalysis(
    const float *heights,
    const uint8_t *rgb,
    size_t count,
    double columnsPerSecond,
    const double *beatSeconds,
    const uint8_t *beatInBar,
    size_t beatCount,
    uint64_t expectedGeneration) {
    if (expectedGeneration
            && renderGeneration_.load(std::memory_order_acquire)
                != expectedGeneration) {
        return false;
    }
    if (!heights || !rgb || !count || columnsPerSecond <= 0) {
        std::lock_guard<std::mutex> lock(renderMutex_);
        waveBuffer_ = nil;
        detailBuffer_ = nil;
        audioDetailBuffer_ = nil;
        blueOverviewBuffer_ = nil;
        threeBandOverviewBuffer_ = nil;
        blueOverviewCount_ = 0;
        threeBandOverviewCount_ = 0;
        waveSampleCount_ = 0;
        detailSampleCount_ = 0;
        audioDetailSampleCount_ = 0;
        waveSamplesPerSecond_ = 0;
        waveMipCount_ = 0;
        waveMipOffsets_.fill(0);
        waveMipCounts_.fill(0);
        detailSamplesPerSecond_ = 0;
        audioDetailSamplesPerSecond_ = 0;
        audioDetailMipCount_ = 0;
        audioDetailMipOffsets_.fill(0);
        audioDetailMipDivisors_.fill(0);
        audioDetailRangeOffset_ = 0;
        audioDetailRangeLeafCount_ = 0;
        waveformRevision_.fetch_add(1, std::memory_order_acq_rel);
        audioDetailMipCounts_.fill(0);
        gridBuffer_ = nil;
        gridVertexCount_ = 0;
        cueBuffer_ = nil;
        hotCueBuffer_ = nil;
        hotCueCount_ = 0;
        cueVertexCount_ = 0;
        cueMarkerCount_ = 0;
        memoryCueSeconds_.clear();
        beatPositions_.clear();
        return false;
    }
    std::vector<WaveSample> wave;
    wave.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        const float h = std::clamp(heights[i], 0.0f, 1.0f);
        const float r = rgb[i * 3] / 255.0f;
        const float g = rgb[i * 3 + 1] / 255.0f;
        const float b = rgb[i * 3 + 2] / 255.0f;
        wave.push_back({h, r, g, b});
    }
    return installAnalysis(
        std::move(wave), columnsPerSecond, beatSeconds, beatInBar,
        beatCount, expectedGeneration);
}

std::vector<WaveSample> SBDeck::buildWavePyramid(
        const std::vector<WaveSample> &base,
        std::array<uint32_t, kWaveMipLevels> &offsets,
        std::array<uint32_t, kWaveMipLevels> &counts,
        size_t &mipCount) {
    offsets.fill(0);
    counts.fill(0);
    mipCount = 0;
    if (base.empty()) {
        return {};
    }
    std::vector<WaveSample> pyramid = base;
    std::vector<WaveSample> level = base;
    std::vector<float> levelEnergy;
    levelEnergy.reserve(base.size());
    for (const WaveSample &sample : base) {
        levelEnergy.push_back(sample.height);
    }
    counts[0] = static_cast<uint32_t>(level.size());
    mipCount = 1;
    while (mipCount < kWaveMipLevels && level.size() > 1) {
        std::vector<WaveSample> next;
        std::vector<float> nextEnergy;
        next.reserve((level.size() + 1) / 2);
        nextEnergy.reserve((level.size() + 1) / 2);
        for (size_t i = 0; i < level.size(); i += 2) {
            const WaveSample &a = level[i];
            const WaveSample &b =
                i + 1 < level.size() ? level[i + 1] : a;
            const float aEnergy = levelEnergy[i];
            const float bEnergy = i + 1 < levelEnergy.size()
                ? levelEnergy[i + 1] : 0.0f;
            const float energy = aEnergy + bEnergy;
            const float r = energy > 0.0001f
                ? (a.r * aEnergy + b.r * bEnergy) / energy
                : (a.r + b.r) * 0.5f;
            const float g = energy > 0.0001f
                ? (a.g * aEnergy + b.g * bEnergy) / energy
                : (a.g + b.g) * 0.5f;
            const float blue = energy > 0.0001f
                ? (a.b * aEnergy + b.b * bEnergy) / energy
                : (a.b + b.b) * 0.5f;
            // Peak geometry and integrated color are deliberately
            // different reductions of the same time bin. Peaks retain
            // transients; amplitude-weighted RGB energy prevents adjacent
            // bands from fighting as a minified pixel moves.
            next.push_back({
                std::max(a.height, b.height),
                r, g, blue,
            });
            nextEnergy.push_back(energy);
        }
        offsets[mipCount] =
            static_cast<uint32_t>(pyramid.size());
        counts[mipCount] = static_cast<uint32_t>(next.size());
        pyramid.insert(pyramid.end(), next.begin(), next.end());
        level = std::move(next);
        levelEnergy = std::move(nextEnergy);
        ++mipCount;
    }
    return pyramid;
}

std::vector<WaveSample> SBDeck::buildThreeBandPyramid(
        const std::vector<WaveSample> &base,
        std::array<uint32_t, kWaveMipLevels> &offsets,
        std::array<uint32_t, kWaveMipLevels> &counts,
        size_t &mipCount) {
    offsets.fill(0);
    counts.fill(0);
    mipCount = 0;
    if (base.empty()) {
        return {};
    }
    std::vector<WaveSample> pyramid = base;
    std::vector<WaveSample> level = base;
    counts[0] = static_cast<uint32_t>(level.size());
    mipCount = 1;
    while (mipCount < kWaveMipLevels && level.size() > 1) {
        std::vector<WaveSample> next;
        next.reserve((level.size() + 1) / 2);
        for (size_t i = 0; i < level.size(); i += 2) {
            const WaveSample &a = level[i];
            const WaveSample &b =
                i + 1 < level.size() ? level[i + 1] : a;
            const float low = std::max(
                a.r * a.height, b.r * b.height);
            const float mid = std::max(
                a.g * a.height, b.g * b.height);
            const float high = std::max(
                a.b * a.height, b.b * b.height);
            const float height = std::max({low, mid, high});
            next.push_back({
                height,
                height > 0.0f ? low / height : 0.0f,
                height > 0.0f ? mid / height : 0.0f,
                height > 0.0f ? high / height : 0.0f,
            });
        }
        offsets[mipCount] =
            static_cast<uint32_t>(pyramid.size());
        counts[mipCount] = static_cast<uint32_t>(next.size());
        pyramid.insert(pyramid.end(), next.begin(), next.end());
        level = std::move(next);
        ++mipCount;
    }
    return pyramid;
}

WaveSample SBDeck::packedWaveSample(
        uint8_t height, const uint8_t *rgb) {
    int values[3] = {
        std::min(255, static_cast<int>(rgb[0]) * 18),
        std::min(255, static_cast<int>(rgb[1]) * 36),
        std::min(255, static_cast<int>(rgb[2]) * 36),
    };
    const int brightest = std::max({values[0], values[1], values[2]});
    if (brightest > 0 && brightest < 155) {
        const double boost = 155.0 / brightest;
        for (int channel = 0; channel < 3; ++channel) {
            values[channel] = std::min(
                255, static_cast<int>(values[channel] * boost));
        }
    }
    return {
        height / 255.0f,
        values[0] / 255.0f,
        values[1] / 255.0f,
        values[2] / 255.0f,
    };
}

bool SBDeck::installAnalysis(
    std::vector<WaveSample> wave,
    double columnsPerSecond,
    const double *beatSeconds,
    const uint8_t *beatInBar,
    size_t beatCount,
    uint64_t expectedGeneration) {
    std::vector<GridVertex> grid;
    std::vector<BeatPosition> beatPositions;
    if (!buildBeatGeometry(beatSeconds, beatInBar, beatCount, grid, beatPositions)) return false;

    std::array<uint32_t, kWaveMipLevels> waveMipOffsets{};
    std::array<uint32_t, kWaveMipLevels> waveMipCounts{};
    size_t waveMipCount = 0;
    std::vector<WaveSample> wavePyramid = buildWavePyramid(
        wave, waveMipOffsets, waveMipCounts, waveMipCount);
    id<MTLBuffer> waveBuffer = [device_
        newBufferWithBytes:wavePyramid.data()
        length:wavePyramid.size() * sizeof(WaveSample)
        options:MTLResourceStorageModeShared];
    id<MTLBuffer> gridBuffer = grid.empty() ? nil
        : [device_ newBufferWithBytes:grid.data()
            length:grid.size() * sizeof(GridVertex)
            options:MTLResourceStorageModeShared];
    if (!waveBuffer) {
        setError(-40, "Metal waveform buffer allocation failed");
        return false;
    }
    std::lock_guard<std::mutex> lock(renderMutex_);
    if (expectedGeneration
            && renderGeneration_.load(std::memory_order_acquire)
                != expectedGeneration) {
        return false;
    }
    waveBuffer_ = waveBuffer;
    detailBuffer_ = waveBuffer;
    audioDetailBuffer_ = nil;
    blueOverviewBuffer_ = nil;
    threeBandOverviewBuffer_ = nil;
    blueOverviewCount_ = 0;
    threeBandOverviewCount_ = 0;
    waveSampleCount_ = wave.size();
    waveMipOffsets_ = waveMipOffsets;
    waveMipCounts_ = waveMipCounts;
    waveMipCount_ = waveMipCount;
    detailSampleCount_ = wave.size();
    audioDetailSampleCount_ = 0;
    waveSamplesPerSecond_ = static_cast<float>(columnsPerSecond);
    detailSamplesPerSecond_ = static_cast<float>(columnsPerSecond);
    audioDetailSamplesPerSecond_ = 0.0f;
    audioDetailMipCount_ = 0;
    audioDetailMipOffsets_.fill(0);
    audioDetailMipCounts_.fill(0);
    audioDetailMipDivisors_.fill(0);
    audioDetailRangeOffset_ = 0;
    audioDetailRangeLeafCount_ = 0;
    if (!gridOverrideActive_) {
        gridBuffer_ = gridBuffer;
        gridVertexCount_ = grid.size();
        beatPositions_ = std::move(beatPositions);
    }
    waveformRevision_.fetch_add(1, std::memory_order_acq_rel);
    cueBuffer_ = nil;
    hotCueBuffer_ = nil;
    hotCueCount_ = 0;
    cueVertexCount_ = 0;
    cueMarkerCount_ = 0;
    memoryCueSeconds_.clear();
    return true;
}

bool SBDeck::setPackedAnalysis(
    uint64_t expectedGeneration,
    const uint8_t *heights,
    const uint8_t *rgb,
    size_t count,
    double columnsPerSecond,
    const double *beatSeconds,
    const uint8_t *beatInBar,
    size_t beatCount) {
    if (!heights || !rgb || !count) {
        return false;
    }
    if (expectedGeneration
            && renderGeneration_.load(std::memory_order_acquire)
                != expectedGeneration) {
        return false;
    }
    std::vector<WaveSample> wave;
    wave.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        wave.push_back(packedWaveSample(heights[i], rgb + i * 3));
    }
    return installAnalysis(
        std::move(wave), columnsPerSecond, beatSeconds, beatInBar,
        beatCount, expectedGeneration);
}

bool SBDeck::setPackedOverview(
    uint64_t expectedGeneration,
    const uint8_t *heights,
    const uint8_t *rgb,
    size_t count,
    double columnsPerSecond,
    const double *beatSeconds,
    const uint8_t *beatInBar,
    size_t beatCount) {
    if (!heights || !rgb || !count || columnsPerSecond <= 0
            || (expectedGeneration
                && renderGeneration_.load(std::memory_order_acquire)
                    != expectedGeneration)) {
        return false;
    }
    std::vector<WaveSample> wave;
    wave.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        wave.push_back(packedWaveSample(heights[i], rgb + i * 3));
    }
    std::array<uint32_t, kWaveMipLevels> waveMipOffsets{};
    std::array<uint32_t, kWaveMipLevels> waveMipCounts{};
    size_t waveMipCount = 0;
    std::vector<WaveSample> wavePyramid = buildWavePyramid(
        wave, waveMipOffsets, waveMipCounts, waveMipCount);

    std::vector<GridVertex> grid;
    std::vector<BeatPosition> beatPositions;
    if (!buildBeatGeometry(beatSeconds, beatInBar, beatCount, grid, beatPositions)) return false;
    id<MTLBuffer> waveBuffer =
        [device_ newBufferWithBytes:wavePyramid.data()
            length:wavePyramid.size() * sizeof(WaveSample)
            options:MTLResourceStorageModeShared];
    id<MTLBuffer> gridBuffer = grid.empty() ? nil
        : [device_ newBufferWithBytes:grid.data()
            length:grid.size() * sizeof(GridVertex)
            options:MTLResourceStorageModeShared];
    if (!waveBuffer) {
        setError(-40, "Metal waveform buffer allocation failed");
        return false;
    }
    std::lock_guard<std::mutex> lock(renderMutex_);
    if (expectedGeneration
            && renderGeneration_.load(std::memory_order_acquire)
                != expectedGeneration) {
        return false;
    }
    waveBuffer_ = waveBuffer;
    detailBuffer_ = waveBuffer;
    waveSampleCount_ = wave.size();
    detailSampleCount_ = wave.size();
    waveSamplesPerSecond_ = static_cast<float>(columnsPerSecond);
    detailSamplesPerSecond_ = static_cast<float>(columnsPerSecond);
    waveMipOffsets_ = waveMipOffsets;
    waveMipCounts_ = waveMipCounts;
    waveMipCount_ = waveMipCount;
    if (!gridOverrideActive_) {
        gridBuffer_ = gridBuffer;
        gridVertexCount_ = grid.size();
        beatPositions_ = std::move(beatPositions);
    }
    waveformRevision_.fetch_add(1, std::memory_order_acq_rel);
    return true;
}

bool SBDeck::setPackedOverview16(
    uint64_t expectedGeneration,
    const uint16_t *heights,
    const uint8_t *rgb,
    size_t count,
    double columnsPerSecond,
    const double *beatSeconds,
    const uint8_t *beatInBar,
    size_t beatCount) {
    if (!heights || !rgb || !count) {
        return false;
    }
    // The overview is only 22 physical pixels tall after padding, so one
    // display byte already exceeds its raster resolution. Persisted u16
    // remains linear/high-precision; this short-lived upload applies the
    // same smooth visibility curve as ultra geometry.
    std::vector<uint8_t> displayed;
    displayed.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        const float height = displayWaveformHeight(heights[i]);
        displayed.push_back(static_cast<uint8_t>(std::clamp(
            std::lround(height * 255.0f), 0L, 255L)));
    }
    return setPackedOverview(
        expectedGeneration, displayed.data(), rgb, count,
        columnsPerSecond, beatSeconds, beatInBar, beatCount);
}

bool SBDeck::setDetailAnalysis(
    const float *heights,
    const uint8_t *rgb,
    size_t count,
    double samplesPerSecond) {
    if (!heights || !rgb || !count || samplesPerSecond <= 0) {
        return false;
    }
    std::vector<WaveSample> detail;
    detail.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        detail.push_back({
            std::clamp(heights[i], 0.0f, 1.0f),
            rgb[i * 3] / 255.0f,
            rgb[i * 3 + 1] / 255.0f,
            rgb[i * 3 + 2] / 255.0f,
        });
    }
    std::array<uint32_t, kWaveMipLevels> mipOffsets{};
    std::array<uint32_t, kWaveMipLevels> mipCounts{};
    size_t mipCount = 0;
    std::vector<WaveSample> pyramid = buildWavePyramid(
        detail, mipOffsets, mipCounts, mipCount);
    id<MTLBuffer> buffer = [device_ newBufferWithBytes:pyramid.data()
        length:pyramid.size() * sizeof(WaveSample)
        options:MTLResourceStorageModeShared];
    if (!buffer) {
        setError(-41, "Metal detail waveform buffer allocation failed");
        return false;
    }
    std::lock_guard<std::mutex> lock(renderMutex_);
    waveBuffer_ = buffer;
    waveSampleCount_ = detail.size();
    waveSamplesPerSecond_ = static_cast<float>(samplesPerSecond);
    waveMipOffsets_ = mipOffsets;
    waveMipCounts_ = mipCounts;
    waveMipCount_ = mipCount;
    detailBuffer_ = buffer;
    detailSampleCount_ = detail.size();
    detailSamplesPerSecond_ = static_cast<float>(samplesPerSecond);
    waveformRevision_.fetch_add(1, std::memory_order_acq_rel);
    return true;
}

bool SBDeck::setDetailBands(const uint8_t *bands, size_t count) {
    if (!bands || !count) {
        return false;
    }
    std::vector<WaveSample> detail;
    {
        std::lock_guard<std::mutex> lock(renderMutex_);
        if (detailSamplesPerSecond_ <= 0.0f) {
            return false;
        }
    }
    detail.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        const float low = std::clamp(
            (bands[i * 3] & 0x7f) * 0.40f / 64.0f,
            0.0f, 1.0f);
        const float mid = std::clamp(
            (bands[i * 3 + 1] & 0x7f) * 0.43f / 64.0f,
            0.0f, 1.0f);
        const float high = std::clamp(
            (bands[i * 3 + 2] & 0x7f) * 0.40f / 64.0f,
            0.0f, 1.0f);
        const float height = std::max({mid, high, low});
        detail.push_back({
            height,
            height > 0.0f ? low / height : 0.0f,
            height > 0.0f ? mid / height : 0.0f,
            height > 0.0f ? high / height : 0.0f,
        });
    }
    std::array<uint32_t, kWaveMipLevels> mipOffsets{};
    std::array<uint32_t, kWaveMipLevels> mipCounts{};
    size_t mipCount = 0;
    std::vector<WaveSample> pyramid = buildThreeBandPyramid(
        detail, mipOffsets, mipCounts, mipCount);
    id<MTLBuffer> buffer = [device_ newBufferWithBytes:pyramid.data()
        length:pyramid.size() * sizeof(WaveSample)
        options:MTLResourceStorageModeShared];
    if (!buffer) {
        setError(-42, "Metal three-band waveform allocation failed");
        return false;
    }
    std::lock_guard<std::mutex> lock(renderMutex_);
    waveBuffer_ = buffer;
    detailBuffer_ = buffer;
    waveSampleCount_ = detail.size();
    detailSampleCount_ = detail.size();
    waveSamplesPerSecond_ = detailSamplesPerSecond_;
    waveMipOffsets_ = mipOffsets;
    waveMipCounts_ = mipCounts;
    waveMipCount_ = mipCount;
    threeBandActive_ = true;
    waveformRevision_.fetch_add(1, std::memory_order_acq_rel);
    return true;
}

WaveSample SBDeck::blueWaveSample(uint8_t packed) {
    const float height = displayWaveformHeight(
        (packed & 0x1f) / 31.0f);
    const float luminance = ((packed >> 5) & 0x07) / 7.0f;
    // Preserve PWV3's overview contour and fallback luminance carrier.
    // The main BLUE palette uses the resident song-color field instead.
    return {
        height,
        0.08f,
        0.07f + 0.78f * luminance,
        0.86f,
    };
}

WaveSample SBDeck::rgbWaveSample(const uint8_t *packed) {
    const uint16_t value =
        static_cast<uint16_t>(packed[0]) << 8
        | static_cast<uint16_t>(packed[1]);
    const uint8_t raw[3] = {
        static_cast<uint8_t>((value & 0xe000) >> 12),
        static_cast<uint8_t>((value & 0x1c00) >> 10),
        static_cast<uint8_t>((value & 0x0380) >> 7),
    };
    // PWV5 stores one compact RGB display color, not three independent
    // band heights. Expand each channel through its own encoded range:
    // red uses the even 0..14 codes while green and blue use 0..7.
    return {
        displayWaveformHeight(
            ((value & 0x007c) >> 2) / 31.0f),
        raw[0] / 14.0f,
        raw[1] / 7.0f,
        raw[2] / 7.0f,
    };
}

WaveSample SBDeck::threeBandWaveSample(const uint8_t *packed) {
    // The supplied Rekordbox pixels establish the stored display-layer
    // order as blue-low, amber-mid, white-high. Each layer also has its
    // own measured vertical transfer.
    const float low = std::clamp(
        (packed[0] & 0x7f) * 0.40f / 64.0f, 0.0f, 1.0f);
    const float mid = std::clamp(
        (packed[1] & 0x7f) * 0.43f / 64.0f, 0.0f, 1.0f);
    const float high = std::clamp(
        (packed[2] & 0x7f) * 0.40f / 64.0f, 0.0f, 1.0f);
    const float height = std::max({low, mid, high});
    return {
        height,
        height > 0.0f ? low / height : 0.0f,
        height > 0.0f ? mid / height : 0.0f,
        height > 0.0f ? high / height : 0.0f,
    };
}

bool SBDeck::activateWaveformModeLocked() {
    const size_t index = waveformMode_ - 1;
    if (index >= displayWaveforms_.size()) {
        return false;
    }
    const DisplayWaveform &selected = displayWaveforms_[index];
    if (!selected.buffer || !selected.sampleCount || !selected.mipCount) {
        return false;
    }
    waveBuffer_ = selected.buffer;
    detailBuffer_ = selected.buffer;
    waveSampleCount_ = selected.sampleCount;
    detailSampleCount_ = selected.sampleCount;
    waveSamplesPerSecond_ = selected.samplesPerSecond;
    detailSamplesPerSecond_ = selected.samplesPerSecond;
    waveMipOffsets_ = selected.mipOffsets;
    waveMipCounts_ = selected.mipCounts;
    waveMipCount_ = selected.mipCount;
    // Only PWV7 3BAND carries three independent band heights. PWV5 RGB
    // carries one color plus one compact height and must use the ordinary
    // single-color contour compositor.
    threeBandActive_ = waveformMode_ == 3;
    displayWaveformActive_ = true;
    waveformRevision_.fetch_add(1, std::memory_order_acq_rel);
    return true;
}

bool SBDeck::setWaveformStreams(
        const uint8_t *blueRows, size_t blueCount,
        const uint8_t *rgbRows, size_t rgbCount,
        const uint8_t *threeBandRows, size_t threeBandCount,
        double samplesPerSecond, uint64_t expectedGeneration) {
    if (expectedGeneration && expectedGeneration !=
            renderGeneration_.load(std::memory_order_acquire)) {
        return false;
    }
    if (!blueRows || !blueCount || !rgbRows || !rgbCount
            || !threeBandRows || !threeBandCount
            || samplesPerSecond <= 0.0) {
        return false;
    }
    std::array<std::vector<WaveSample>, 3> base;
    base[0].reserve(blueCount);
    base[1].reserve(rgbCount);
    base[2].reserve(threeBandCount);
    for (size_t i = 0; i < blueCount; ++i) {
        base[0].push_back(blueWaveSample(blueRows[i]));
    }
    for (size_t i = 0; i < rgbCount; ++i) {
        base[1].push_back(rgbWaveSample(rgbRows + i * 2));
    }
    for (size_t i = 0; i < threeBandCount; ++i) {
        base[2].push_back(threeBandWaveSample(
            threeBandRows + i * 3));
    }

    std::array<DisplayWaveform, 3> prepared;
    for (size_t mode = 0; mode < prepared.size(); ++mode) {
        std::vector<WaveSample> pyramid = mode == 2
            ? buildThreeBandPyramid(
                base[mode],
                prepared[mode].mipOffsets,
                prepared[mode].mipCounts,
                prepared[mode].mipCount)
            : buildWavePyramid(
                base[mode],
                prepared[mode].mipOffsets,
                prepared[mode].mipCounts,
                prepared[mode].mipCount);
        prepared[mode].buffer = [device_
            newBufferWithBytes:pyramid.data()
                length:pyramid.size() * sizeof(WaveSample)
                options:MTLResourceStorageModeShared];
        if (!prepared[mode].buffer) {
            setError(-46, "Metal waveform-mode buffer allocation failed");
            return false;
        }
        prepared[mode].sampleCount = base[mode].size();
        prepared[mode].samplesPerSecond =
            static_cast<float>(samplesPerSecond);
    }
    std::lock_guard<std::mutex> lock(renderMutex_);
    if (expectedGeneration && expectedGeneration !=
            renderGeneration_.load(std::memory_order_acquire)) {
        return false;
    }
    displayWaveforms_ = std::move(prepared);
    return activateWaveformModeLocked();
}

bool SBDeck::setBlueOverview(const uint8_t *rows, size_t count, uint64_t generation) {
    if (generation && generation != renderGeneration_.load(std::memory_order_acquire)) return false;
    if ((count && (!rows || count != 1200)) || (!count && rows)) return false;
    // SoundBox-generated PWV4 leaves both BLUE fields empty. Interpreting
    // those zeros as a ratio selects the palest entry across the whole song.
    // Publish the normal PWV3 fallback, clearing any previous preview.
    bool hasBlueFields = false;
    for (size_t i = 0; i < count; ++i) {
        if (rows[6 * i + 1] || rows[6 * i + 2]) {
            hasBlueFields = true;
            break;
        }
    }
    if (!hasBlueFields) count = 0;
    constexpr uint8_t palette[8][3] = {
        {16,96,152}, {16,128,184}, {8,144,248}, {16,184,232},
        {120,192,224}, {144,192,248}, {144,192,248}, {208,232,248},
    };
    std::vector<BlueOverviewSample> values;
    values.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        const uint8_t *point = rows + 6 * i;
        const int first = static_cast<int8_t>(point[0]);
        const int second = static_cast<int8_t>(point[1]);
        const int inverse = static_cast<int8_t>(point[2]);
        const int peak = std::max(first, second);
        const int index = peak > 0 && inverse >= 0
            ? std::clamp((peak - inverse) * 8 / peak, 0, 7) : 7;
        values.push_back({
            std::max({point[3], point[4], point[5]}) / 127.0f,
            point[5] / 127.0f,
            palette[index][0] / 255.0f,
            palette[index][1] / 255.0f,
            palette[index][2] / 255.0f});
    }
    id<MTLBuffer> buffer = count ? [device_ newBufferWithBytes:values.data()
        length:values.size() * sizeof(BlueOverviewSample)
        options:MTLResourceStorageModeShared] : nil;
    if (count && !buffer) {
        setError(-47, "Metal BLUE overview palette allocation failed");
        return false;
    }
    std::lock_guard<std::mutex> lock(renderMutex_);
    if (generation && generation != renderGeneration_.load(std::memory_order_acquire)) return false;
    blueOverviewBuffer_ = buffer;
    blueOverviewCount_ = count;
    return true;
}

bool SBDeck::setThreeBandOverview(const uint8_t *rows, size_t count, uint64_t generation) {
    if (generation && generation != renderGeneration_.load(std::memory_order_acquire)) return false;
    if ((count && (!rows || count != 1200)) || (!count && rows)) return false;
    const std::vector<uint8_t> pixels = threeBandOverviewPixels(rows, count);
    if (count && pixels.empty()) return false;
    id<MTLBuffer> buffer = count ? [device_ newBufferWithBytes:pixels.data()
        length:pixels.size() options:MTLResourceStorageModeShared] : nil;
    if (count && !buffer) {
        setError(-48, "Metal 3BAND overview allocation failed");
        return false;
    }
    std::lock_guard<std::mutex> lock(renderMutex_);
    if (generation && generation != renderGeneration_.load(std::memory_order_acquire)) return false;
    threeBandOverviewBuffer_ = buffer;
    threeBandOverviewCount_ = count;
    return true;
}

bool SBDeck::setWaveformMode(uint32_t mode) {
    if (mode < 1 || mode > 3) {
        return false;
    }
    std::lock_guard<std::mutex> lock(renderMutex_);
    waveformMode_ = mode;
    // Settings load can select a mode before this track's streams arrive.
    // Preserve the intent; setWaveformStreams activates it atomically.
    return !displayWaveforms_[mode - 1].buffer
        || activateWaveformModeLocked();
}

uint32_t SBDeck::waveformMode() {
    std::lock_guard<std::mutex> lock(renderMutex_);
    return waveformMode_;
}

bool SBDeck::setSpectralAnalysis(
    const uint8_t *,
    size_t,
    size_t,
    double) {
    // Kept as a no-op ABI slot for older Python adapters. The normalized
    // 24-band master is persisted analysis, not a display-color source:
    // remapping equal band thirds here destroys the dedicated RGB
    // filterbank's true local energy relationship.
    return false;
}

