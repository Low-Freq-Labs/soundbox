#include "deck/Deck.h"

// Lifecycle and the stable C ABI. Implementations live with their owning domain.

SBDeck::SBDeck(NSView *parent) : parentView_(parent) {
    ring_.clear();
    createMetalView();
    if (!startAudioUnit()) outputFailedLocked();
    installDeviceListener();
    decodeThread_ = std::thread([this] { decodeLoop(); });
    startDisplayThread();
}

SBDeck::~SBDeck() {
    cancelFrameTrace();
    stopRequested_.store(true, std::memory_order_release);
    decodeWake_.notify_all();
    if (decodeThread_.joinable()) {
        decodeThread_.join();
    }
    removeDeviceListener();
    stopDisplayThread();
    stopAudioUnit();
    removeMetalView();
}

void SBDeck::clearError() {
    std::lock_guard<std::mutex> lock(errorMutex_);
    errorCode_ = 0;
    errorMessage_.clear();
}

void SBDeck::setError(int code, const char *message) {
    std::lock_guard<std::mutex> lock(errorMutex_);
    errorCode_ = code;
    errorMessage_ = message ? message : "Native deck error";
}

extern "C" {

uint32_t sb_deck_abi_version(void) {
    return SB_DECK_ABI_VERSION;
}

int sb_deck_is_supported(void) {
    if (@available(macOS 14.0, *)) {
        return MTLCreateSystemDefaultDevice() != nil;
    }
    return 0;
}

SBDeckRef sb_deck_create(void *parent_nsview) {
    if (!parent_nsview || !sb_deck_is_supported()) {
        return nullptr;
    }
    @try {
        return new SBDeck((__bridge NSView *)parent_nsview);
    } @catch (NSException *) {
        return nullptr;
    }
}

void sb_deck_destroy(SBDeckRef deck) {
    delete static_cast<SBDeck *>(deck);
}

int sb_deck_load(SBDeckRef deck, const char *utf8_path) {
    return deck ? static_cast<SBDeck *>(deck)->load(utf8_path) : 0;
}

int sb_deck_load_timeline(SBDeckRef deck, const char *path,
                          uint64_t lead, uint64_t frames, double rate) {
    return deck ? static_cast<SBDeck *>(deck)->load(path, lead, frames, rate) : 0;
}

int sb_deck_begin_track(SBDeckRef deck, uint64_t generation) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->beginTrack(generation);
    instance->requestDisplay();
    return result;
}

void sb_deck_play(SBDeckRef deck) {
    if (deck) static_cast<SBDeck *>(deck)->play();
}

void sb_deck_pause(SBDeckRef deck) {
    if (deck) static_cast<SBDeck *>(deck)->pause();
}

void sb_deck_stop(SBDeckRef deck) {
    if (deck) static_cast<SBDeck *>(deck)->stop();
}

void sb_deck_seek_frames(SBDeckRef deck, uint64_t frame) {
    if (deck) static_cast<SBDeck *>(deck)->seek(frame);
}

void sb_deck_set_gain(SBDeckRef deck, float gain) {
    if (deck) static_cast<SBDeck *>(deck)->setGain(gain);
}

uint64_t sb_deck_ramp_gain(SBDeckRef deck, float gain, double duration_ms) {
    return deck
        ? static_cast<SBDeck *>(deck)->rampGain(gain, duration_ms)
        : 0;
}

void sb_deck_set_preview_frame(
    SBDeckRef deck, uint64_t frame, int preview_active) {
    if (deck) {
        static_cast<SBDeck *>(deck)->setPreview(frame, preview_active != 0);
    }
}

uint64_t sb_deck_begin_preview_hold(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->beginPreviewHold()
        : 0;
}

void sb_deck_begin_waveform_update(SBDeckRef deck) {
    if (deck) {
        static_cast<SBDeck *>(deck)->beginWaveformUpdate();
    }
}

void sb_deck_end_waveform_update(SBDeckRef deck) {
    if (deck) {
        static_cast<SBDeck *>(deck)->endWaveformUpdate();
    }
}

float sb_deck_set_zoom(SBDeckRef deck, float pixels_per_second) {
    if (deck) {
        auto *instance = static_cast<SBDeck *>(deck);
        return instance->setZoom(pixels_per_second);
    }
    return 0.0f;
}

void sb_deck_request_display(SBDeckRef deck) {
    if (deck) {
        static_cast<SBDeck *>(deck)->requestDisplay();
    }
}

