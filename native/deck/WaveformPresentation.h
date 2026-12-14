#pragma once

// Pure presentation coordinates; never changes the transport or cache clock.
#include <cmath>
#include <cstdint>

static inline double waveformAttributeOffset(
        uint32_t mode, float zoom, float drawableScale,
        double exactCenter, int64_t tileCenter, float samplesPerPixel) {
    // BLUE follows RGB's accepted raster phase. Independent PWV7 bands retain
    // continuous motion; source audio, seeks and the song lattice stay exact.
    const bool middleRGB = (mode == 1 || mode == 2)
        && (zoom == 64.0f || zoom == 128.0f || zoom == 184.0f);
    const bool logicalRGB = (mode == 1 || mode == 2) && (zoom == 576.0f || zoom == 864.0f);
    const bool continuous = mode != 0 && !middleRGB && !logicalRGB;
    const double pixelStep = zoom <= 384.0f ? 1.0 : drawableScale;
    const double quantum = samplesPerPixel * pixelStep;
    return (continuous ? exactCenter
        : std::round(exactCenter / quantum) * quantum)
        - static_cast<double>(tileCenter);
}

struct WaveformPresentationPose {
    double frame;
    double attributeCenter;
};

static inline WaveformPresentationPose waveformPresentationPose(
        uint32_t mode, bool moving, float zoom, float drawableScale,
        double exactFrame, double rate, float samplesPerPixel) {
    const double exactAttributeCenter = exactFrame / rate
        * static_cast<double>(zoom) * static_cast<double>(drawableScale)
        * static_cast<double>(samplesPerPixel);
    if (moving && (mode == 1u || mode == 2u)) {
        // One presentation pixel owns waveform, guides, cues and ruler.
        // Audio and the attribute cache continue to use the exact source clock.
        const double physicalRate = zoom * drawableScale;
        const double pixel = std::round(exactFrame / rate * physicalRate);
        return {pixel / physicalRate * rate, pixel * samplesPerPixel};
    }
    // Preserve the accepted paused/preview phase and independent PWV7 motion.
    return {exactFrame, waveformAttributeOffset(mode, zoom, drawableScale,
        exactAttributeCenter, 0, samplesPerPixel)};
}

