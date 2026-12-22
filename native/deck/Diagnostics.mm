#include "Deck.h"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <sstream>
#include "WaveformFrame.h"

double SBDeck::pixelsPerSecond() const {
    return zoomPixelsPerSecond_.load(std::memory_order_acquire);
}

bool SBDeck::hasEnded() const {
    return playback_.ended();
}

uint64_t SBDeck::positionFrame() const {
    // A final old callback can retire while a seek/load is being applied.
    // Until the decoder acknowledges that command, expose its target.
    if (decodedGeneration_.load(std::memory_order_acquire) != generation_.load()
            || decodedSeekSerial_.load(std::memory_order_acquire) != seekSerial_.load()) {
        return requestedSeek_.load(std::memory_order_acquire);
    }
    return positionFrames_.load(std::memory_order_acquire);
}

int SBDeck::snapshot(SBDeckSnapshot *out) {
    if (!out) {
        return 0;
    }
    std::memset(out, 0, sizeof(*out));
    out->abi_version = SB_DECK_ABI_VERSION;
    if (playback_.playing()) {
        out->playback_state = SB_DECK_PLAYING;
    } else if (loaded_.load(std::memory_order_acquire)) {
        out->playback_state = SB_DECK_PAUSED;
    } else {
        out->playback_state = SB_DECK_STOPPED;
    }
    out->position_frames = positionFrame();
    out->duration_frames = durationFrames_.load(std::memory_order_acquire);
    out->sample_rate = sampleRate_.load(std::memory_order_acquire);
    out->underruns = underruns_.load(std::memory_order_acquire);
    out->generation = generation_.load(std::memory_order_acquire);
    out->ramp_completed = gainEnvelope_.completed();
    {
        std::lock_guard<std::mutex> lock(errorMutex_);
        out->error_code = errorCode_;
        std::strncpy(
            out->error_message, errorMessage_.c_str(),
            sizeof(out->error_message) - 1);
    }
    return 1;
}

uint64_t SBDeck::visualFrameNow() const {
    return static_cast<uint64_t>(
        std::max(0.0, predictedFrame(CACurrentMediaTime())));
}

uint64_t SBDeck::latestPresentedFrame() {
    std::lock_guard<std::mutex> lock(presentedFrames_->mutex);
    return presentedFrames_->latestFrame;
}

uint64_t SBDeck::latestScheduledFrame() {
    std::lock_guard<std::mutex> lock(presentedFrames_->mutex);
    return presentedFrames_->scheduledFrame;
}

uint64_t SBDeck::analysisSampleCount() {
    std::lock_guard<std::mutex> lock(renderMutex_);
    return waveSampleCount_;
}

double SBDeck::analysisSampleRate() {
    std::lock_guard<std::mutex> lock(renderMutex_);
    return waveSamplesPerSecond_;
}

uint64_t SBDeck::detailSampleCount() {
    std::lock_guard<std::mutex> lock(renderMutex_);
    return audioDetailSampleCount_
        ? audioDetailSampleCount_ : detailSampleCount_;
}

double SBDeck::detailSampleRate() {
    std::lock_guard<std::mutex> lock(renderMutex_);
    return audioDetailSampleCount_
        ? audioDetailSamplesPerSecond_ : detailSamplesPerSecond_;
}

double SBDeck::detailPeakHeight() {
    std::lock_guard<std::mutex> lock(renderMutex_);
    id<MTLBuffer> buffer =
        audioDetailSampleCount_ ? audioDetailBuffer_ : detailBuffer_;
    const NSUInteger count =
        audioDetailSampleCount_ ? audioDetailSampleCount_ : detailSampleCount_;
    if (!buffer || !count) {
        return 0.0;
    }
    float peak = 0.0f;
    if (audioDetailSampleCount_) {
        const auto *samples =
            static_cast<const AudioEnvelopeSample *>(buffer.contents);
        for (NSUInteger i = 0; i < count; ++i) {
            peak = std::max(
                peak,
                std::max(samples[i].upper, samples[i].lower) / 65535.0f);
        }
    } else {
        const auto *samples =
            static_cast<const WaveSample *>(buffer.contents);
        for (NSUInteger i = 0; i < count; ++i) {
            peak = std::max(peak, samples[i].height);
        }
    }
    return peak;
}

