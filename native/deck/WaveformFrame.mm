#include "Deck.h"
#include <algorithm>
#include <cmath>
#include <limits>
#include "WaveformFrame.h"

bool SBDeck::captureWaveformFrame(
        CAMetalDisplayLinkUpdate *update, CGSize size,
        bool previewActive, bool moving, WaveformFrame &frame) {
    frame.submittedSeek = seekSerial_.load(std::memory_order_acquire);
    frame.exactFrame = previewActive
        ? static_cast<double>(
            previewFrame_.load(std::memory_order_acquire))
        : predictedFrame(update.targetPresentationTimestamp);
    frame.submittedGeneration =
        renderGeneration_.load(std::memory_order_acquire);
    frame.rate = std::max(1.0, sampleRate_.load(std::memory_order_acquire));
    frame.submittedFrame = static_cast<uint64_t>(
        std::llround(std::max(0.0, frame.exactFrame)));
    frame.drawableScale = static_cast<float>(
        update.drawable.texture.width / std::max(1.0, size.width));
    Uniforms &uniforms = frame.uniforms;
    MovingPose held;
    if (!moving) {
        std::lock_guard<std::mutex> lock(presentedFrames_->mutex);
        held = heldPose_;
    }
    frame.presentation = {frame.exactFrame, 0.0};
    uniforms.pixelsPerSecond =
        zoomPixelsPerSecond_.load(std::memory_order_acquire);
    uniforms.widthPoints = static_cast<float>(size.width);
    uniforms.heightPoints = static_cast<float>(size.height);
    uniforms.drawableScale = frame.drawableScale;
    uniforms.durationSeconds = static_cast<float>(
        durationFrames_.load(std::memory_order_acquire) / frame.rate);
    {
        std::lock_guard<std::mutex> lock(renderMutex_);
        // A grouped upload can begin after the early draw-admission check
        // and install its overview before we acquire this mutex. Do not
        // snapshot that intermediate surface; endWaveformUpdate wakes the
        // completed group, and the skipped frame still owes a repaint.
        if (waveformUpdateDepth_.load(std::memory_order_acquire) > 0) {
            return false;
        }
        // The attribute-cache revision belongs to these exact buffers.
        // Loading it after unlocking can pair an older complete surface
        // with a newer upload's revision and retain the older silhouette.
        frame.waveformRevision = waveformRevision_.load(std::memory_order_acquire);
        // Cue overlays can use the complete resident waveform's timeline
        // before the decoder publishes its authoritative duration. This
        // count is the base stream, not the summed mip-pyramid allocation;
        // keep this fallback local to drawing, never transport/readiness.
        if (uniforms.durationSeconds <= 0.0f && waveBuffer_
                && waveSampleCount_ && waveSamplesPerSecond_ > 0.0f
                && std::isfinite(waveSamplesPerSecond_)) {
            const double waveformSeconds =
                static_cast<double>(waveSampleCount_) / waveSamplesPerSecond_;
            if (std::isfinite(waveformSeconds)
                    && waveformSeconds <= std::numeric_limits<float>::max()) {
                uniforms.durationSeconds = static_cast<float>(waveformSeconds);
            }
        }
        uniforms.samplesPerSecond = waveSamplesPerSecond_;
        uniforms.sampleCount = static_cast<uint32_t>(
            std::min<NSUInteger>(
                waveSampleCount_, std::numeric_limits<uint32_t>::max()));
        uniforms.waveMipCount = static_cast<uint32_t>(waveMipCount_);
        std::copy(
            waveMipOffsets_.begin(),
            waveMipOffsets_.end(),
            uniforms.waveMipOffsets);
        std::copy(
            waveMipCounts_.begin(),
            waveMipCounts_.end(),
            uniforms.waveMipCounts);
        uniforms.drawableWidthPixels = static_cast<uint32_t>(
            std::min<NSUInteger>(
                update.drawable.texture.width,
                std::numeric_limits<uint32_t>::max()));
        uniforms.detailSamplesPerSecond = detailSamplesPerSecond_;
        uniforms.detailSampleCount = static_cast<uint32_t>(
            std::min<NSUInteger>(
                detailSampleCount_,
                std::numeric_limits<uint32_t>::max()));
        uniforms.audioDetailSamplesPerSecond =
            audioDetailSamplesPerSecond_;
        uniforms.audioDetailSampleCount = static_cast<uint32_t>(
            std::min<NSUInteger>(
                audioDetailSampleCount_,
                std::numeric_limits<uint32_t>::max()));
        uniforms.audioDetailMipCount = static_cast<uint32_t>(
            audioDetailMipCount_);
        std::copy(
            audioDetailMipOffsets_.begin(),
            audioDetailMipOffsets_.end(),
            uniforms.audioDetailMipOffsets);
        std::copy(
            audioDetailMipCounts_.begin(),
            audioDetailMipCounts_.end(),
            uniforms.audioDetailMipCounts);
        std::copy(
            audioDetailMipDivisors_.begin(),
            audioDetailMipDivisors_.end(),
            uniforms.audioDetailMipDivisors);
        uniforms.threeBandActive = threeBandActive_ ? 1u : 0u;
        uniforms.waveformMode =
            displayWaveformActive_ ? waveformMode_ : 0u;
        if (held.mode && held.mode == uniforms.waveformMode
                && held.seek == frame.submittedSeek && held.frame == frame.submittedFrame
                && held.zoom == uniforms.pixelsPerSecond && held.scale == frame.drawableScale) {
            frame.presentation = held.position;
        } else {
            frame.presentation = waveformPresentationPose(uniforms.waveformMode, moving,
                uniforms.pixelsPerSecond, frame.drawableScale, frame.exactFrame, frame.rate,
                kWaveAttributeSmoothSamplesPerPixel);
        }
        frame.waveBuffer = waveBuffer_;
        if (displayWaveformActive_) {
            frame.geometryWaveform = displayWaveforms_[1];
            frame.geometryBuffer = frame.geometryWaveform.buffer;
        }
        frame.audioDetailBuffer = audioDetailBuffer_;
        frame.blueOverviewBuffer = blueOverviewBuffer_;
        frame.threeBandOverviewBuffer = threeBandOverviewBuffer_;
        uniforms.blueOverviewCount = static_cast<uint32_t>(blueOverviewCount_);
        uniforms.threeBandOverviewCount = static_cast<uint32_t>(threeBandOverviewCount_);
        uniforms.audioDetailRangeOffset = audioDetailRangeOffset_;
        uniforms.audioDetailRangeLeafCount = audioDetailRangeLeafCount_;
        frame.gridBuffer = gridBuffer_;
        frame.sessionCueBuffer = sessionCueBuffer_;
        frame.cueBuffer = cueBuffer_;
        frame.hotCueBuffer = hotCueBuffer_;
        uniforms.hotCueCount = hotCueCount_;
        frame.gridVertexCount = gridVertexCount_;
        uniforms.beatGridCount = static_cast<uint32_t>(
            frame.gridVertexCount / kBeatGridVerticesPerBeat);
        frame.sessionCueVertexCount = sessionCueVertexCount_;
        frame.cueVertexCount = cueVertexCount_;
        frame.hasCurrentBeat = rulerPosition(frame.presentation.frame / frame.rate, frame.currentBeat);
    }
    setUniformPosition(uniforms, frame.presentation.frame, frame.rate);
    if (uniforms.waveformMode == 2u && frame.waveBuffer && uniforms.sampleCount) {
        // Both passes run in order on one command queue. A resize replaces the
        // texture; already encoded frames retain their original allocation.
        id<MTLTexture> target = update.drawable.texture;
        if (!rgbSurface_ || rgbSurface_.width != target.width || rgbSurface_.height != target.height) {
            MTLTextureDescriptor *descriptor = [MTLTextureDescriptor
                texture2DDescriptorWithPixelFormat:target.pixelFormat
                width:target.width height:target.height mipmapped:NO];
            descriptor.storageMode = MTLStorageModePrivate;
            descriptor.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
            rgbSurface_ = [device_ newTextureWithDescriptor:descriptor];
            if (!rgbSurface_) {
                setError(-43, "Metal RGB surface allocation failed");
                return false;
            }
        }
        frame.rgbSurface = rgbSurface_;
    }
    return true;
}

