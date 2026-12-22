#pragma once

// Private deck ownership. Only SoundboxDeck.h is a supported external interface.
#include "../DecodeWake.h"
#include "../PlaybackState.h"
#include "../GainEnvelope.h"
#include "../PresentedFrameState.h"
#include "../PausedPresentation.h"
#include "../SoundboxDeck.h"
#include "AudioRing.h"
#include "FrameTrace.h"
#include "WaveformTypes.h"
#include "WaveformPresentation.h"

#import <AppKit/AppKit.h>
#import <AudioToolbox/AudioToolbox.h>
#import <QuartzCore/CAMetalDisplayLink.h>
#import <QuartzCore/CAMetalLayer.h>

#include <atomic>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

class SBDeck;
struct WaveformFrame;

@interface SBMetalView : NSView
@property(nonatomic, strong) CAMetalLayer *deckLayer;
- (void)syncDrawableGeometry;
@end

@interface SBDisplayDelegate : NSObject<CAMetalDisplayLinkDelegate>
@property(nonatomic, assign) SBDeck *deck;
@end

class SBDeck {
public:
    explicit SBDeck(NSView *parent);
    ~SBDeck();

    // Transport.mm
    bool load(const char *path, uint64_t leadFrames = 0,
        uint64_t expectedFrames = 0, double expectedRate = 0);
    void play();
    void pause();
    void stop();
    void seek(uint64_t frame);

    void setGain(float gain);
    uint64_t rampGain(float gain, double durationMs);
    void setPreview(uint64_t frame, bool active);
    uint64_t beginPreviewHold();

    // Overlays.mm
    bool gridPosition(double seconds, uint32_t *bar, uint8_t *beat);
    void setBeatCountMode(uint32_t mode);
    bool setGrid(
        uint64_t expectedGeneration, const double *beatSeconds,
        const uint8_t *beatInBar, size_t beatCount, bool pinned);
    bool setSessionCue(uint32_t positionMillis, bool active);
    bool setCues(
        const uint32_t *positions,
        const uint8_t *kinds,
        const uint8_t *slots,
        const uint8_t *rgb,
        size_t count);

    // Renderer.mm
    void requestDisplay();
    void syncViewGeometry();
    int viewGeometry(
        double *parentWidth,
        double *viewWidth,
        double *drawableWidth);

    void draw(CAMetalDisplayLinkUpdate *update);

    // WaveformUpload.mm
    bool beginTrack(uint64_t generation);
    void beginWaveformUpdate();
    void endWaveformUpdate();
    float setZoom(float pixelsPerSecond);
    bool setAnalysis(
        const float *heights,
        const uint8_t *rgb,
        size_t count,
        double columnsPerSecond,
        const double *beatSeconds,
        const uint8_t *beatInBar,
        size_t beatCount,
        uint64_t expectedGeneration = 0);

    bool setPackedAnalysis(
        uint64_t expectedGeneration,
        const uint8_t *heights,
        const uint8_t *rgb,
        size_t count,
        double columnsPerSecond,
        const double *beatSeconds,
        const uint8_t *beatInBar,
        size_t beatCount);
    bool setPackedOverview(
        uint64_t expectedGeneration,
        const uint8_t *heights,
        const uint8_t *rgb,
        size_t count,
        double columnsPerSecond,
        const double *beatSeconds,
        const uint8_t *beatInBar,
        size_t beatCount);
    bool setPackedOverview16(
        uint64_t expectedGeneration,
        const uint16_t *heights,
        const uint8_t *rgb,
        size_t count,
        double columnsPerSecond,
        const double *beatSeconds,
        const uint8_t *beatInBar,
        size_t beatCount);
    bool setDetailAnalysis(
        const float *heights,
        const uint8_t *rgb,
        size_t count,
        double samplesPerSecond);
    bool setDetailBands(const uint8_t *bands, size_t count);

