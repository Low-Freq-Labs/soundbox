#include "Deck.h"
#import <pthread/qos.h>
#include <algorithm>
#include <cmath>
#include <limits>
#include "../WaveformShader.h"
#include "WaveformFrame.h"

@implementation SBMetalView
- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        _deckLayer = [CAMetalLayer layer];
        _deckLayer.opaque = YES;
        self.layer = _deckLayer;
        self.wantsLayer = YES;
        self.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    }
    return self;
}
- (BOOL)isFlipped { return YES; }
- (NSView *)hitTest:(NSPoint)point {
    (void)point;
    return nil;
}
- (void)layout {
    [super layout];
    [self syncDrawableGeometry];
}
- (void)syncDrawableGeometry {
    CGFloat scale = self.window.backingScaleFactor;
    if (scale <= 0) scale = 2.0;
    const NSSize backing = [self convertSizeToBacking:self.bounds.size];
    const CGSize drawable = CGSizeMake(backing.width, backing.height);
    self.deckLayer.contentsScale = scale;
    if (!CGSizeEqualToSize(self.deckLayer.drawableSize, drawable)) {
        self.deckLayer.drawableSize = drawable;
    }
}
@end


void SBDeck::requestDisplay() {
    pausedPresentation_->request();
    CFRunLoopRef runLoop = nullptr;
    {
        std::lock_guard<std::mutex> lock(displayRunLoopMutex_);
        runLoop = displayRunLoop_;
        if (runLoop) {
            CFRetain(runLoop);
        }
    }
    if (!runLoop) {
        return;
    }
    CFRunLoopPerformBlock(runLoop, kCFRunLoopCommonModes, ^{
        if (!displayStop_.load(std::memory_order_acquire)
                && displayLink_) {
            displayLink_.paused = NO;
        }
    });
    CFRunLoopWakeUp(runLoop);
    CFRelease(runLoop);
}

void SBDeck::syncViewGeometry() {
    auto sync = ^{
        if (!parentView_ || !metalView_) {
            return;
        }
        const NSRect frame = parentView_.bounds;
        if (!NSEqualRects(metalView_.frame, frame)) {
            metalView_.frame = frame;
        }
        // Qt has already committed the host NSView's new bounds when its
        // Resize event is delivered. Updating the child frame and backing
        // drawable here avoids one AppKit layout/display-link turn at the
        // old size during maximize and live resize.
        [metalView_ layoutSubtreeIfNeeded];
        [metalView_ syncDrawableGeometry];
    };
    if (NSThread.isMainThread) {
        sync();
    } else {
        dispatch_sync(dispatch_get_main_queue(), sync);
    }
    requestDisplay();
}

int SBDeck::viewGeometry(
        double *parentWidth,
        double *viewWidth,
        double *drawableWidth) {
    if (!parentWidth || !viewWidth || !drawableWidth) {
        return 0;
    }
    __block double parent = 0.0;
    __block double view = 0.0;
    __block double drawable = 0.0;
    auto read = ^{
        if (parentView_ && metalView_ && metalLayer_) {
            parent = parentView_.bounds.size.width;
            view = metalView_.frame.size.width;
            drawable = metalLayer_.drawableSize.width;
        }
    };
    if (NSThread.isMainThread) {
        read();
    } else {
        dispatch_sync(dispatch_get_main_queue(), read);
    }
    *parentWidth = parent;
    *viewWidth = view;
    *drawableWidth = drawable;
    return parent > 0.0 && view > 0.0 && drawable > 0.0;
}

void SBDeck::setUniformPosition(
        Uniforms &uniforms, double exactFrame, double rate) {
    const double currentSeconds = exactFrame / rate;
    const double currentMillis = currentSeconds * 1000.0;
    const double currentMillisWhole = std::floor(
        std::max(0.0, currentMillis));
    uniforms.currentSeconds = static_cast<float>(currentSeconds);
    uniforms.currentMillis = static_cast<uint32_t>(std::min(
        currentMillisWhole,
        static_cast<double>(std::numeric_limits<uint32_t>::max())));
    uniforms.currentMillisPhase = static_cast<float>(
        currentMillis - currentMillisWhole);

    const double wavePosition =
        exactFrame
        * static_cast<double>(uniforms.samplesPerSecond)
        / rate;
    const double waveWhole = std::floor(std::max(0.0, wavePosition));
    uniforms.waveCurrentIndex = static_cast<uint32_t>(std::min(
        waveWhole,
        static_cast<double>(std::numeric_limits<uint32_t>::max())));
    uniforms.waveCurrentPhase = static_cast<float>(
        wavePosition - waveWhole);

    // Legacy caches were reduced on the trimmed decoder clock. Compact
    // supplements already include the validated source lead-in.
    const double detailFrame = exactFrame
        - (uniforms.audioDetailSamplesPerSecond > 1000.5
           ? static_cast<double>(sourceLeadFrames_.load()) : 0.0);
    const double detailPosition =
        detailFrame
        * static_cast<double>(uniforms.audioDetailSamplesPerSecond)
        / rate;
    const double detailWhole = std::floor(
        std::max(0.0, detailPosition));
    uniforms.audioDetailCurrentIndex = static_cast<uint32_t>(std::min(
        detailWhole,
        static_cast<double>(std::numeric_limits<uint32_t>::max())));
    uniforms.audioDetailCurrentPhase = static_cast<float>(
        detailPosition - detailWhole);
}

