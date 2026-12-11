#pragma once
// Include after native Uniforms. Owned by the existing display thread only.
inline bool rgbRedMainHeightRequired(const Uniforms& u) {
    return u.waveformMode == 2u && u.pixelsPerSecond < 128.0f;
}
inline bool rgbRedMainHeightMatches(const Uniforms& u, float preparedHeight) {
    // The reference's minimum visible span depends on main height. Keep this
    // RGB key out of BLUE/3BAND/inward cache decisions.
    return !rgbRedMainHeightRequired(u) || u.heightPoints == preparedHeight;
}
struct RGBRedOverviewKey {
    uint64_t generation = 0;
    id<MTLBuffer> wave = nil;
    id<MTLBuffer> detail = nil;
    Uniforms uniforms{};
    bool matches(const RGBRedOverviewKey& other) const {
        return generation == other.generation
            && wave == other.wave
            && detail == other.detail
            && std::memcmp(&uniforms, &other.uniforms, sizeof(uniforms)) == 0;
    }
};
inline Uniforms rgbRedOverviewUniforms(const Uniforms& source) {
    Uniforms u{};
    // Miniature reference is independent of main zoom, transport and main height.
    u.pixelsPerSecond = 128.0f;
    u.widthPoints = source.widthPoints;
    u.heightPoints = 28.0f;
    u.samplesPerSecond = source.samplesPerSecond;
    u.sampleCount = source.sampleCount;
    u.waveMipCount = source.waveMipCount;
    std::copy(std::begin(source.waveMipOffsets), std::end(source.waveMipOffsets),
        u.waveMipOffsets);
    std::copy(std::begin(source.waveMipCounts), std::end(source.waveMipCounts),
        u.waveMipCounts);
    u.drawableScale = source.drawableScale;
    u.drawableWidthPixels = source.drawableWidthPixels;
    u.durationSeconds = source.durationSeconds;
    u.audioDetailSamplesPerSecond = source.audioDetailSamplesPerSecond;
    u.audioDetailSampleCount = source.audioDetailSampleCount;
    u.audioDetailMipCount = source.audioDetailMipCount;
    std::copy(std::begin(source.audioDetailMipOffsets), std::end(source.audioDetailMipOffsets),
        u.audioDetailMipOffsets);
    std::copy(std::begin(source.audioDetailMipCounts), std::end(source.audioDetailMipCounts),
        u.audioDetailMipCounts);
    std::copy(std::begin(source.audioDetailMipDivisors), std::end(source.audioDetailMipDivisors),
        u.audioDetailMipDivisors);
    u.audioDetailRangeOffset = source.audioDetailRangeOffset;
    u.audioDetailRangeLeafCount = source.audioDetailRangeLeafCount;
    u.waveformMode = 2;
    return u;
}
struct RGBRedOverviewFrame {
    RGBRedOverviewKey key;
    id<MTLBuffer> gains = nil;
    // 0=pending on the same tracked queue; 1=GPU success; -1=GPU failure.
    std::atomic<int> gpuStatus{0};
    // Set only after the command buffer containing preparation was committed.
    bool committed = false;
};
inline bool rgbRedOverviewReusable(const std::shared_ptr<RGBRedOverviewFrame>& frame,
        const RGBRedOverviewKey& key) {
    return frame && frame->committed
        && frame->gpuStatus.load(std::memory_order_acquire) >= 0
        && frame->key.matches(key);
}
