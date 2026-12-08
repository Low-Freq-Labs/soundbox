"""Qt audio decoding for canonical analysis, separate from playback and views.

Worker callers own cancellation and publication; this decoder returns analysis
or a compact imported-waveform supplement without changing source audio.
"""
from __future__ import annotations

from PySide6.QtCore import QThread, QUrl


def qt_detail_peaks(path: str, checkpoint=None, *, supplement=False) -> dict | None:
    """Full V5 analysis or a compact native-rate AAC/ALAC supplement.

    Signed stereo PCM is fed to the same streaming analyzer as WAV/AIFF/
    MP3/FLAC, so player-only set rips retain channel-safe waveform geometry,
    24-band RGB, and beat-grid data. They remain explicitly ineligible for CDJ
    export.
    """
    from PySide6.QtCore import (
        QCoreApplication, QElapsedTimer, QEventLoop, QTimer,
    )
    from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat
    import numpy as np
    from soundbox.track_analysis import StreamingAnalyzer

    if (QThread.currentThread().isInterruptionRequested()
            or (checkpoint is not None and not checkpoint())):
        return None
    dec = QAudioDecoder()
    fmt = QAudioFormat()
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
    fmt.setChannelCount(2)
    # 24,576 Hz gives the ultra tier exactly four PCM samples per 6,144 Hz
    # envelope row while retaining enough bandwidth for useful RGB analysis.
    fmt.setSampleRate(24576)
    if not supplement:
        dec.setAudioFormat(fmt)
    # Compact imports retain the decoder's native rate and channels. Only
    # their signed 1-ms extrema are computed; no FFT/filter bank or resampling.
    dec.setSource(QUrl.fromLocalFile(str(path)))

    loop = QEventLoop()
    failed: list[str] = []
    done: list[int] = []
    from soundbox.waveform_detail import DetailSupplement
    analyzer: list = []

    def make_analyzer(rate):
        return DetailSupplement(int(rate)) if supplement else StreamingAnalyzer(float(rate))
    pending: list = []
    pending_samples = [0]
    drain_scheduled = [False]
    chunk_samples = 24_576

    def finish():
        if not done:
            done.append(1)
        loop.quit()

    def feed_pending(force: bool = False):
        if not pending or (not force and pending_samples[0] < chunk_samples):
            return True
        if checkpoint is not None and not checkpoint():
            finish()
            return False
        values = (
            pending[0] if len(pending) == 1
            else np.concatenate(pending))
        pending.clear()
        pending_samples[0] = 0
        if not analyzer:
            analyzer.append(make_analyzer(24576.0))
        if supplement:
            analyzer[0].feed(values)
        else:
            analyzer[0].feed(values, owned=True)
        return checkpoint is None or checkpoint()

    def drain():
        drain_scheduled[0] = False
        if QThread.currentThread().isInterruptionRequested():
            finish()
            return
        if checkpoint is not None and not checkpoint():
            finish()
            return
        # Consume at most one analysis chunk per event-loop turn. This bounds
        # GIL ownership and lets playback, cancellation, and power-policy
        # changes preempt an hour-long AAC/ALAC decode.
        while dec.bufferAvailable() and pending_samples[0] < chunk_samples:
            buf = dec.read()
            f = buf.format()
            n = buf.byteCount()
            try:
                raw = bytes(buf.constData())[:n]
            except AttributeError:
                raw = bytes(buf.data())[:n]
            sf = f.sampleFormat()
            if sf == QAudioFormat.SampleFormat.Float:
                values = np.frombuffer(raw, dtype=np.float32)
            elif sf == QAudioFormat.SampleFormat.Int16:
                values = (
                    np.frombuffer(raw, dtype=np.int16).astype(np.float32)
                    / 32768.0
                )
            elif sf == QAudioFormat.SampleFormat.Int32:
                values = (
                    np.frombuffer(raw, dtype=np.int32).astype(np.float32)
                    / 2147483648.0
                )
            else:
                values = (
                    np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128
                ) / 128.0
            channels = max(1, f.channelCount())
            if channels > 1:
                values = values.reshape(-1, channels)
            if not analyzer:
                analyzer.append(make_analyzer(f.sampleRate() or 24576))
            pending.append(np.asarray(values, dtype=np.float32))
            pending_samples[0] += len(values)
        if not feed_pending():
            return
        if dec.bufferAvailable() and not drain_scheduled[0]:
            drain_scheduled[0] = True
            QTimer.singleShot(0, drain)

    def decoder_finished():
        drain()
        feed_pending(force=True)
        finish()

    dec.bufferReady.connect(drain)
    dec.finished.connect(decoder_finished)
    dec.error.connect(lambda *_: (failed.append(dec.errorString()), finish()))
    # Set rips can be hours long. Shutdown interruption and synchronous decoder
    # errors are the real cancellation paths; this is only a last-resort guard
    # against a backend that neither finishes nor errors.
    timeout = QTimer(dec)
    timeout.setSingleShot(True)
    timeout.timeout.connect(lambda: (failed.append("decode timeout"), finish()))
    timeout.start(6 * 60 * 60 * 1000)
    dec.start()
    if not done and dec.error() == QAudioDecoder.Error.NoError:
        loop.exec()
    timeout.stop()
    dec.stop()
    elapsed = QElapsedTimer()
    elapsed.start()
    while dec.isDecoding() and elapsed.elapsed() < 2000:
        QCoreApplication.processEvents()
        QThread.msleep(5)
    drain()
    feed_pending(force=True)
    if (failed or not analyzer or QThread.currentThread().isInterruptionRequested()
            or (checkpoint is not None and not checkpoint())):
        return None
    if supplement:
        minimum, maximum = analyzer[0].finish()
        return {"detail_minimum_values": minimum,
                "detail_maximum_values": maximum,
                "timeline_sample_rate": analyzer[0].rate} if minimum else None
    result = analyzer[0].finish()
    if not result:
        return None
    return result