void SBDeck::draw(CAMetalDisplayLinkUpdate *update) {
    const CFTimeInterval displayCallbackTime = CACurrentMediaTime();
    const auto playback = playback_.snapshot();
    const bool previewActive = previewActive_.load(std::memory_order_acquire);
    const bool moving = !previewActive && (playback & SBPlaybackState::Playing);
    if (displayWasMoving_ && !moving) {
        pausedPresentation_->request();
    }
    displayWasMoving_ = moving;
    const bool continuous = (playback & SBPlaybackState::Requested) || previewActive;
    const auto pausedDecision = pausedPresentation_->beginDraw(
        continuous, displayCallbackTime);
    if (pausedDecision.action == SBPausedPresentation::Action::Pause) {
        displayLink_.paused = YES;
        return;
    }
    if (pausedDecision.action
            == SBPausedPresentation::Action::AwaitPresentation) {
        return;
    }
    // During a playing seek the new target can precede its first audio
    // buffer. Keep the display link awake, without submitting a guessed pose.
    if (!previewActive && (playback & SBPlaybackState::Requested)
            && (!moving || visualClockPlayback_.load(std::memory_order_acquire) != playback)) {
        return;
    }
    if (!pipeline_ || !rgbResolvePipeline_ || !attributePipeline_ || !update.drawable) {
        postponePausedDisplay(pausedDecision.ticket, displayCallbackTime);
        return;
    }
    // Overview and ultra buffers become one visible waveform. A paused
    // deck can sleep while their group is incomplete; the group's final
    // end wakes its completed surface immediately, bypassing backoff.
    if (waveformUpdateDepth_.load(std::memory_order_acquire) > 0) {
        postponePausedDisplay(pausedDecision.ticket, displayCallbackTime);
        return;
    }
    const CGSize size = metalLayer_.bounds.size;
    if (size.width <= 1 || size.height <= 1) {
        postponePausedDisplay(pausedDecision.ticket, displayCallbackTime);
        return;
    }
    id<MTLCommandBuffer> commands = [commandQueue_ commandBuffer];

    WaveformFrame frame;
    if (!captureWaveformFrame(update, size, previewActive, moving, frame)) {
        postponePausedDisplay(pausedDecision.ticket, displayCallbackTime);
        return;
    }
    NSUInteger overlayVertexCount = 0;
    id<MTLBuffer> overlayBuffer = prepareOverlayBuffer(
        frame.uniforms, frame.hasCurrentBeat ? &frame.currentBeat : nullptr,
        overlayVertexCount);
    if (!overlayBuffer) {
        setError(-43, "Metal overlay vertex allocation failed");
        postponePausedDisplay(pausedDecision.ticket, displayCallbackTime);
        return;
    }
    std::shared_ptr<RGBRedOverviewFrame> redOverview;
    if (!prepareRedOverview(commands, frame, redOverview)) {
        postponePausedDisplay(pausedDecision.ticket, displayCallbackTime);
        return;
    }
    // A failed preparation cannot own the next hold position or a trace slot.
    if (!prepareWaveformAttributes(commands, update.drawable.texture.width, frame)) {
        postponePausedDisplay(pausedDecision.ticket, displayCallbackTime);
        return;
    }
    // Pair with beginPreviewHold. If the hand took ownership during
    // capture, the old moving frame must never follow the frozen pose.
    bool scheduled = false;
    {
        std::lock_guard<std::mutex> lock(presentedFrames_->mutex);
        if (presentedFrames_->generation == frame.submittedGeneration
                && frame.submittedSeek == seekSerial_.load(std::memory_order_acquire)
                && previewActive_.load(std::memory_order_acquire) == previewActive
                && (previewActive || playback_.snapshot() == playback)) {
            presentedFrames_->scheduledTarget = update.targetPresentationTimestamp;
            presentedFrames_->scheduledFrame = frame.submittedFrame;
            presentedFrames_->scheduledSeek = frame.submittedSeek;
            const Uniforms &u = frame.uniforms;
            if (moving && (u.waveformMode == 1u || u.waveformMode == 2u)) {
                scheduledPose_ = {frame.presentation, frame.submittedFrame, frame.submittedSeek,
                                  u.waveformMode, u.pixelsPerSecond, frame.drawableScale};
            } else {
                scheduledPose_ = {};
            }
            scheduled = true;
        }
    }
    if (!scheduled) {
        // Discarding commands also discards any attribute writes they encoded.
        waveAttributeRevision_ = 0;
        postponePausedDisplay(pausedDecision.ticket, displayCallbackTime);
        return;
    }
    FrameTraceSubmission trace;
    reserveFrameTrace(update, displayCallbackTime, frame, trace);
    encodeWaveformFrame(commands, update.drawable, frame,
        overlayBuffer, overlayVertexCount, redOverview);
    encodeFrameTrace(commands, update.drawable, trace);
    submitWaveformFrame(commands, update, pausedDecision.ticket, frame, trace, redOverview);
}


