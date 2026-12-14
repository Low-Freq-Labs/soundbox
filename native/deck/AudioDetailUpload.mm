#include "Deck.h"
#include "WaveformPreparation.h"

bool SBDeck::setAudioDetail(
    const uint8_t *heights, size_t count, double samplesPerSecond,
    uint64_t expectedGeneration) {
    if (expectedGeneration
            && renderGeneration_.load(std::memory_order_acquire)
                != expectedGeneration) {
        return false;
    }
    if (!heights || !count) {
        return false;
    }
    if (!std::isfinite(samplesPerSecond)) {
        return false;
    }
    if (samplesPerSecond <= 0) {
        return false;
    }
    if (samplesPerSecond > std::numeric_limits<float>::max()) {
        return false;
    }
    if (count > std::numeric_limits<int32_t>::max()) {
        return false;
    }
    std::vector<AudioEnvelopeSample> detail;
    detail.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        const uint16_t displayed =
            static_cast<uint16_t>(
                static_cast<uint16_t>(heights[i]) * 257u);
        const int16_t signedDisplayed = static_cast<int16_t>(
            std::lround(displayed / 65535.0 * 32767.0));
        detail.push_back({
            displayed, displayed,
            static_cast<int16_t>(-signedDisplayed),
            signedDisplayed,
        });
    }
    return installAudioDetail(
        std::move(detail), count, samplesPerSecond, expectedGeneration);
}

bool SBDeck::setAudioDetail16(
    const uint16_t *heights, size_t count, double samplesPerSecond,
    uint64_t expectedGeneration) {
    if (expectedGeneration
            && renderGeneration_.load(std::memory_order_acquire)
                != expectedGeneration) {
        return false;
    }
    if (!heights || !count) {
        return false;
    }
    if (!std::isfinite(samplesPerSecond)) {
        return false;
    }
    if (samplesPerSecond <= 0) {
        return false;
    }
    if (samplesPerSecond > std::numeric_limits<float>::max()) {
        return false;
    }
    if (count > std::numeric_limits<int32_t>::max()) {
        return false;
    }
    std::vector<AudioEnvelopeSample> detail;
    detail.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        const float displayed = displayWaveformHeight(heights[i]);
        const int16_t signedDisplayed = static_cast<int16_t>(std::clamp(
            std::lround(displayed * 32767.0f), 0L, 32767L));
        detail.push_back({
            static_cast<uint16_t>(std::clamp(
                std::lround(displayed * 65535.0f), 0L, 65535L)),
            static_cast<uint16_t>(std::clamp(
                std::lround(displayed * 65535.0f), 0L, 65535L)),
            static_cast<int16_t>(-signedDisplayed),
            signedDisplayed,
        });
    }
    return installAudioDetail(
        std::move(detail), count, samplesPerSecond, expectedGeneration);
}