    bool setWaveformStreams(
        const uint8_t *blueRows, size_t blueCount,
        const uint8_t *rgbRows, size_t rgbCount,
        const uint8_t *threeBandRows, size_t threeBandCount,
        double samplesPerSecond, uint64_t expectedGeneration = 0);
    bool setBlueOverview(const uint8_t *rows, size_t count, uint64_t generation);
    bool setThreeBandOverview(const uint8_t *rows, size_t count, uint64_t generation);
    bool setWaveformMode(uint32_t mode);
    uint32_t waveformMode();
    bool setSpectralAnalysis(
        const uint8_t *,
        size_t,
        size_t,
        double);
    // AudioDetailUpload.mm: signed payload validation and atomic publication.
    bool setAudioDetail(
        const uint8_t *heights, size_t count, double samplesPerSecond,
        uint64_t expectedGeneration = 0);
    bool setAudioDetail16(
        const uint16_t *heights, size_t count, double samplesPerSecond,
        uint64_t expectedGeneration = 0);
    bool setAudioDetailPolarity16(
        const uint16_t *upper, const uint16_t *lower,
        size_t count, double samplesPerSecond,
        uint64_t expectedGeneration = 0,
        const int16_t *minimum = nullptr,
        const int16_t *maximum = nullptr);
    bool setAudioDetailRangeMips16(
        const int16_t *minimum, const int16_t *maximum,
        const uint32_t *levelCounts, const uint32_t *levelDivisors,
        size_t levelCount, size_t baseCount, double samplesPerSecond,
        uint64_t expectedGeneration = 0);

    // Diagnostics.mm
    double pixelsPerSecond() const;
    bool hasEnded() const;
    uint64_t positionFrame() const;
    int snapshot(SBDeckSnapshot *out);
    uint64_t visualFrameNow() const;
    uint64_t latestPresentedFrame();
    uint64_t latestScheduledFrame();
    uint64_t analysisSampleCount();
    double analysisSampleRate();
    uint64_t detailSampleCount();
    double detailSampleRate();
    double detailPeakHeight();
    uint64_t audioDetailMipCount();
    uint64_t audioDetailBufferBytes();
    uint64_t decodeWaitReturns() const;
    uint64_t cueMarkerCount();
    uint64_t displayCallbackCount() const;
    SBPresentationStatistics displayStatistics() const;
    double displayAverageFps() const;
    double displayMaxGapMs() const;
    double presentationErrorMeanMs() const;
    double presentationErrorStdDevMs() const;
    double presentationErrorMaxMs() const;
    void resetDisplayStats();
    bool beginTimingTrace(uint32_t maxFrames);
    bool beginFrameTrace(uint32_t maxFrames, uint32_t cropWidthPixels,
        bool includeOverview = false);
    bool frameTraceStatus(SBDeckFrameTraceStatus *out);
    bool finishFrameTrace(const char *outputDirectory);
    void cancelFrameTrace();

private:
    // Implementation helpers preserve the deck's shared thread/lifecycle owner.

    // Transport: commandMutex_ protects ordered intentions.
    void seekLocked(uint64_t frame);
    void startPlaybackIfReadyLocked();

    // Audio: realtime callback and read-only presentation prediction.
    double predictedFrame(CFTimeInterval presentationTime) const;
    void updateVisualClock(uint64_t sourceFrame, uint64_t hostTime, SBPlaybackState::Snapshot playback);
    static OSStatus renderCallback(
        void *refCon,
        AudioUnitRenderActionFlags *,
        const AudioTimeStamp *timestamp,
        UInt32,
        UInt32 frames,
        AudioBufferList *data);
    OSStatus render(
        const AudioTimeStamp *timestamp,
        UInt32 frames,
        AudioBufferList *data);
    static OSStatus deviceChanged(
        AudioObjectID,
        UInt32,
        const AudioObjectPropertyAddress *,
        void *clientData);
    void installDeviceListener();
    void removeDeviceListener();
    void restartAudioUnitForDefaultDevice();
    bool startAudioUnit(double sampleRate = 44100.0);
    bool activateAudioUnit(double sampleRate);
    void outputFailedLocked();
    bool configureAudioUnit(double sampleRate);
    void stopAudioUnit();

    // Decoder: one joined worker owns opening/refill/seek publication.
    void decodeLoop();
    void publishDecoderEnd(uint64_t generation, uint64_t seek,
        int code = 0, const char *message = "");
    void waitForRenderIdle();