void SBDeck::postponePausedDisplay(
        SBPausedPresentation::Ticket ticket, double now) {
    pausedPresentation_->unavailable(ticket, now);
    if (!ticket.continuous) {
        displayLink_.paused = YES;
    }
}

void SBDeck::createMetalView() {
    auto create = ^{
        metalView_ = [[SBMetalView alloc] initWithFrame:parentView_.bounds];
        metalLayer_ = metalView_.deckLayer;
        // Rekordbox's captured waveform anchors use the display's P3
        // primaries directly (red 255/0/0, high blue 127/162/255).
        // Without an explicit layer color space, macOS treated these as
        // sRGB and converted them to 234/51/35 and 134/162/248 on the
        // built-in P3 panel. Keep the sRGB transfer attachment for linear
        // coverage blending, but declare the authored output primaries.
        metalLayer_.pixelFormat = MTLPixelFormatBGRA8Unorm_sRGB;
        CGColorSpaceRef displayP3 =
            CGColorSpaceCreateWithName(kCGColorSpaceDisplayP3);
        metalLayer_.colorspace = displayP3;
        CGColorSpaceRelease(displayP3);
        metalLayer_.framebufferOnly = YES;
        metalLayer_.maximumDrawableCount = 3;
        [parentView_ addSubview:metalView_ positioned:NSWindowAbove relativeTo:nil];
        [metalView_ layoutSubtreeIfNeeded];
        device_ = MTLCreateSystemDefaultDevice();
        metalLayer_.device = device_;
        commandQueue_ = [device_ newCommandQueue];
        buildPipelines();
    };
    if (NSThread.isMainThread) {
        create();
    } else {
        dispatch_sync(dispatch_get_main_queue(), create);
    }
}

void SBDeck::removeMetalView() {
    auto remove = ^{
        [metalView_ removeFromSuperview];
        metalView_ = nil;
        metalLayer_ = nil;
    };
    if (NSThread.isMainThread) {
        remove();
    } else {
        dispatch_sync(dispatch_get_main_queue(), remove);
    }
}