void sb_deck_sync_view_geometry(SBDeckRef deck) {
    if (deck) {
        static_cast<SBDeck *>(deck)->syncViewGeometry();
    }
}

int sb_deck_set_analysis(
    SBDeckRef deck,
    const float *heights,
    const uint8_t *rgb,
    size_t column_count,
    double columns_per_second,
    const double *beat_seconds,
    const uint8_t *beat_in_bar,
    size_t beat_count) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setAnalysis(
        heights, rgb, column_count, columns_per_second,
        beat_seconds, beat_in_bar, beat_count);
    instance->requestDisplay();
    return result;
}

int sb_deck_set_packed_analysis_for_generation(
    SBDeckRef deck,
    uint64_t generation,
    const uint8_t *heights,
    const uint8_t *rgb,
    size_t column_count,
    double columns_per_second,
    const double *beat_seconds,
    const uint8_t *beat_in_bar,
    size_t beat_count) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setPackedAnalysis(
        generation, heights, rgb, column_count, columns_per_second,
        beat_seconds, beat_in_bar, beat_count);
    if (result) instance->requestDisplay();
    return result;
}

int sb_deck_set_packed_overview_for_generation(
    SBDeckRef deck,
    uint64_t generation,
    const uint8_t *heights,
    const uint8_t *rgb,
    size_t column_count,
    double columns_per_second,
    const double *beat_seconds,
    const uint8_t *beat_in_bar,
    size_t beat_count) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setPackedOverview(
        generation, heights, rgb, column_count, columns_per_second,
        beat_seconds, beat_in_bar, beat_count);
    if (result) instance->requestDisplay();
    return result;
}

int sb_deck_set_packed_overview_u16_for_generation(
    SBDeckRef deck,
    uint64_t generation,
    const uint16_t *heights,
    const uint8_t *rgb,
    size_t column_count,
    double columns_per_second,
    const double *beat_seconds,
    const uint8_t *beat_in_bar,
    size_t beat_count) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setPackedOverview16(
        generation, heights, rgb, column_count, columns_per_second,
        beat_seconds, beat_in_bar, beat_count);
    if (result) instance->requestDisplay();
    return result;
}

int sb_deck_set_detail_analysis(
    SBDeckRef deck,
    const float *heights,
    const uint8_t *rgb,
    size_t sample_count,
    double samples_per_second) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setDetailAnalysis(
        heights, rgb, sample_count, samples_per_second);
    instance->requestDisplay();
    return result;
}

int sb_deck_set_detail_bands(
    SBDeckRef deck, const uint8_t *bands, size_t sample_count) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setDetailBands(bands, sample_count);
    instance->requestDisplay();
    return result;
}

int sb_deck_set_waveform_streams(
    SBDeckRef deck,
    const uint8_t *blue_rows,
    size_t blue_count,
    const uint8_t *rgb_rows,
    size_t rgb_count,
    const uint8_t *three_band_rows,
    size_t three_band_count,
    double samples_per_second) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setWaveformStreams(
        blue_rows, blue_count,
        rgb_rows, rgb_count,
        three_band_rows, three_band_count,
        samples_per_second);
    instance->requestDisplay();
    return result;
}

int sb_deck_set_waveform_streams_for_generation(
    SBDeckRef deck, uint64_t generation,
    const uint8_t *blue_rows,
    size_t blue_count,
    const uint8_t *rgb_rows,
    size_t rgb_count,
    const uint8_t *three_band_rows,
    size_t three_band_count,
    double samples_per_second) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setWaveformStreams(
        blue_rows, blue_count,
        rgb_rows, rgb_count,
        three_band_rows, three_band_count,
        samples_per_second, generation);
    instance->requestDisplay();
    return result;
}

int sb_deck_set_blue_overview_for_generation(
    SBDeckRef deck, uint64_t generation, const uint8_t *rows, size_t row_count) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setBlueOverview(rows, row_count, generation);
    instance->requestDisplay();
    return result;
}

int sb_deck_set_three_band_overview_for_generation(
    SBDeckRef deck, uint64_t generation, const uint8_t *rows, size_t row_count) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setThreeBandOverview(rows, row_count, generation);
    instance->requestDisplay();
    return result;
}

int sb_deck_set_waveform_mode(SBDeckRef deck, uint32_t mode) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setWaveformMode(mode);
    instance->requestDisplay();
    return result;
}

uint32_t sb_deck_waveform_mode(SBDeckRef deck) {
    return deck ? static_cast<SBDeck *>(deck)->waveformMode() : 0;
}