bool SBDeck::setAudioDetailPolarity16(
    const uint16_t *upper, const uint16_t *lower,
    size_t count, double samplesPerSecond,
    uint64_t expectedGeneration,
    const int16_t *minimum,
    const int16_t *maximum) {
    if (expectedGeneration
            && renderGeneration_.load(std::memory_order_acquire)
                != expectedGeneration) {
        return false;
    }
    if (!upper || !lower || !count) {
        return false;
    }
    if (!std::isfinite(samplesPerSecond)) {
        return false;
    }
    if (samplesPerSecond <= 0) {
        return false;
    }
    if (samplesPerSecond > std::numeric_limits<float>::max()) {
        return false;
    }
    if (count > std::numeric_limits<int32_t>::max()) {
        return false;
    }
    const auto displaySigned = [](int16_t encoded) {
        const float magnitude = std::abs(
            static_cast<int>(encoded)) / 32767.0f;
        const float displayed = displayWaveformHeight(magnitude);
        return static_cast<int16_t>(std::clamp(
            std::lround(std::copysign(
                displayed * 32767.0f,
                static_cast<float>(encoded))),
            -32767L, 32767L));
    };
    if (minimum && maximum) {
        std::vector<AudioEnvelopeSample> detail;
        detail.reserve(count);
        for (size_t i = 0; i < count; ++i) {
            const float displayedUpper =
                displayWaveformHeight(upper[i]);
            const float displayedLower =
                displayWaveformHeight(lower[i]);
            detail.push_back({
                static_cast<uint16_t>(std::clamp(
                    std::lround(displayedUpper * 65535.0f),
                    0L, 65535L)),
                static_cast<uint16_t>(std::clamp(
                    std::lround(displayedLower * 65535.0f),
                    0L, 65535L)),
                displaySigned(minimum[i]),
                displaySigned(maximum[i]),
            });
        }
        return installAudioDetail(
            std::move(detail), count, samplesPerSecond,
            expectedGeneration);
    }
    // Compatibility for V3 records that predate signed range sections:
    // build a short coherent crest instead of exposing their raw,
    // independent maxima as a hairy trace. The result is only a temporary
    // symmetric interval until the rolling V4 recook provides the actual
    // signed minimum and maximum used by BLUE and RGB.
    const size_t crestWindow = std::max<size_t>(
        1, static_cast<size_t>(std::lround(
            samplesPerSecond * 0.001)));
    std::vector<float> crestUpper(count);
    std::vector<float> crestLower(count);
    const auto buildCrest = [&](const uint16_t *source,
                                std::vector<float> &target) {
        const int64_t half =
            static_cast<int64_t>(crestWindow / 2);
        for (size_t i = 0; i < count; ++i) {
            double squareSum = 0.0;
            uint16_t peak = 0;
            for (size_t tap = 0; tap < crestWindow; ++tap) {
                const int64_t rawIndex =
                    static_cast<int64_t>(i)
                    + static_cast<int64_t>(tap) - half;
                const size_t index = static_cast<size_t>(std::clamp(
                    rawIndex, int64_t{0},
                    static_cast<int64_t>(count - 1)));
                const double value = source[index];
                squareSum += value * value;
                peak = std::max(peak, source[index]);
            }
            const double rms = std::sqrt(
                squareSum / static_cast<double>(crestWindow));
            target[i] = static_cast<float>(std::sqrt(
                rms * static_cast<double>(peak)));
        }
    };
    buildCrest(upper, crestUpper);
    buildCrest(lower, crestLower);

    std::vector<float> positive;
    positive.reserve(count * 2);
    for (const auto *side : {&crestUpper, &crestLower}) {
        for (const float value : *side) {
            if (value > 0.0f) {
                positive.push_back(value);
            }
        }
    }
    float ceiling = 1.0f;
    if (!positive.empty()) {
        const double rank =
            0.999 * static_cast<double>(positive.size() - 1);
        const size_t below = static_cast<size_t>(std::floor(rank));
        const size_t above = static_cast<size_t>(std::ceil(rank));
        std::nth_element(
            positive.begin(), positive.begin() + below, positive.end());
        const float lowerValue = positive[below];
        float upperValue = lowerValue;
        if (above != below) {
            std::nth_element(
                positive.begin(), positive.begin() + above,
                positive.end());
            upperValue = positive[above];
        }
        ceiling = std::max(
            1.0f,
            lowerValue + static_cast<float>(rank - below)
                * (upperValue - lowerValue));
    }
    std::vector<AudioEnvelopeSample> detail;
    detail.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        const float displayedUpper = displayWaveformHeight(
            std::clamp(crestUpper[i] / ceiling, 0.0f, 1.0f));
        const float displayedLower = displayWaveformHeight(
            std::clamp(crestLower[i] / ceiling, 0.0f, 1.0f));
        const int16_t fallbackMinimum = static_cast<int16_t>(std::clamp(
            -std::lround(displayedLower * 32767.0f),
            -32767L, 0L));
        const int16_t fallbackMaximum = static_cast<int16_t>(std::clamp(
            std::lround(displayedUpper * 32767.0f),
            0L, 32767L));
        detail.push_back({
            static_cast<uint16_t>(std::clamp(
                std::lround(displayedUpper * 65535.0f), 0L, 65535L)),
            static_cast<uint16_t>(std::clamp(
                std::lround(displayedLower * 65535.0f), 0L, 65535L)),
            minimum ? displaySigned(minimum[i]) : fallbackMinimum,
            maximum ? displaySigned(maximum[i]) : fallbackMaximum,
        });
    }
    return installAudioDetail(
        std::move(detail), count, samplesPerSecond, expectedGeneration);
}