bool SBDeck::prepareRedOverview(
        id<MTLCommandBuffer> commands, const WaveformFrame &frame,
        std::shared_ptr<RGBRedOverviewFrame> &redOverview) {
    const Uniforms &uniforms = frame.uniforms;
    const bool redOverviewRequired = uniforms.waveformMode == 2u && frame.waveBuffer && uniforms.sampleCount;
    if (redOverviewRequired) {
        RGBRedOverviewKey key;
        key.generation = frame.submittedGeneration;
        key.wave = frame.waveBuffer;
        key.detail = frame.audioDetailBuffer;
        key.uniforms = rgbRedOverviewUniforms(uniforms);
        if (rgbRedOverviewReusable(rgbRedOverview_, key)) {
            redOverview = rgbRedOverview_;
        } else {
            // One immutable float per actual overview backing column. Never
            // mutate an earlier buffer still referenced by queued frames.
            auto prepared = std::make_shared<RGBRedOverviewFrame>();
            prepared->key = key;
            const uint32_t width = uniforms.drawableWidthPixels;
            if (width && width <= 16384u) {
                prepared->gains = [device_ newBufferWithLength:width * sizeof(float)
                    options:MTLResourceStorageModePrivate];
            }
            id<MTLComputeCommandEncoder> redCompute = prepared->gains && rgbRedOverviewPipeline_
                ? [commands computeCommandEncoder] : nil;
            if (!redCompute || !rgbRedOverviewPipeline_) {
                setError(-49, "Metal RGB red overview preparation unavailable");
                return false;
            }
            [redCompute setComputePipelineState:rgbRedOverviewPipeline_];
            [redCompute setBuffer:frame.waveBuffer offset:0 atIndex:0];
            [redCompute setBytes:&key.uniforms length:sizeof(key.uniforms) atIndex:1];
            [redCompute setBuffer:prepared->gains offset:0 atIndex:9];
            const NSUInteger threads = std::min<NSUInteger>(256,
                rgbRedOverviewPipeline_.maxTotalThreadsPerThreadgroup);
            [redCompute dispatchThreads:MTLSizeMake(width, 1, 1)
                threadsPerThreadgroup:MTLSizeMake(threads, 1, 1)];
            [redCompute endEncoding];
            [commands addCompletedHandler:^(id<MTLCommandBuffer> command) {
                prepared->gpuStatus.store(command.status == MTLCommandBufferStatusCompleted
                    ? 1 : -1, std::memory_order_release);
            }];
            redOverview = prepared;
        }
    }
    return true;
}