uint64_t SBDeck::audioDetailMipCount() {
    std::lock_guard<std::mutex> lock(renderMutex_);
    return audioDetailMipCount_;
}

uint64_t SBDeck::audioDetailBufferBytes() {
    std::lock_guard<std::mutex> lock(renderMutex_);
    return audioDetailBuffer_ ? audioDetailBuffer_.length : 0;
}

uint64_t SBDeck::decodeWaitReturns() const {
    return decodeWake_.waitReturns();
}

uint64_t SBDeck::cueMarkerCount() {
    std::lock_guard<std::mutex> lock(renderMutex_);
    return cueMarkerCount_;
}

uint64_t SBDeck::displayCallbackCount() const {
    return displayStatistics().count;
}

SBPresentationStatistics SBDeck::displayStatistics() const {
    return presentedFrames_->statisticsSnapshot();
}

double SBDeck::displayAverageFps() const {
    return displayStatistics().averageFps();
}

double SBDeck::displayMaxGapMs() const {
    return displayStatistics().maxGapNs / 1e6;
}

double SBDeck::presentationErrorMeanMs() const {
    const auto statistics = displayStatistics();
    const uint64_t n = statistics.errorCount;
    if (n == 0) {
        return 0.0;
    }
    return statistics.errorSumUs / static_cast<double>(n) / 1000.0;
}

double SBDeck::presentationErrorStdDevMs() const {
    const auto statistics = displayStatistics();
    const uint64_t n = statistics.errorCount;
    if (n < 2) {
        return 0.0;
    }
    const double mean = statistics.errorSumUs / static_cast<double>(n);
    const double meanSquare = statistics.errorSumSqUs / static_cast<double>(n);
    return std::sqrt(std::max(0.0, meanSquare - mean * mean)) / 1000.0;
}

double SBDeck::presentationErrorMaxMs() const {
    return displayStatistics().errorMaxAbsUs / 1000.0;
}

void SBDeck::resetDisplayStats() {
    presentedFrames_->resetStatistics(CACurrentMediaTime());
}

bool SBDeck::beginFrameTrace(uint32_t maxFrames, uint32_t cropWidthPixels,
                     bool includeOverview) {
    if (!metalLayer_ || maxFrames == 0
            || maxFrames > kMaxFrameTraceFrames) {
        return false;
    }
    const CGSize drawable = metalLayer_.drawableSize;
    const uint32_t textureWidth = static_cast<uint32_t>(std::max(
        0.0, std::floor(drawable.width)));
    const uint32_t textureHeight = static_cast<uint32_t>(std::max(
        0.0, std::floor(drawable.height)));
    const double widthPoints = std::max(1.0, metalLayer_.bounds.size.width);
    const double drawableScale = textureWidth / widthPoints;
    const uint32_t cropOriginY = includeOverview ? 0u : static_cast<uint32_t>(std::clamp(
        std::llround(kZoomTop * drawableScale),
        0ll,
        static_cast<long long>(textureHeight)));
    if (textureWidth < 64 || cropOriginY >= textureHeight) {
        return false;
    }
    uint32_t cropWidth = cropWidthPixels
        ? std::min(cropWidthPixels, textureWidth)
        : std::min<uint32_t>(768, textureWidth);
    // A 64-pixel multiple makes each BGRA row naturally satisfy Metal's
    // 256-byte texture-to-buffer alignment and keeps the exported raw
    // sequence directly consumable by ffmpeg without repacking.
    cropWidth = std::max<uint32_t>(64, cropWidth / 64 * 64);
    cropWidth = std::min(cropWidth, textureWidth / 64 * 64);
    const uint32_t cropHeight = textureHeight - cropOriginY;
    const uint32_t bytesPerRow = cropWidth * 4;
    const uint64_t frameStride =
        static_cast<uint64_t>(bytesPerRow) * cropHeight;
    const uint64_t captureBytes = frameStride * maxFrames;
    if (frameStride == 0 || captureBytes > kMaxFrameTraceBytes) {
        return false;
    }
    id<MTLBuffer> pixels = [device_
        newBufferWithLength:static_cast<NSUInteger>(captureBytes)
        options:MTLResourceStorageModeShared];
    if (!pixels) {
        return false;
    }
    auto trace = std::make_shared<FrameTraceState>();
    trace->cropWidth = cropWidth;
    trace->cropHeight = cropHeight;
    trace->bytesPerRow = bytesPerRow;
    trace->frameStride = frameStride;
    trace->pixels = pixels;
    return armTrace(trace, maxFrames);
}