int sb_deck_set_spectral_analysis(
    SBDeckRef deck,
    const uint8_t *bands,
    size_t frame_count,
    size_t bands_per_frame,
    double frames_per_second) {
    return deck && static_cast<SBDeck *>(deck)->setSpectralAnalysis(
        bands, frame_count, bands_per_frame, frames_per_second);
}

int sb_deck_set_audio_detail(
    SBDeckRef deck,
    const uint8_t *heights,
    size_t sample_count,
    double samples_per_second) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setAudioDetail(
        heights, sample_count, samples_per_second);
    instance->requestDisplay();
    return result;
}

int sb_deck_set_audio_detail_for_generation(
    SBDeckRef deck,
    uint64_t generation,
    const uint8_t *heights,
    size_t sample_count,
    double samples_per_second) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setAudioDetail(
        heights, sample_count, samples_per_second, generation);
    if (result) instance->requestDisplay();
    return result;
}

int sb_deck_set_audio_detail_u16_for_generation(
    SBDeckRef deck,
    uint64_t generation,
    const uint16_t *heights,
    size_t sample_count,
    double samples_per_second) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setAudioDetail16(
        heights, sample_count, samples_per_second, generation);
    if (result) instance->requestDisplay();
    return result;
}

int sb_deck_set_audio_detail_polarity_u16_for_generation(
    SBDeckRef deck,
    uint64_t generation,
    const uint16_t *upper_heights,
    const uint16_t *lower_heights,
    size_t sample_count,
    double samples_per_second) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setAudioDetailPolarity16(
        upper_heights, lower_heights, sample_count,
        samples_per_second, generation);
    if (result) instance->requestDisplay();
    return result;
}

int sb_deck_set_audio_detail_polarity_range_u16_i16_for_generation(
    SBDeckRef deck,
    uint64_t generation,
    const uint16_t *upper_heights,
    const uint16_t *lower_heights,
    const int16_t *minimum_values,
    const int16_t *maximum_values,
    size_t sample_count,
    double samples_per_second) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setAudioDetailPolarity16(
        upper_heights, lower_heights, sample_count,
        samples_per_second, generation,
        minimum_values, maximum_values);
    if (result) instance->requestDisplay();
    return result;
}

int sb_deck_set_audio_detail_range_mips_i16_for_generation(
    SBDeckRef deck,
    uint64_t generation,
    const int16_t *minimum_values,
    const int16_t *maximum_values,
    const uint32_t *level_counts,
    const uint32_t *level_divisors,
    size_t level_count,
    size_t base_sample_count,
    double base_samples_per_second) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setAudioDetailRangeMips16(
        minimum_values, maximum_values, level_counts, level_divisors,
        level_count, base_sample_count, base_samples_per_second, generation);
    if (result) instance->requestDisplay();
    return result;
}

int sb_deck_grid_position(
    SBDeckRef deck, double seconds, uint32_t *bar, uint8_t *beat) {
    return deck ? static_cast<SBDeck *>(deck)->gridPosition(seconds, bar, beat) : 0;
}

void sb_deck_set_beat_count_mode(SBDeckRef deck, uint32_t mode) {
    if (!deck) return;
    auto *instance = static_cast<SBDeck *>(deck);
    instance->setBeatCountMode(mode);
    instance->requestDisplay();
}

int sb_deck_set_grid_for_generation(
    SBDeckRef deck, uint64_t generation, const double *beat_seconds,
    const uint8_t *beat_in_bar, size_t beat_count, int pinned) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setGrid(generation, beat_seconds, beat_in_bar, beat_count, pinned != 0);
    if (result) instance->requestDisplay();
    return result;
}

int sb_deck_set_cues(
    SBDeckRef deck,
    const uint32_t *position_millis,
    const uint8_t *kinds,
    const uint8_t *slots,
    const uint8_t *rgb,
    size_t cue_count) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setCues(
        position_millis, kinds, slots, rgb, cue_count);
    instance->requestDisplay();
    return result;
}

int sb_deck_set_session_cue(
    SBDeckRef deck, uint32_t position_millis, int active) {
    if (!deck) return 0;
    auto *instance = static_cast<SBDeck *>(deck);
    const int result = instance->setSessionCue(
        position_millis, active != 0);
    instance->requestDisplay();
    return result;
}

int sb_deck_snapshot(SBDeckRef deck, SBDeckSnapshot *out_snapshot) {
    return deck
        ? static_cast<SBDeck *>(deck)->snapshot(out_snapshot)
        : 0;
}

