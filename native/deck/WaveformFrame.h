#pragma once

#include "WaveformTypes.h"
#include "WaveformPresentation.h"

// One display callback's strong surface snapshot. Capture under renderMutex_;
// encode after unlock. Source revision, buffers, overlays and pose travel together.
struct WaveformFrame {
    Uniforms uniforms{};
    double exactFrame = 0.0;
    uint64_t submittedFrame = 0;
    uint64_t submittedGeneration = 0;
    uint64_t submittedSeek = 0;
    double rate = 1.0;
    float drawableScale = 1.0f;
    WaveformPresentationPose presentation{};
    BeatPosition currentBeat{};
    bool hasCurrentBeat = false;
    id<MTLBuffer> waveBuffer = nil;
    id<MTLTexture> rgbSurface = nil;
    id<MTLBuffer> geometryBuffer = nil;
    DisplayWaveform geometryWaveform;
    id<MTLBuffer> audioDetailBuffer = nil;
    id<MTLBuffer> blueOverviewBuffer = nil;
    id<MTLBuffer> threeBandOverviewBuffer = nil;
    id<MTLBuffer> gridBuffer = nil;
    id<MTLBuffer> sessionCueBuffer = nil;
    id<MTLBuffer> cueBuffer = nil;
    id<MTLBuffer> hotCueBuffer = nil;
    NSUInteger gridVertexCount = 0;
    NSUInteger sessionCueVertexCount = 0;
    NSUInteger cueVertexCount = 0;
    uint64_t waveformRevision = 0;
};