bool SBDeck::beginTimingTrace(uint32_t maxFrames) {
    if (!metalLayer_ || !maxFrames || maxFrames > kMaxFrameTraceFrames) {
        return false;
    }
    return armTrace(std::make_shared<FrameTraceState>(), maxFrames);
}

bool SBDeck::armTrace(std::shared_ptr<FrameTraceState> trace, uint32_t maxFrames) {
    trace->maxFrames = maxFrames;
    trace->records.resize(maxFrames);
    {
        std::lock_guard<std::mutex> lock(frameTraceMutex_);
        if (frameTrace_) {
            return false;
        }
        frameTrace_ = trace;
        frameTraceArmed_.store(true, std::memory_order_release);
    }
    return true;
}

bool SBDeck::frameTraceStatus(SBDeckFrameTraceStatus *out) {
    if (!out) {
        return false;
    }
    std::memset(out, 0, sizeof(*out));
    out->abi_version = SB_DECK_ABI_VERSION;
    std::shared_ptr<FrameTraceState> trace;
    {
        std::lock_guard<std::mutex> lock(frameTraceMutex_);
        trace = frameTrace_;
    }
    if (!trace) {
        return true;
    }
    std::lock_guard<std::mutex> lock(trace->mutex);
    out->active = trace->active ? 1u : 0u;
    out->max_frames = trace->maxFrames;
    out->submitted_frames = trace->submittedFrames;
    out->gpu_completed_frames = trace->gpuCompletedFrames;
    out->presentation_completed_frames =
        trace->presentationCompletedFrames;
    out->crop_width_pixels = trace->cropWidth;
    out->crop_height_pixels = trace->cropHeight;
    out->bytes_per_row = trace->bytesPerRow;
    out->capture_bytes =
        trace->frameStride * trace->maxFrames;
    return true;
}