bool SBDeck::prepareWaveformAttributes(
        id<MTLCommandBuffer> commands, NSUInteger drawableWidth, WaveformFrame &frame) {
    Uniforms &uniforms = frame.uniforms;
    // Cache signed bounds and premultiplied palette attributes on a fixed
    // song lattice with four samples per physical pixel. The fragment
    // integrates their complete pixel footprint, never cached RGBA/alpha.
    // Presentation chooses the moving or paused pose separately; cache
    // ownership and canonical clock blocks always follow the exact clock.
    const float attributeSamplesPerPixel =
        kWaveAttributeSmoothSamplesPerPixel;
    const NSUInteger visibleAttributeSamples =
        drawableWidth
        * static_cast<NSUInteger>(attributeSamplesPerPixel);
    // Both the center and left edge must lie on canonical clock blocks.
    const NSUInteger attributeAlignment = 2 * kWaveAttributeClockBlock;
    const NSUInteger desiredAttributeCount =
        ((visibleAttributeSamples
            + kWaveAttributeMarginPixels
                * static_cast<NSUInteger>(attributeSamplesPerPixel)
            + attributeAlignment - 1)
            / attributeAlignment) * attributeAlignment;
    if (!waveAttributeBuffer_
            || waveAttributeCount_ != desiredAttributeCount) {
        waveAttributeBuffer_ = [device_
            newBufferWithLength:
                desiredAttributeCount * sizeof(float) * 12
            options:MTLResourceStorageModePrivate];
        waveAttributeCount_ = waveAttributeBuffer_
            ? desiredAttributeCount : 0;
        waveAttributeRevision_ = 0;
    }
    const double exactAttributeCenter =
        frame.exactFrame / frame.rate
        * static_cast<double>(uniforms.pixelsPerSecond)
        * static_cast<double>(frame.drawableScale)
        * static_cast<double>(attributeSamplesPerPixel);
    const double availableMargin = waveAttributeCount_
        > visibleAttributeSamples
        ? static_cast<double>(
            waveAttributeCount_ - visibleAttributeSamples) * 0.5
        : 0.0;
    const bool attributeNeedsPrint =
        waveAttributeBuffer_
        && frame.waveBuffer
        && uniforms.sampleCount
        && (waveAttributeRevision_ != frame.waveformRevision
            || !rgbRedMainHeightMatches(uniforms, waveAttributeRedHeight_)
            || waveAttributeZoom_ != uniforms.pixelsPerSecond
            || waveAttributeScale_ != frame.drawableScale
            || waveAttributeSamplesPerPixel_
                != attributeSamplesPerPixel
            || std::abs(
                exactAttributeCenter
                - static_cast<double>(waveAttributeCenter_))
                > availableMargin * 0.5);
    if (attributeNeedsPrint) {
        // Every overlap uses the same canonical 128-attribute clock blocks.
        // Recomputing a held source cell from different floating-point
        // tile origins can select opposite sides of an exact cell boundary.
        const int64_t nextAttributeCenter = static_cast<int64_t>(
            std::floor(exactAttributeCenter / kWaveAttributeClockBlock))
            * static_cast<int64_t>(kWaveAttributeClockBlock);
        Uniforms attributeUniforms = uniforms;
        attributeUniforms.waveAttributeCount =
            static_cast<uint32_t>(std::min<NSUInteger>(
                waveAttributeCount_,
                std::numeric_limits<uint32_t>::max()));
        attributeUniforms.waveAttributeSamplesPerPixel =
            attributeSamplesPerPixel;
        std::vector<WaveAttributeClock> clocks(
            (waveAttributeCount_ + kWaveAttributeClockBlock - 1)
                / kWaveAttributeClockBlock);
        const int64_t firstAttribute = nextAttributeCenter
            - static_cast<int64_t>(waveAttributeCount_ / 2);
        const double attributesPerSecond =
            static_cast<double>(uniforms.pixelsPerSecond)
            * frame.drawableScale * attributeSamplesPerPixel;
        for (size_t block = 0; block < clocks.size(); ++block) {
            const int64_t songAttribute = firstAttribute
                + static_cast<int64_t>(block * kWaveAttributeClockBlock);
            Uniforms clockUniforms = uniforms;
            setUniformPosition(clockUniforms,
                static_cast<double>(songAttribute) / attributesPerSecond * frame.rate,
                frame.rate);
            clocks[block] = {clockUniforms.waveCurrentIndex,
                clockUniforms.waveCurrentPhase,
                clockUniforms.audioDetailCurrentIndex,
                clockUniforms.audioDetailCurrentPhase};
        }
        id<MTLBuffer> clockBuffer = [device_
            newBufferWithBytes:clocks.data()
            length:clocks.size() * sizeof(WaveAttributeClock)
            options:MTLResourceStorageModeShared];
        if (!clockBuffer) {
            setError(-43, "Metal waveform clock allocation failed");
            return false;
        }
        id<MTLComputeCommandEncoder> compute =
            [commands computeCommandEncoder];
        if (!compute) {
            setError(-43, "Metal waveform compute encoder unavailable");
            return false;
        }
        waveAttributeCenter_ = nextAttributeCenter;
        [compute setComputePipelineState:attributePipeline_];
        [compute setBuffer:frame.waveBuffer offset:0 atIndex:0];
        [compute setBytes:&attributeUniforms
                   length:sizeof(attributeUniforms)
                  atIndex:1];
        [compute setBuffer:
            (frame.audioDetailBuffer ? frame.audioDetailBuffer : frame.waveBuffer)
            offset:0 atIndex:4];
        [compute setBuffer:waveAttributeBuffer_ offset:0 atIndex:5];
        [compute setBuffer:clockBuffer offset:0 atIndex:6];
        // The tail holds BLUE's inner palette, not RGBA/coverage pixels.
        [compute setBuffer:waveAttributeBuffer_
            offset:waveAttributeCount_ * sizeof(float) * 8 atIndex:9];
        // RGB owns the main contour even when another palette is selected.
        // The overview continues to read its own authored mode stream.
        Uniforms geometryUniforms = attributeUniforms;
        if (frame.geometryBuffer) {
            geometryUniforms.waveformMode = 2;
            geometryUniforms.threeBandActive = 0;
            geometryUniforms.sampleCount = static_cast<uint32_t>(frame.geometryWaveform.sampleCount);
            geometryUniforms.samplesPerSecond = frame.geometryWaveform.samplesPerSecond;
            geometryUniforms.waveMipCount = static_cast<uint32_t>(frame.geometryWaveform.mipCount);
            std::copy(frame.geometryWaveform.mipOffsets.begin(), frame.geometryWaveform.mipOffsets.end(),
                geometryUniforms.waveMipOffsets);
            std::copy(frame.geometryWaveform.mipCounts.begin(), frame.geometryWaveform.mipCounts.end(),
                geometryUniforms.waveMipCounts);
        }
        [compute setBuffer:(frame.geometryBuffer ? frame.geometryBuffer : frame.waveBuffer)
            offset:0 atIndex:7];
        [compute setBytes:&geometryUniforms length:sizeof(geometryUniforms) atIndex:8];
        const NSUInteger threads = std::min<NSUInteger>(
            256, attributePipeline_.maxTotalThreadsPerThreadgroup);
        [compute dispatchThreads:MTLSizeMake(
                waveAttributeCount_, 1, 1)
            threadsPerThreadgroup:MTLSizeMake(threads, 1, 1)];
        [compute endEncoding];
        if (rgbRedMainHeightRequired(uniforms)) {
            waveAttributeRedHeight_ = uniforms.heightPoints;
        }
        waveAttributeRevision_ = frame.waveformRevision;
        waveAttributeZoom_ = uniforms.pixelsPerSecond;
        waveAttributeScale_ = frame.drawableScale;
        waveAttributeSamplesPerPixel_ = attributeSamplesPerPixel;
    }
    uniforms.waveAttributeCount =
        static_cast<uint32_t>(std::min<NSUInteger>(
            waveAttributeCount_,
            std::numeric_limits<uint32_t>::max()));
    uniforms.waveAttributeCurrentOffset = static_cast<float>(
        frame.presentation.attributeCenter - static_cast<double>(waveAttributeCenter_));
    uniforms.waveAttributeSamplesPerPixel =
        attributeSamplesPerPixel;
    uniforms.waveAttributeValid =
        waveAttributeBuffer_
        && waveAttributeRevision_ == frame.waveformRevision
        && rgbRedMainHeightMatches(uniforms, waveAttributeRedHeight_)
        && waveAttributeZoom_ == uniforms.pixelsPerSecond
        && waveAttributeScale_ == frame.drawableScale
        && waveAttributeSamplesPerPixel_
            == attributeSamplesPerPixel
        ? 1u : 0u;
    return true;
}