    // Overlays: prepare immutable packets before publishing them.
    static bool buildBeatGeometry(
        const double *beatSeconds, const uint8_t *beatInBar, size_t beatCount,
        std::vector<GridVertex> &grid, std::vector<BeatPosition> &positions);
    bool rulerPosition(double seconds, BeatPosition &result) const;
    static void addBeatGrid(
        std::vector<GridVertex> &v, uint32_t millis, bool downbeat,
        const double *beats, size_t count, size_t index);
    static void addGridRect(
        std::vector<GridVertex> &v, uint32_t tMillis, float tPhase,
        float x0, float y0, float x1, float y1,
        float r, float g, float b, float a, bool overview = false,
        bool analyticVertical = false);
    static void addGridTriangle(
        std::vector<GridVertex> &v, uint32_t tMillis, float tPhase,
        float x0, float y0, float x1, float y1, float x2, float y2,
        float r, float g, float b, float a, bool overview = false);
    static void addCueLetter(
        std::vector<GridVertex> &v, uint32_t tMillis, uint8_t slot,
        float baseX, float baseY,
        float r, float g, float b, float a, bool overview);
    static void addGridText(
        std::vector<GridVertex> &v,
        uint32_t tMillis, float tPhase, const std::string &text,
        float baseX, float baseY,
        float r, float g, float b, float a);
    id<MTLBuffer> prepareOverlayBuffer(
        const Uniforms &uniforms, const BeatPosition *beat,
        NSUInteger &vertexCount);
    void drawPlayhead(
        id<MTLRenderCommandEncoder> encoder, id<MTLBuffer> buffer,
        NSUInteger vertexCount);

    // Renderer: view/display lifecycle and source-to-uniform clocks.
    void setUniformPosition(
        Uniforms &uniforms, double exactFrame, double rate);
    void postponePausedDisplay(
        SBPausedPresentation::Ticket ticket, double now);
    void createMetalView();
    void removeMetalView();
    void buildPipelines();
    void startDisplayThread();
    void stopDisplayThread();

    // Uploads: prepare outside renderMutex_, publish after fresh generation checks.
    static std::vector<WaveSample> buildWavePyramid(
        const std::vector<WaveSample> &base,
        std::array<uint32_t, kWaveMipLevels> &offsets,
        std::array<uint32_t, kWaveMipLevels> &counts,
        size_t &mipCount);
    static std::vector<WaveSample> buildThreeBandPyramid(
        const std::vector<WaveSample> &base,
        std::array<uint32_t, kWaveMipLevels> &offsets,
        std::array<uint32_t, kWaveMipLevels> &counts,
        size_t &mipCount);
    static WaveSample packedWaveSample(
        uint8_t height, const uint8_t *rgb);
    bool installAnalysis(
        std::vector<WaveSample> wave,
        double columnsPerSecond,
        const double *beatSeconds,
        const uint8_t *beatInBar,
        size_t beatCount,
        uint64_t expectedGeneration);
    static WaveSample blueWaveSample(uint8_t packed);
    static WaveSample rgbWaveSample(const uint8_t *packed);
    static WaveSample threeBandWaveSample(const uint8_t *packed);
    bool activateWaveformModeLocked();
    bool installAudioDetail(
        std::vector<AudioEnvelopeSample> detail,
        size_t count, double samplesPerSecond,
        uint64_t expectedGeneration);

    // Per-frame stages; WaveformFrame owns the captured surface references.
    bool captureWaveformFrame(
        CAMetalDisplayLinkUpdate *update, CGSize size,
        bool previewActive, bool moving, WaveformFrame &frame);
    bool prepareRedOverview(
        id<MTLCommandBuffer> commands, const WaveformFrame &frame,
        std::shared_ptr<RGBRedOverviewFrame> &redOverview);
    bool prepareWaveformAttributes(
        id<MTLCommandBuffer> commands, NSUInteger drawableWidth, WaveformFrame &frame);
    void encodeWaveformFrame(
        id<MTLCommandBuffer> commands, id<CAMetalDrawable> drawable,
        const WaveformFrame &frame, id<MTLBuffer> overlayBuffer,
        NSUInteger overlayVertexCount,
        const std::shared_ptr<RGBRedOverviewFrame> &redOverview);
    void reserveFrameTrace(
        CAMetalDisplayLinkUpdate *update, double displayCallbackTime,
        WaveformFrame &frame, FrameTraceSubmission &submission);
    void encodeFrameTrace(
        id<MTLCommandBuffer> commands, id<CAMetalDrawable> drawable,
        const FrameTraceSubmission &submission);
    void submitWaveformFrame(
        id<MTLCommandBuffer> commands, CAMetalDisplayLinkUpdate *update,
        SBPausedPresentation::Ticket pausedTicket, const WaveformFrame &frame,
        const FrameTraceSubmission &submission,
        const std::shared_ptr<RGBRedOverviewFrame> &redOverview);