bool SBDeck::finishFrameTrace(const char *outputDirectory) {
    if (!outputDirectory || !*outputDirectory) {
        return false;
    }
    std::shared_ptr<FrameTraceState> trace;
    {
        std::lock_guard<std::mutex> lock(frameTraceMutex_);
        trace = frameTrace_;
    }
    if (!trace) {
        return false;
    }

    const bool capturePixels = trace->pixels != nil;
    if (capturePixels && (playback_.requested() || playback_.playing())) {
        return false;
    }

    std::vector<FrameTraceRecord> records;
    uint32_t submitted = 0;
    uint32_t gpuCompleted = 0;
    uint32_t presentationCompleted = 0;
    {
        std::unique_lock<std::mutex> lock(trace->mutex);
        trace->active = false;
        trace->completed.wait_for(
            lock,
            std::chrono::seconds(3),
            [&trace] {
                return trace->gpuCompletedFrames
                        >= trace->submittedFrames
                    && trace->presentationCompletedFrames
                        >= trace->submittedFrames;
            });
        submitted = trace->submittedFrames;
        if (trace->gpuCompletedFrames < submitted) {
            return false;
        }
        gpuCompleted = trace->gpuCompletedFrames;
        presentationCompleted =
            trace->presentationCompletedFrames;
        records.assign(
            trace->records.begin(),
            trace->records.begin() + submitted);
    }

    namespace fs = std::filesystem;
    const fs::path directory(outputDirectory);
    std::error_code pathError;
    fs::create_directories(directory, pathError);
    if (pathError || !fs::is_directory(directory)) {
        return false;
    }
    const fs::path rawPath = directory / "frames.bgra";
    const fs::path csvPath = directory / "frames.csv";
    const fs::path manifestPath = directory / "manifest.json";
    if (fs::exists(rawPath) || fs::exists(csvPath)
            || fs::exists(manifestPath)) {
        return false;
    }

    if (capturePixels) {
        std::ofstream raw(rawPath, std::ios::binary | std::ios::out);
        if (!raw) {
            return false;
        }
        const uint64_t rawBytes = trace->frameStride * submitted;
        raw.write(
            static_cast<const char *>(trace->pixels.contents),
            static_cast<std::streamsize>(rawBytes));
        raw.close();
        if (!raw) {
            return false;
        }
    }
    std::ofstream csv(csvPath, std::ios::out);
    if (!csv) {
        return false;
    }
    csv << "sequence,generation,drawable_id,source_frame,"
           "callback_time,target_timestamp,target_presentation_timestamp,"
           "presented_callback_time,actual_presented_time,"
           "gpu_start_time,gpu_end_time,pixels_per_second,"
           "drawable_scale,attribute_offset,waveform_mode,"
           "texture_width,texture_height,crop_origin_x,crop_origin_y,"
           "gpu_completed,presentation_completed";
    if (!capturePixels) csv << ",commit_time";
    csv << '\n';
    csv << std::setprecision(17);
    for (const FrameTraceRecord &record : records) {
        csv << record.sequence << ','
            << record.generation << ','
            << record.drawableID << ','
            << record.sourceFrame << ','
            << record.callbackTime << ','
            << record.targetTimestamp << ','
            << record.targetPresentationTimestamp << ','
            << record.presentedCallbackTime << ','
            << record.actualPresentedTime << ','
            << record.gpuStartTime << ','
            << record.gpuEndTime << ','
            << record.pixelsPerSecond << ','
            << record.drawableScale << ','
            << record.attributeOffset << ','
            << record.waveformMode << ','
            << record.textureWidth << ','
            << record.textureHeight << ','
            << record.cropOriginX << ','
            << record.cropOriginY << ','
            << (record.gpuCompleted ? 1 : 0) << ','
            << (record.presentationCompleted ? 1 : 0);
        if (!capturePixels) csv << ',' << record.commitTime;
        csv << '\n';
    }
    csv.close();
    if (!csv) {
        return false;
    }

    if (capturePixels) {
        std::ofstream manifest(manifestPath, std::ios::out);
        if (!manifest) {
            return false;
        }
        manifest
            << "{\n"
            << "  \"format\": \"soundbox-metal-frame-trace-v1\",\n"
            << "  \"pixel_format\": \"bgra8unorm_srgb\",\n"
            << "  \"frame_order\": \"display_link_submission\",\n"
            << "  \"camera_sync_marker\": "
               "\"dual-edge-gray10-plus-parity-v1\",\n"
            << "  \"submitted_frames\": " << submitted << ",\n"
            << "  \"gpu_completed_frames\": "
            << gpuCompleted << ",\n"
            << "  \"presentation_completed_frames\": "
            << presentationCompleted << ",\n"
            << "  \"crop_width_pixels\": " << trace->cropWidth << ",\n"
            << "  \"crop_height_pixels\": " << trace->cropHeight << ",\n"
            << "  \"bytes_per_row\": " << trace->bytesPerRow << ",\n"
            << "  \"frame_stride_bytes\": " << trace->frameStride << ",\n"
            << "  \"raw_file\": \"frames.bgra\",\n"
            << "  \"metadata_file\": \"frames.csv\"\n"
            << "}\n";
        manifest.close();
        if (!manifest) {
            return false;
        }
    }
    {
        std::lock_guard<std::mutex> lock(frameTraceMutex_);
        if (frameTrace_ == trace) {
            frameTrace_.reset();
            frameTraceArmed_.store(false, std::memory_order_release);
        }
    }
    return true;
}

void SBDeck::cancelFrameTrace() {
    std::shared_ptr<FrameTraceState> trace;
    {
        std::lock_guard<std::mutex> lock(frameTraceMutex_);
        trace = std::move(frameTrace_);
        frameTraceArmed_.store(false, std::memory_order_release);
    }
    if (trace) {
        std::lock_guard<std::mutex> lock(trace->mutex);
        trace->active = false;
    }
}