void SBDeck::encodeWaveformFrame(
        id<MTLCommandBuffer> commands, id<CAMetalDrawable> drawable,
        const WaveformFrame &frame, id<MTLBuffer> overlayBuffer,
        NSUInteger overlayVertexCount,
        const std::shared_ptr<RGBRedOverviewFrame> &redOverview) {
    const Uniforms &uniforms = frame.uniforms;
    MTLRenderPassDescriptor *pass =
        [MTLRenderPassDescriptor renderPassDescriptor];
    pass.colorAttachments[0].texture = frame.rgbSurface ? frame.rgbSurface : drawable.texture;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    // Clear values for an sRGB attachment are linear-light inputs.
    // These are the exact sRGB decodes of display codes (13, 14, 18), so
    // untouched pixels retain the established #0d0e12 appearance.
    pass.colorAttachments[0].clearColor = MTLClearColorMake(
        0.004024717, 0.004391442, 0.006048833, frame.rgbSurface ? 0.0 : 1.0);
    id<MTLRenderCommandEncoder> encoder =
        [commands renderCommandEncoderWithDescriptor:pass];
    [encoder setFragmentBytes:&uniforms
                       length:sizeof(uniforms)
                      atIndex:1];
    if (frame.waveBuffer && uniforms.sampleCount) {
        id<MTLRenderPipelineState> surfacePipeline = pipeline_;
        if (uniforms.waveformMode == 0u) {
            surfacePipeline = surfacePipelines_[uniforms.threeBandActive ? 1 : 0];
        } else if (uniforms.waveformMode == 2u && !uniforms.threeBandActive) {
            surfacePipeline = rgbSurfacePipeline_;
        } else if (uniforms.waveformMode == 3u && uniforms.threeBandActive) {
            surfacePipeline = surfacePipelines_[2];
        }
        [encoder setRenderPipelineState:surfacePipeline];
        [encoder setFragmentBuffer:frame.waveBuffer offset:0 atIndex:0];
        [encoder setFragmentBuffer:
            (frame.audioDetailBuffer ? frame.audioDetailBuffer : frame.waveBuffer)
            offset:0 atIndex:4];
        [encoder setFragmentBuffer:
            (waveAttributeBuffer_ ? waveAttributeBuffer_ : frame.waveBuffer)
            offset:0 atIndex:5];
        [encoder setFragmentBuffer:(frame.blueOverviewBuffer ? frame.blueOverviewBuffer : frame.waveBuffer)
            offset:0 atIndex:6];
        [encoder setFragmentBuffer:(waveAttributeBuffer_ ? waveAttributeBuffer_ : frame.waveBuffer)
            offset:(waveAttributeBuffer_ ? waveAttributeCount_ * sizeof(float) * 8 : 0) atIndex:7];
        [encoder setFragmentBuffer:(frame.threeBandOverviewBuffer ? frame.threeBandOverviewBuffer : frame.waveBuffer)
            offset:0 atIndex:8];
        [encoder setFragmentBuffer:(redOverview ? redOverview->gains : frame.waveBuffer)
            offset:0 atIndex:9];
        [encoder drawPrimitives:MTLPrimitiveTypeTriangle
                    vertexStart:0 vertexCount:3];
    }
    if (frame.rgbSurface) {
        // Resolve the current waveform before drawing sharp guides and cues.
        [encoder endEncoding];
        pass.colorAttachments[0].texture = drawable.texture;
        pass.colorAttachments[0].loadAction = MTLLoadActionDontCare;
        encoder = [commands renderCommandEncoderWithDescriptor:pass];
        [encoder setRenderPipelineState:rgbResolvePipeline_];
        [encoder setFragmentTexture:frame.rgbSurface atIndex:0];
        [encoder setFragmentBytes:&uniforms length:sizeof(uniforms) atIndex:1];
        [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    }
    // Snapshot the small cue-position index with its marker buffer.
    // Exact coincident grid stems yield to cues before edge blending.
    if (frame.hotCueBuffer) {
        [encoder setVertexBuffer:frame.hotCueBuffer offset:0 atIndex:2];
    } else {
        const uint32_t emptyCue = 0;
        [encoder setVertexBytes:&emptyCue length:sizeof(emptyCue) atIndex:2];
    }
    // Reuse the captured immutable beat packet for local cue masking;
    // this is the same grid snapshot/count consumed by the grid draw.
    if (frame.gridBuffer && frame.gridVertexCount) {
        [encoder setVertexBuffer:frame.gridBuffer offset:0 atIndex:3];
        [encoder setFragmentBuffer:frame.gridBuffer offset:0 atIndex:9];
    } else {
        const GridVertex emptyBeat{};
        [encoder setVertexBytes:&emptyBeat length:sizeof(emptyBeat) atIndex:3];
        [encoder setFragmentBytes:&emptyBeat length:sizeof(emptyBeat) atIndex:9];
    }
    if (frame.gridBuffer && frame.gridVertexCount) {
        [encoder setRenderPipelineState:gridPipeline_];
        [encoder setVertexBuffer:frame.gridBuffer offset:0 atIndex:0];
        [encoder setVertexBytes:&uniforms
                         length:sizeof(uniforms)
                        atIndex:1];
        [encoder drawPrimitives:MTLPrimitiveTypeTriangle
                    vertexStart:0 vertexCount:frame.gridVertexCount];
    }
    if (frame.sessionCueBuffer && frame.sessionCueVertexCount) {
        [encoder setRenderPipelineState:gridPipeline_];
        [encoder setVertexBuffer:frame.sessionCueBuffer offset:0 atIndex:0];
        [encoder setVertexBytes:&uniforms
                         length:sizeof(uniforms)
                        atIndex:1];
        [encoder drawPrimitives:MTLPrimitiveTypeTriangle
                    vertexStart:0
                    vertexCount:frame.sessionCueVertexCount];
    }
    if (frame.cueBuffer && frame.cueVertexCount) {
        [encoder setRenderPipelineState:gridPipeline_];
        [encoder setVertexBuffer:frame.cueBuffer offset:0 atIndex:0];
        [encoder setVertexBytes:&uniforms
                         length:sizeof(uniforms)
                        atIndex:1];
        [encoder drawPrimitives:MTLPrimitiveTypeTriangle
                    vertexStart:0 vertexCount:frame.cueVertexCount];
    }
    [encoder setVertexBytes:&uniforms
                     length:sizeof(uniforms)
                    atIndex:1];
    drawPlayhead(encoder, overlayBuffer, overlayVertexCount);
    [encoder endEncoding];

}