int sb_deck_has_ended(SBDeckRef deck) {
    return deck && static_cast<SBDeck *>(deck)->hasEnded();
}

uint64_t sb_deck_visual_frame(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->visualFrameNow()
        : 0;
}

uint64_t sb_deck_presented_frame(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->latestPresentedFrame()
        : 0;
}

uint64_t sb_deck_scheduled_frame(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->latestScheduledFrame()
        : 0;
}

uint64_t sb_deck_analysis_sample_count(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->analysisSampleCount()
        : 0;
}

double sb_deck_analysis_sample_rate(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->analysisSampleRate()
        : 0.0;
}

uint64_t sb_deck_detail_sample_count(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->detailSampleCount()
        : 0;
}

double sb_deck_detail_sample_rate(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->detailSampleRate()
        : 0.0;
}

double sb_deck_detail_peak_height(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->detailPeakHeight()
        : 0.0;
}

uint64_t sb_deck_audio_detail_mip_count(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->audioDetailMipCount()
        : 0;
}

uint64_t sb_deck_audio_detail_buffer_bytes(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->audioDetailBufferBytes()
        : 0;
}

uint64_t sb_deck_decode_wait_returns(SBDeckRef deck) {
    return deck ? static_cast<SBDeck *>(deck)->decodeWaitReturns() : 0;
}

uint64_t sb_deck_cue_marker_count(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->cueMarkerCount()
        : 0;
}

double sb_deck_pixels_per_second(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->pixelsPerSecond()
        : 0.0;
}

uint64_t sb_deck_display_callback_count(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->displayCallbackCount()
        : 0;
}

double sb_deck_display_average_fps(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->displayAverageFps()
        : 0.0;
}

double sb_deck_display_max_gap_ms(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->displayMaxGapMs()
        : 0.0;
}

int sb_deck_display_stats(SBDeckRef deck, uint64_t *count,
                          double *average_fps, double *max_gap_ms) {
    if (!deck || !count || !average_fps || !max_gap_ms) {
        return 0;
    }
    const auto statistics = static_cast<SBDeck *>(deck)->displayStatistics();
    *count = statistics.count;
    *average_fps = statistics.averageFps();
    *max_gap_ms = statistics.maxGapNs / 1e6;
    return 1;
}

double sb_deck_presentation_error_mean_ms(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->presentationErrorMeanMs()
        : 0.0;
}

double sb_deck_presentation_error_stddev_ms(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->presentationErrorStdDevMs()
        : 0.0;
}

double sb_deck_presentation_error_max_ms(SBDeckRef deck) {
    return deck
        ? static_cast<SBDeck *>(deck)->presentationErrorMaxMs()
        : 0.0;
}

void sb_deck_reset_display_stats(SBDeckRef deck) {
    if (deck) {
        static_cast<SBDeck *>(deck)->resetDisplayStats();
    }
}

int sb_deck_begin_timing_trace(SBDeckRef deck, uint32_t max_frames) {
    return deck && static_cast<SBDeck *>(deck)->beginTimingTrace(max_frames);
}

int sb_deck_begin_frame_trace(
        SBDeckRef deck,
        uint32_t max_frames,
        uint32_t crop_width_pixels) {
    return deck && static_cast<SBDeck *>(deck)->beginFrameTrace(
        max_frames, crop_width_pixels);
}

int sb_deck_begin_surface_trace(
        SBDeckRef deck,
        uint32_t max_frames,
        uint32_t crop_width_pixels) {
    return deck && static_cast<SBDeck *>(deck)->beginFrameTrace(
        max_frames, crop_width_pixels, true);
}

int sb_deck_frame_trace_status(
        SBDeckRef deck,
        SBDeckFrameTraceStatus *out_status) {
    return deck && static_cast<SBDeck *>(deck)->frameTraceStatus(out_status);
}

int sb_deck_finish_frame_trace(
        SBDeckRef deck,
        const char *utf8_output_directory) {
    return deck && static_cast<SBDeck *>(deck)->finishFrameTrace(
        utf8_output_directory);
}

void sb_deck_cancel_frame_trace(SBDeckRef deck) {
    if (deck) {
        static_cast<SBDeck *>(deck)->cancelFrameTrace();
    }
}

int sb_deck_view_geometry(
        SBDeckRef deck,
        double *parent_width_points,
        double *view_width_points,
        double *drawable_width_pixels) {
    return deck
        ? static_cast<SBDeck *>(deck)->viewGeometry(
            parent_width_points, view_width_points, drawable_width_pixels)
        : 0;
}

}  // extern "C"
