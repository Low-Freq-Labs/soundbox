"""Measured device presentation; final readback alone owns completion."""
from typing import NamedTuple


class PhaseProgress(NamedTuple):
    message: str
    value: int | None
    unit: str


class IpodExportProgress:
    """One measured transaction; only completed refresh may publish 100%."""

    def __init__(self, *, dual=False):
        self.dual = dual
        self.value = 0
        self.exporting = False
        self.song = 0
        self.total = 0
        self.name = ''
        self.finalizing = False
        self.job_completed = 0
        self.job_weight = 1
        self.batch_weight = 1

    def configure_job(self, completed, weight, total):
        self.job_completed = max(0, completed)
        self.job_weight = max(0, weight)
        self.batch_weight = max(1, total)

    def _export_value(self, local):
        fraction = max(0, min(830, local - 160)) / 830
        return 160 + round(830 * (self.job_completed + self.job_weight * fraction) / self.batch_weight)

    def observe(self, stage, done, total, label):
        if type(done) is not int or type(total) is not int or done < 0 or total < 0:
            return None
        fraction = min(done, total) / total if total else 0
        value = self.value
        if stage == ('iPod planning' if self.dual else 'iTunes planning') and not self.exporting:
            value = round(150 * (self.job_completed + self.job_weight * fraction) / self.batch_weight)
        elif stage == 'iPod song' and 0 < done <= total:
            self.exporting = True
            self.song, self.total, self.name = done, total, label
            value = self._export_value(160 + round(780 * (done - 1) / total))
        elif stage == 'iPod song work' and self.total:
            value = self._export_value(160 + round(780 * (self.song - 1 + fraction) / self.total))
        elif stage == 'iPod song verified' and total:
            value = self._export_value(160 + round(780 * fraction))
        elif self.exporting and stage in {'iTunes artwork', 'iTunes database', 'iTunes cleanup'}:
            self.finalizing = not self.name
            base, span = {'iTunes artwork': (940, 30), 'iTunes database': (970, 10),
                          'iTunes cleanup': (980, 10)}[stage]
            value = self._export_value(base + round(span * fraction))
        self.value = max(self.value, min(990, value))
        return self.caption()

    def caption(self):
        if self.exporting and self.name:
            return f'{self.song}/{self.total} {self.name}'
        return 'Finalizing' if self.finalizing else 'Planning iPod'

    def begin_export(self):
        self.exporting = True


class CopySample(NamedTuple):
    copied: int
    bytes_per_second: float | None


class CopyAverage:
    """One worker's measured copy deltas and event-driven display cadence.

    A CDJ plan publishes each path once in one ordered worker stream. Its
    current-file counter can repeat or reset without recounting prior bytes.
    Source acquisition, checks and publication acknowledgements are not bytes.
    """
    def __init__(self):
        self.copied=0;self.started=None;self.last_sample=None
        self._label=None;self._high_water=0

    def observe(self,label,done,now):
        if self.started is None:self.started=now
        if label!=self._label:self._label=label;self._high_water=0
        self.copied+=max(0,done-self._high_water)
        self._high_water=max(self._high_water,done)

    def sample(self,now,*,force=False):
        if self.started is None:return None
        if not force and self.last_sample is not None and now-self.last_sample<0.5:return None
        self.last_sample=now;elapsed=now-self.started
        return CopySample(self.copied,self.copied/elapsed if elapsed>=1 else None)


_STOCK_PHASES = {
    'iTunes planning': ('Preparing iPod', 0, 150, 'checks'),
    'Checking iPod files': ('Checking iPod', 150, 100, 'items'),
    'iTunes media': ('Copying songs', 250, 400, 'bytes'),
    'iTunes copying': ('Copying songs', 250, 400, 'work_bytes'),
    'iTunes verifying': ('Copying songs', 250, 400, 'work_bytes'),
    'iTunes artwork': ('Updating artwork', 650, 100, 'bytes'),
    'iTunes database': ('Saving iPod library', 750, 30, 'steps'),
    'iTunes cleanup': ('Finishing iPod', 780, 20, 'items'),
}


def stock_phase_progress(stage, done, total):
    """Map completed phase units; source bytes expose detail without advancing."""
    if type(done) is not int or type(total) is not int or done < 0 or total < 0:
        return None
    if stage == 'Acquiring source':
        return PhaseProgress('Preparing source', None, 'bytes')
    if stage == 'Waiting for cloud source':
        return PhaseProgress('Waiting for cloud source', None, 'retries')
    phase = _STOCK_PHASES.get(stage)
    if phase is None:return None
    message, base, span, unit = phase
    value = base + span * min(done, total) // total if total else None
    return PhaseProgress(message, value, unit)