    void clearError();
    void setError(int code, const char *message);

    // Main-thread view lifetime; pipelines are prepared before interaction.
    NSView *__weak parentView_ = nil;
    SBMetalView *metalView_ = nil;
    CAMetalLayer *metalLayer_ = nil;
    id<MTLDevice> device_ = nil;
    id<MTLCommandQueue> commandQueue_ = nil;
    std::array<id<MTLRenderPipelineState>, 3> surfacePipelines_{};
    id<MTLRenderPipelineState> pipeline_ = nil;
    id<MTLRenderPipelineState> rgbSurfacePipeline_ = nil;
    id<MTLRenderPipelineState> rgbResolvePipeline_ = nil;
    id<MTLComputePipelineState> attributePipeline_ = nil;
    id<MTLComputePipelineState> rgbRedOverviewPipeline_ = nil;
    std::shared_ptr<RGBRedOverviewFrame> rgbRedOverview_;
    id<MTLRenderPipelineState> gridPipeline_ = nil;
    // Display thread owns attribute cache, RGB scratch and overview-gain reuse.
    id<MTLTexture> rgbSurface_ = nil;
    id<MTLBuffer> waveAttributeBuffer_ = nil;
    // Upload workers publish complete surfaces under renderMutex_.
    id<MTLBuffer> waveBuffer_ = nil;
    id<MTLBuffer> detailBuffer_ = nil;
    id<MTLBuffer> audioDetailBuffer_ = nil;
    id<MTLBuffer> blueOverviewBuffer_ = nil;
    id<MTLBuffer> threeBandOverviewBuffer_ = nil;
    size_t blueOverviewCount_ = 0;
    size_t threeBandOverviewCount_ = 0;
    id<MTLBuffer> gridBuffer_ = nil;
    bool gridOverrideActive_ = false;
    id<MTLBuffer> cueBuffer_ = nil;
    id<MTLBuffer> hotCueBuffer_ = nil;
    uint32_t hotCueCount_ = 0;
    id<MTLBuffer> sessionCueBuffer_ = nil;
    NSUInteger waveSampleCount_ = 0;
    NSUInteger detailSampleCount_ = 0;
    NSUInteger audioDetailSampleCount_ = 0;
    NSUInteger audioDetailMipCount_ = 0;
    std::array<uint32_t, kWaveMipLevels> waveMipOffsets_{};
    std::array<uint32_t, kWaveMipLevels> waveMipCounts_{};
    size_t waveMipCount_ = 0;
    std::array<uint32_t, kWaveMipLevels> audioDetailMipOffsets_{};
    std::array<uint32_t, kWaveMipLevels> audioDetailMipCounts_{};
    std::array<uint32_t, kWaveMipLevels> audioDetailMipDivisors_{};
    uint32_t audioDetailRangeOffset_ = 0;
    uint32_t audioDetailRangeLeafCount_ = 0;
    float waveSamplesPerSecond_ = 0.0f;
    float detailSamplesPerSecond_ = 0.0f;
    float audioDetailSamplesPerSecond_ = 0.0f;
    NSUInteger gridVertexCount_ = 0;
    NSUInteger cueVertexCount_ = 0;
    NSUInteger sessionCueVertexCount_ = 0;
    NSUInteger cueMarkerCount_ = 0;
    NSUInteger waveAttributeCount_ = 0;
    int64_t waveAttributeCenter_ = 0;
    uint64_t waveAttributeRevision_ = 0;
    float waveAttributeZoom_ = 0.0f;
    float waveAttributeScale_ = 0.0f;
    float waveAttributeSamplesPerPixel_ = 0.0f;
    float waveAttributeRedHeight_ = 0.0f;
    bool threeBandActive_ = false;
    bool displayWaveformActive_ = false;
    uint32_t waveformMode_ = 3;
    std::array<DisplayWaveform, 3> displayWaveforms_{};
    std::atomic<uint64_t> waveformRevision_{1};
    std::vector<BeatPosition> beatPositions_;
    uint32_t beatCountMode_ = 0;
    std::vector<double> memoryCueSeconds_;
    // Display-thread-only storage: rebuilding the small dynamic overlay never
    // allocates on the playback frame path after the first frame.
    std::vector<GridVertex> overlayScratch_;
    std::mutex renderMutex_;
    // Display-loop lifetime and actual-presentation evidence.
    SBDisplayDelegate *displayDelegate_ = nil;
    CAMetalDisplayLink *displayLink_ = nil;
    std::thread displayThread_;
    std::atomic<bool> displayStop_{false};
    bool displayWasMoving_ = false;
    std::mutex displayRunLoopMutex_;
    CFRunLoopRef displayRunLoop_ = nullptr;
    // Presentation callbacks, unlike display-link submissions, identify
    // drawables the display really showed. Shared ownership keeps callback
    // state valid if an in-flight presentation finishes during deck teardown.
    std::shared_ptr<PresentedFrameState> presentedFrames_ =
        std::make_shared<PresentedFrameState>();
    // Guarded by presentedFrames_->mutex. A pause can pin the last moving
    // pose without rounding the decoder position to a display pixel.
    struct MovingPose {
        WaveformPresentationPose position{};
        uint64_t frame = 0;
        uint64_t seek = 0;
        uint32_t mode = 0;
        float zoom = 0;
        float scale = 0;
    };
    MovingPose scheduledPose_{};
    MovingPose heldPose_{};
    // Developer-only, explicitly bounded drawable capture. The shared state
    // is retained by in-flight Metal callbacks; no file I/O or image encoding
    // occurs on the display-link path.
    bool armTrace(std::shared_ptr<FrameTraceState> trace, uint32_t maxFrames);
    std::mutex frameTraceMutex_;
    std::shared_ptr<FrameTraceState> frameTrace_;
    std::atomic<bool> frameTraceArmed_{false};
    std::atomic<float> zoomPixelsPerSecond_{kPixelsPerSecond};