void SBDeck::buildPipelines() {
    static NSString *source = soundboxWaveformShaderSource();
    NSError *error = nil;
    id<MTLLibrary> library = [device_ newLibraryWithSource:source
                                                  options:nil
                                                    error:&error];
    if (!library) {
        const char *message = error.localizedDescription.UTF8String;
        setError(-41, message ? message : "Metal shader failed");
        return;
    }
    MTLRenderPipelineDescriptor *wave = [MTLRenderPipelineDescriptor new];
    wave.vertexFunction =
        [library newFunctionWithName:@"wave_surface_vertex"];
    wave.colorAttachments[0].pixelFormat = metalLayer_.pixelFormat;
    wave.colorAttachments[0].blendingEnabled = NO;
    auto buildSurface = [&](MTLFunctionConstantValues *values)
            -> id<MTLRenderPipelineState> {
        wave.fragmentFunction = [library
            newFunctionWithName:@"wave_surface_fragment"
            constantValues:values error:&error];
        if (!wave.fragmentFunction) {
            return nil;
        }
        return [device_ newRenderPipelineStateWithDescriptor:wave error:&error];
    };
    pipeline_ = buildSurface([MTLFunctionConstantValues new]);
    MTLRenderPipelineDescriptor *resolve = [wave copy];
    resolve.fragmentFunction = [library newFunctionWithName:@"rgb_resolve_fragment"];
    if (resolve.fragmentFunction) {
        rgbResolvePipeline_ = [device_ newRenderPipelineStateWithDescriptor:resolve error:&error];
    }
    if (!rgbResolvePipeline_) {
        const char *message = error.localizedDescription.UTF8String;
        setError(-42, message ? message : "Metal RGB resolve pipeline failed");
        pipeline_ = nil;
        return;
    }
    // Remove inactive 3BAND work while retaining the uniform-driven RGB
    // arithmetic. Fixing both selectors can change pixel rounding.
    MTLFunctionConstantValues *rgb = [MTLFunctionConstantValues new];
    const uint32_t inactive = 0;
    [rgb setConstantValue:&inactive type:MTLDataTypeUInt atIndex:1];
    rgbSurfacePipeline_ = buildSurface(rgb);
    if (!rgbSurfacePipeline_) {
        const char *message = error.localizedDescription.UTF8String;
        setError(-42, message ? message : "Metal RGB surface pipeline failed");
        pipeline_ = nil;
        return;
    }
    // Legacy and independent 3BAND draws specialize both selectors eagerly.
    const uint32_t modes[] = {0u, 0u, 3u};
    const uint32_t bands[] = {0u, 1u, 1u};
    for (size_t index = 0; index < surfacePipelines_.size(); ++index) {
        MTLFunctionConstantValues *values = [MTLFunctionConstantValues new];
        [values setConstantValue:&modes[index] type:MTLDataTypeUInt atIndex:0];
        [values setConstantValue:&bands[index] type:MTLDataTypeUInt atIndex:1];
        surfacePipelines_[index] = buildSurface(values);
        if (!surfacePipelines_[index]) {
            const char *message = error.localizedDescription.UTF8String;
            setError(-42, message ? message : "Metal surface pipeline failed");
            pipeline_ = nil;
            return;
        }
    }
    id<MTLFunction> attributeFunction =
        [library newFunctionWithName:@"wave_attribute_kernel"];
    attributePipeline_ = [device_
        newComputePipelineStateWithFunction:attributeFunction
        error:&error];
    id<MTLFunction> redOverviewFunction =
        [library newFunctionWithName:@"rgb_red_overview_gain_kernel"];
    rgbRedOverviewPipeline_ = [device_
        newComputePipelineStateWithFunction:redOverviewFunction error:&error];

    MTLRenderPipelineDescriptor *grid = [wave copy];
    grid.vertexFunction = [library newFunctionWithName:@"grid_vertex"];
    grid.fragmentFunction = [library newFunctionWithName:@"deck_fragment"];
    grid.colorAttachments[0].blendingEnabled = YES;
    grid.colorAttachments[0].sourceRGBBlendFactor =
        MTLBlendFactorSourceAlpha;
    grid.colorAttachments[0].destinationRGBBlendFactor =
        MTLBlendFactorOneMinusSourceAlpha;
    gridPipeline_ = [device_ newRenderPipelineStateWithDescriptor:grid error:&error];
    if (!pipeline_ || !attributePipeline_ || !gridPipeline_ || !rgbRedOverviewPipeline_) {
        const char *message = error.localizedDescription.UTF8String;
        setError(-42, message ? message : "Metal pipeline failed");
    }
}

void SBDeck::startDisplayThread() {
    displayDelegate_ = [SBDisplayDelegate new];
    displayDelegate_.deck = this;
    displayThread_ = std::thread([this] {
        pthread_set_qos_class_self_np(
            QOS_CLASS_USER_INTERACTIVE, 0);
        @autoreleasepool {
            CAMetalDisplayLink *link =
                [[CAMetalDisplayLink alloc] initWithMetalLayer:metalLayer_];
            displayLink_ = link;
            {
                std::lock_guard<std::mutex> lock(displayRunLoopMutex_);
                displayRunLoop_ = CFRunLoopGetCurrent();
                CFRetain(displayRunLoop_);
            }
            link.delegate = displayDelegate_;
            // Follow the active display's negotiated cadence (including
            // ProMotion and a move between screens). Core Animation owns
            // that policy; pinning 120 Hz produced uneven delivery on
            // fixed-60 Hz and dynamically throttled displays.
            // Latency one bounds an interactive grab to at most the one
            // drawable already committed. Latency two allowed a visible
            // multi-frame run-on before a hold could take ownership.
            link.preferredFrameLatency = 1.0f;
            link.preferredFrameRateRange =
                CAFrameRateRangeMake(60.0, 120.0, 120.0);
            NSRunLoop *runLoop = NSRunLoop.currentRunLoop;
            [link addToRunLoop:runLoop forMode:NSRunLoopCommonModes];
            while (!displayStop_.load(std::memory_order_acquire)) {
                @autoreleasepool {
                    [runLoop runMode:NSDefaultRunLoopMode
                         beforeDate:[NSDate dateWithTimeIntervalSinceNow:0.05]];
                    if (pausedPresentation_->retryDue(CACurrentMediaTime())) {
                        link.paused = NO;
                    }
                }
            }
            [link invalidate];
            displayLink_ = nil;
            {
                std::lock_guard<std::mutex> lock(displayRunLoopMutex_);
                CFRunLoopRef runLoop = displayRunLoop_;
                displayRunLoop_ = nullptr;
                if (runLoop) {
                    CFRelease(runLoop);
                }
            }
        }
    });
}