void SBDeck::reserveFrameTrace(
        CAMetalDisplayLinkUpdate *update, double displayCallbackTime,
        WaveformFrame &frame, FrameTraceSubmission &submission) {
    Uniforms &uniforms = frame.uniforms;
    std::shared_ptr<FrameTraceState> frameTrace;
    uint32_t frameTraceIndex = std::numeric_limits<uint32_t>::max();
    if (frameTraceArmed_.load(std::memory_order_acquire)) {
        {
            std::lock_guard<std::mutex> lock(frameTraceMutex_);
            frameTrace = frameTrace_;
        }
        if (frameTrace) {
            std::lock_guard<std::mutex> lock(frameTrace->mutex);
            const uint32_t textureWidth = static_cast<uint32_t>(
                update.drawable.texture.width);
            const uint32_t textureHeight = static_cast<uint32_t>(
                update.drawable.texture.height);
            if (frameTrace->active
                    && frameTrace->submittedFrames
                        < frameTrace->maxFrames
                    && textureWidth >= frameTrace->cropWidth
                    && textureHeight >= frameTrace->cropHeight) {
                frameTraceIndex = frameTrace->submittedFrames++;
                FrameTraceRecord &record =
                    frameTrace->records[frameTraceIndex];
                record.sequence = frameTraceIndex;
                record.generation = frame.submittedGeneration;
                record.drawableID = update.drawable.drawableID;
                record.sourceFrame = frame.submittedFrame;
                record.attributeOffset = uniforms.waveAttributeCurrentOffset;
                record.callbackTime = displayCallbackTime;
                record.targetTimestamp = update.targetTimestamp;
                record.targetPresentationTimestamp =
                    update.targetPresentationTimestamp;
                record.pixelsPerSecond = uniforms.pixelsPerSecond;
                record.drawableScale = frame.drawableScale;
                record.waveformMode = uniforms.waveformMode;
                record.textureWidth = textureWidth;
                record.textureHeight = textureHeight;
                record.cropOriginX =
                    (textureWidth - frameTrace->cropWidth) / 2;
                record.cropOriginY =
                    textureHeight - frameTrace->cropHeight;
                if (frameTrace->pixels) {
                    uniforms.frameTraceMarkerActive = 1;
                    uniforms.frameTraceSequence = frameTraceIndex;
                }
                if (frameTrace->submittedFrames
                        >= frameTrace->maxFrames) {
                    frameTrace->active = false;
                    frameTraceArmed_.store(
                        false, std::memory_order_release);
                }
            }
        }
    }

    submission.state = frameTrace;
    submission.index = frameTraceIndex;
}

void SBDeck::encodeFrameTrace(
        id<MTLCommandBuffer> commands, id<CAMetalDrawable> drawable,
        const FrameTraceSubmission &submission) {
    const auto frameTrace = submission.state;
    const auto frameTraceIndex = submission.index;
    if (frameTraceIndex != std::numeric_limits<uint32_t>::max()) {
        if (frameTrace->pixels) {
            FrameTraceRecord record;
            {
                std::lock_guard<std::mutex> lock(frameTrace->mutex);
                record = frameTrace->records[frameTraceIndex];
            }
            id<MTLBlitCommandEncoder> blit =
                [commands blitCommandEncoder];
            [blit copyFromTexture:drawable.texture
                      sourceSlice:0
                      sourceLevel:0
                     sourceOrigin:MTLOriginMake(
                         record.cropOriginX, record.cropOriginY, 0)
                       sourceSize:MTLSizeMake(
                           frameTrace->cropWidth,
                           frameTrace->cropHeight,
                           1)
                         toBuffer:frameTrace->pixels
                destinationOffset:
                    frameTrace->frameStride * frameTraceIndex
           destinationBytesPerRow:frameTrace->bytesPerRow
         destinationBytesPerImage:frameTrace->frameStride];
            [blit endEncoding];
        }
        [commands addCompletedHandler:^(id<MTLCommandBuffer> buffer) {
            std::lock_guard<std::mutex> lock(frameTrace->mutex);
            FrameTraceRecord &completed =
                frameTrace->records[frameTraceIndex];
            if (!completed.gpuCompleted) {
                completed.gpuStartTime = buffer.GPUStartTime;
                completed.gpuEndTime = buffer.GPUEndTime;
                completed.gpuCompleted = true;
                ++frameTrace->gpuCompletedFrames;
                frameTrace->completed.notify_all();
            }
        }];
    }
}