    // Audio/decode lifetime. The callback never takes commandMutex_.
    AudioUnit audioUnit_ = nullptr;
    bool outputReady_ = true;  // commandMutex_, before threads start or after successful activation
    AudioRing ring_;
    std::thread decodeThread_;
    std::atomic<bool> stopRequested_{false};
    std::atomic<bool> deviceChangeRequested_{false};
    SBDecodeWake decodeWake_;
    std::mutex commandMutex_;
    std::string pendingPath_;
    uint64_t pendingLeadFrames_ = 0;
    uint64_t pendingExpectedFrames_ = 0;
    double pendingExpectedRate_ = 0;
    std::atomic<uint64_t> sourceLeadFrames_{0};
    uint64_t pendingGeneration_ = 0;
    bool pathPending_ = false;

    // Atomic handoff between commands, decoder and realtime callback.
    std::atomic<bool> loaded_{false};
    SBPlaybackState playback_;
    std::atomic<bool> decoderEnded_{false};
    std::atomic<bool> decoderComplete_{false};
    std::atomic<uint64_t> decodedGeneration_{0};
    std::atomic<uint32_t> renderCallbacks_{0};
    std::atomic<uint64_t> generation_{0};
    const std::shared_ptr<SBPausedPresentation> pausedPresentation_ =
        std::make_shared<SBPausedPresentation>();
    std::atomic<uint64_t> renderGeneration_{0};
    std::atomic<uint64_t> positionFrames_{0};
    std::atomic<uint64_t> durationFrames_{0};
    std::atomic<double> sampleRate_{44100.0};
    std::atomic<uint64_t> underruns_{0};
    std::atomic<uint64_t> requestedSeek_{0};
    std::atomic<uint64_t> seekSerial_{0};
    std::atomic<uint64_t> decodedSeekSerial_{0};
    // Audio publishes a sequence-locked clock; display prediction only reads it.
    // Only a timestamp published by this exact playback command can drive motion.
    std::atomic<SBPlaybackState::Snapshot> visualClockPlayback_{0};
    std::atomic<uint64_t> visualStartFrame_{0};
    std::atomic<uint64_t> visualClockSequence_{0};
    std::atomic<uint64_t> visualAnchorHostTime_{0};
    std::atomic<double> visualAnchorFrame_{0.0};
    std::atomic<double> visualBaseRate_{44100.0};
    std::atomic<double> visualEffectiveRate_{44100.0};
    std::atomic<uint64_t> visualLastHostTime_{0};
    std::atomic<uint64_t> visualLastSourceFrame_{0};

    SBGainEnvelope gainEnvelope_;

    std::atomic<bool> previewActive_{false};
    std::atomic<uint32_t> waveformUpdateDepth_{0};
    std::atomic<uint64_t> previewFrame_{0};

    std::mutex errorMutex_;
    int errorCode_ = 0;
    std::string errorMessage_;
};