bool SBDeck::setAudioDetailRangeMips16(
    const int16_t *minimum, const int16_t *maximum,
    const uint32_t *levelCounts, const uint32_t *levelDivisors,
    size_t levelCount, size_t baseCount, double samplesPerSecond,
    uint64_t expectedGeneration) {
    if (expectedGeneration
            && renderGeneration_.load(std::memory_order_acquire)
                != expectedGeneration) {
        return false;
    }
    if (!minimum || !maximum || !levelCounts || !levelDivisors
            || !levelCount || levelCount > kWaveMipLevels
            || !baseCount) {
        return false;
    }
    if (!std::isfinite(samplesPerSecond)) {
        return false;
    }
    if (samplesPerSecond <= 0) {
        return false;
    }
    if (samplesPerSecond > std::numeric_limits<float>::max()) {
        return false;
    }
    std::array<uint32_t, kWaveMipLevels> mipOffsets{};
    std::array<uint32_t, kWaveMipLevels> mipCounts{};
    std::array<uint32_t, kWaveMipLevels> mipDivisors{};
    size_t totalCount = 0;
    for (size_t level = 0; level < levelCount; ++level) {
        const uint32_t divisor = levelDivisors[level];
        const size_t expectedCount =
            divisor ? baseCount / divisor + (baseCount % divisor != 0) : 0;
        if (!divisor || !levelCounts[level]
                || levelCounts[level] != expectedCount
                || totalCount > std::numeric_limits<uint32_t>::max()
                    - levelCounts[level]) {
            return false;
        }
        mipOffsets[level] = static_cast<uint32_t>(totalCount);
        mipCounts[level] = levelCounts[level];
        mipDivisors[level] = divisor;
        totalCount += levelCounts[level];
    }
    AudioDetailRangeLayout rangeLayout;
    if (!audioDetailRangeLayout(totalCount, mipCounts[0], rangeLayout)) {
        return false;
    }
    const auto &displaySigned = signedWaveformDisplayTable();
    id<MTLBuffer> buffer = [device_ newBufferWithLength:
        rangeLayout.sampleCount * sizeof(AudioEnvelopeSample)
        options:MTLResourceStorageModeShared];
    if (!buffer) {
        setError(-43, "Metal audio-detail mip allocation failed");
        return false;
    }
    auto *pyramid = static_cast<AudioEnvelopeSample *>(buffer.contents);
    for (size_t index = 0; index < totalCount; ++index) {
        if ((index & 4095) == 0 && expectedGeneration
                && renderGeneration_.load(std::memory_order_acquire)
                    != expectedGeneration) {
            return false;
        }
        if (minimum[index] > maximum[index]) {
            return false;
        }
        const int16_t displayedMinimum =
            displaySigned[static_cast<uint16_t>(minimum[index])];
        const int16_t displayedMaximum =
            displaySigned[static_cast<uint16_t>(maximum[index])];
        const uint16_t upper = static_cast<uint16_t>(std::clamp(
            static_cast<int>(displayedMaximum) * 2, 0, 65535));
        const uint16_t lower = static_cast<uint16_t>(std::clamp(
            -static_cast<int>(displayedMinimum) * 2, 0, 65535));
        pyramid[index] = {
            upper, lower, displayedMinimum, displayedMaximum,
        };
    }
    if (!buildAudioDetailRangeIndex(
            pyramid, mipOffsets[0], mipCounts[0], rangeLayout,
            renderGeneration_, expectedGeneration)) {
        return false;
    }
    std::lock_guard<std::mutex> lock(renderMutex_);
    if (expectedGeneration
            && renderGeneration_.load(std::memory_order_acquire)
                != expectedGeneration) {
        return false;
    }
    audioDetailBuffer_ = buffer;
    audioDetailSampleCount_ = baseCount;
    audioDetailSamplesPerSecond_ =
        static_cast<float>(samplesPerSecond);
    audioDetailMipCount_ = levelCount;
    audioDetailMipOffsets_ = mipOffsets;
    audioDetailMipCounts_ = mipCounts;
    audioDetailMipDivisors_ = mipDivisors;
    audioDetailRangeOffset_ = rangeLayout.offset;
    audioDetailRangeLeafCount_ = rangeLayout.leafCount;
    waveformRevision_.fetch_add(1, std::memory_order_acq_rel);
    return true;
}