void SBDeck::stopDisplayThread() {
    displayStop_.store(true, std::memory_order_release);
    requestDisplay();
    if (displayThread_.joinable()) {
        displayThread_.join();
    }
    displayDelegate_.deck = nullptr;
    displayDelegate_ = nil;
}

@implementation SBDisplayDelegate
- (void)metalDisplayLink:(CAMetalDisplayLink *)link
             needsUpdate:(CAMetalDisplayLinkUpdate *)update {
    (void)link;
    if (self.deck) {
        self.deck->draw(update);
    }
}
@end


void SBDeck::submitWaveformFrame(
        id<MTLCommandBuffer> commands, CAMetalDisplayLinkUpdate *update,
        SBPausedPresentation::Ticket pausedTicket, const WaveformFrame &frame,
        const FrameTraceSubmission &submission,
        const std::shared_ptr<RGBRedOverviewFrame> &redOverview) {
    const uint64_t submittedGeneration = frame.submittedGeneration;
    const uint64_t submittedFrame = frame.submittedFrame;
    const uint64_t submittedSeek = frame.submittedSeek;
    const auto frameTrace = submission.state;
    const auto frameTraceIndex = submission.index;
    // CAMetalDisplayLink already owns the presentation schedule for this
    // drawable; an explicit presentAtTime is invalid in this mode.
    const std::shared_ptr<PresentedFrameState> presented =
        presentedFrames_;
    const CFTimeInterval submittedTarget =
        update.targetPresentationTimestamp;
    const std::shared_ptr<SBPausedPresentation> pausedPresentation =
        pausedPresentation_;
    const bool ownsPausedRequest =
        pausedTicket.generation == submittedGeneration;
    if (ownsPausedRequest) {
        pausedPresentation->submitted(
            pausedTicket, CACurrentMediaTime(), submittedTarget);
    }
    [update.drawable addPresentedHandler:^(id<MTLDrawable> drawable) {
        const CFTimeInterval actualTime = drawable.presentedTime;
        if (ownsPausedRequest) {
            pausedPresentation->presented(
                pausedTicket, actualTime, CACurrentMediaTime());
        }
        if (frameTraceIndex != std::numeric_limits<uint32_t>::max()) {
            std::lock_guard<std::mutex> lock(frameTrace->mutex);
            FrameTraceRecord &completed =
                frameTrace->records[frameTraceIndex];
            if (!completed.presentationCompleted) {
                completed.presentedCallbackTime = CACurrentMediaTime();
                completed.actualPresentedTime = actualTime;
                completed.presentationCompleted = true;
                ++frameTrace->presentationCompletedFrames;
                frameTrace->completed.notify_all();
            }
        }
        // Zero-time dropped drawables, stale generations and older
        // presentations are rejected by the shared accumulator. Admission,
        // latest-frame evidence and every diagnostic counter publish together.
        presented->recordPresentation(submittedGeneration, submittedFrame,
                                       actualTime, submittedTarget, submittedSeek);
    }];
    [commands presentDrawable:update.drawable];
    if (submission.valid() && !frameTrace->pixels) {
        std::lock_guard<std::mutex> lock(frameTrace->mutex);
        frameTrace->records[frameTraceIndex].commitTime = CACurrentMediaTime();
    }
    [commands commit];
    if (redOverview && !redOverview->committed) {
        redOverview->committed = true;
        rgbRedOverview_ = redOverview;
    }
    // A paused drawable must remain scheduled until its actual
    // presentation is acknowledged. The next display callback retires
    // the link after acknowledgement; dropped drawables retry boundedly.
}