bool SBDeck::installAudioDetail(
    std::vector<AudioEnvelopeSample> detail,
    size_t count, double samplesPerSecond,
    uint64_t expectedGeneration) {
    if (!std::isfinite(samplesPerSecond)) {
        return false;
    }
    if (samplesPerSecond <= 0) {
        return false;
    }
    if (samplesPerSecond > std::numeric_limits<float>::max()) {
        return false;
    }
    // Upper and lower polarity peaks stay independent through every
    // song-anchored mip. Use footprint-matched integer divisors instead of
    // power-of-two-only levels: choosing 8 source cells for a 4.2-cell
    // physical pixel visibly rounds away nearly half the contour detail.
    // The denser ladder always stays at or just above the pixel footprint,
    // retaining the anti-aliasing contract without that 2x oversmoothing.
    // Legacy one-height inputs are duplicated by their setters until the
    // rolling v3 cache migration replaces them.
    std::array<uint32_t, kWaveMipLevels> mipOffsets{};
    std::array<uint32_t, kWaveMipLevels> mipCounts{};
    std::array<uint32_t, kWaveMipLevels> mipDivisors{};
    if (detail.empty() || detail.size() > std::numeric_limits<int32_t>::max()) {
        return false;
    }
    std::vector<AudioEnvelopeSample> pyramid;
    size_t mipCount = 0;
    for (const uint32_t divisor : kAudioDetailMipDivisors) {
        if (mipCount >= kWaveMipLevels) {
            break;
        }
        const size_t levelCount =
            (detail.size() + divisor - 1) / divisor;
        std::vector<AudioEnvelopeSample> level;
        level.reserve(levelCount);
        for (size_t start = 0; start < detail.size();
                start += divisor) {
            AudioEnvelopeSample peak{
                0, 0,
                std::numeric_limits<int16_t>::max(),
                std::numeric_limits<int16_t>::min(),
            };
            const size_t end = std::min(
                detail.size(), start + divisor);
            for (size_t i = start; i < end; ++i) {
                if ((i & 4095) == 0 && expectedGeneration
                        && renderGeneration_.load(std::memory_order_acquire)
                            != expectedGeneration) {
                    return false;
                }
                peak.upper = std::max(peak.upper, detail[i].upper);
                peak.lower = std::max(peak.lower, detail[i].lower);
                peak.minimum = std::min(
                    peak.minimum, detail[i].minimum);
                peak.maximum = std::max(
                    peak.maximum, detail[i].maximum);
            }
            level.push_back(peak);
        }
        if (pyramid.size() > std::numeric_limits<uint32_t>::max() - level.size()) {
            return false;
        }
        mipOffsets[mipCount] = static_cast<uint32_t>(pyramid.size());
        mipCounts[mipCount] = static_cast<uint32_t>(level.size());
        mipDivisors[mipCount] = divisor;
        pyramid.insert(pyramid.end(), level.begin(), level.end());
        ++mipCount;
        if (levelCount <= 1) {
            break;
        }
    }
    AudioDetailRangeLayout rangeLayout;
    if (!audioDetailRangeLayout(pyramid.size(), mipCounts[0], rangeLayout)) {
        return false;
    }
    id<MTLBuffer> buffer = [device_ newBufferWithLength:
        rangeLayout.sampleCount * sizeof(AudioEnvelopeSample)
        options:MTLResourceStorageModeShared];
    if (!buffer) {
        setError(-43, "Metal audio-detail waveform allocation failed");
        return false;
    }
    auto *samples = static_cast<AudioEnvelopeSample *>(buffer.contents);
    std::memcpy(samples, pyramid.data(), pyramid.size() * sizeof(AudioEnvelopeSample));
    if (!buildAudioDetailRangeIndex(
            samples, mipOffsets[0], mipCounts[0], rangeLayout,
            renderGeneration_, expectedGeneration)) {
        return false;
    }
    std::lock_guard<std::mutex> lock(renderMutex_);
    if (expectedGeneration
            && renderGeneration_.load(std::memory_order_acquire)
                != expectedGeneration) {
        return false;
    }
    audioDetailBuffer_ = buffer;
    audioDetailSampleCount_ = count;
    audioDetailSamplesPerSecond_ = static_cast<float>(samplesPerSecond);
    audioDetailMipCount_ = mipCount;
    audioDetailMipOffsets_ = mipOffsets;
    audioDetailMipCounts_ = mipCounts;
    audioDetailMipDivisors_ = mipDivisors;
    audioDetailRangeOffset_ = rangeLayout.offset;
    audioDetailRangeLeafCount_ = rangeLayout.leafCount;
    waveformRevision_.fetch_add(1, std::memory_order_acq_rel);
    return true;
}
