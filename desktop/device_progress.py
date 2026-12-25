"""Measured device presentation; final readback alone owns completion."""
from typing import NamedTuple


class PhaseProgress(NamedTuple):
    message: str
    value: int | None
    unit: str


class IpodExportProgress:
    """One measured transaction; only completed refresh may publish 100%."""

    PLAN_END = 100
    SONG_START = 110
    SONG_END = 990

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
        span = 990 - self.SONG_START
        work = max(0, min(span, local - self.SONG_START))
        return self.SONG_START + round((span * self.job_completed + self.job_weight * work) / self.batch_weight)

    @classmethod
    def song_value(cls, fraction, *, verified=False):
        # The last file can report all bytes before its verification callback.
        if verified and fraction >= 1:
            return cls.SONG_END
        return min(cls.SONG_END - 1, cls.SONG_START + round((cls.SONG_END - cls.SONG_START) * fraction))

    def observe(self, stage, done, total, label):
        if type(done) is not int or type(total) is not int or done < 0 or total < 0:
            return None
        fraction = min(done, total) / total if total else 0
        value = self.value
        if stage == ('iPod planning' if self.dual else 'iTunes planning') and not self.exporting:
            if done and total:
                # Show the first completed check even for a multi-thousand-song selection.
                share = (self.job_completed + self.job_weight * fraction) / self.batch_weight
                value = max(10, int(self.PLAN_END * share))
        elif stage == 'iPod song' and 0 < done <= total:
            self.exporting = True
            self.song, self.total, self.name = done, total, label
            value = self._export_value(self.song_value((done - 1) / total))
        elif stage == 'iPod song work' and self.total:
            value = self._export_value(self.song_value((self.song - 1 + fraction) / self.total))
        elif stage == 'iPod song verified' and total:
            value = self._export_value(self.song_value(fraction, verified=True))
        elif self.exporting and not self.total and stage in {'iTunes artwork', 'iTunes database', 'iTunes cleanup'}:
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


class IpodPendingCounts:
    """Measured pending media, separate from the last committed catalog.

    Construction examines one immutable plan. Observation consumes existing
    worker events only; neither path opens catalogs, media or artwork.
    """
    def __init__(self, target, mount_identity, identity_key, steps, unmeasured, artwork_names,
                 planned, committed):
        self.target = str(target)
        self.mount_identity = mount_identity
        self.identity_key = identity_key
        self.steps = tuple(steps)
        self.artwork_names = frozenset(artwork_names)
        self.planned = planned
        self.committed = committed
        self.activity = 'Preparing export'
        self._started = None
        self._verified = set()
        self._new = {name:set() for name in ('managed', 'itunes', 'rockbox')}
        self._updates = {name:set() for name in self._new}
        self._verified_new = {name:set() for name in self._new}
        self._verified_updates = {name:set() for name in self._new}
        self.unmeasured = frozenset(unmeasured)
        self._recovery = {path: (kind, name) for kind, path, _, name in unmeasured}
        for kind, path, updated, _name in (*self.steps, *unmeasured):
            bucket = self._updates if updated else self._new
            bucket[kind].add(path)
            bucket['managed'].add((kind, path))

    @classmethod
    def for_display(cls, plan):
        """Keep optional page counts independent of writer admission and verification."""
        import logging
        try:
            return cls.from_plan(plan)
        except Exception:
            logging.getLogger('soundbox').exception('Could not display pending iPod counts')
            return None

    @classmethod
    def from_plan(cls, plan):
        """Capture actual audio ordering once, without parsing rendered native bytes."""
        import json
        from pathlib import Path
        from soundbox.manifest import composite_library_counts
        dual = hasattr(plan, 'stock')
        stock = plan.stock if dual else plan
        steps = []
        unmeasured = []
        artwork_names = set()
        if dual:
            for updated, items in ((False, plan.media_copies), (True, plan.file_rewrites)):
                for item in items:
                    if item.kind == 'rockbox-media':
                        steps.append(('rockbox', str(item.relative_path), updated, item.source.name))
            after = json.loads(plan.manifest_payload)
            for item in plan.file_adoptions:
                if item.kind == 'rockbox-media':
                    path = item.relative_path.as_posix()
                    source = after['files']['/' + path].get('source', path)
                    unmeasured.append(('rockbox', path, False, Path(source).name))
            artwork_names.update(Path(item.relative_path).name for item in plan.artwork_copies)
            before = json.loads(plan.manifest_payload_before) if plan.manifest_payload_before else None
            def counts(value):
                if value is None:
                    return dict(managed=0, itunes=0, rockbox=0, playlists=0)
                result = composite_library_counts(value)
                return dict(managed=result.managed_tracks, itunes=result.stock_visible_tracks,
                            rockbox=result.rockbox_only_tracks, playlists=result.managed_playlists)
            planned, committed = counts(after), counts(before)
        else:
            planned = dict(managed=None, itunes=stock.final_track_count, rockbox=None,
                           playlists=len(stock.playlist_names))
            committed = dict(managed=None, itunes=stock.existing_track_count, rockbox=None, playlists=None)
        for updated, items in ((False, stock.copies), (True, stock.rewrites)):
            steps.extend(('itunes', str(item.relative_path), updated, item.source.name) for item in items)
        unmeasured.extend(('itunes', str(item.relative_path), False, item.source.name)
                          for item in stock.adoptions)
        return cls(plan.target, plan.target_mount_identity, stock.identity_key,
                   steps, unmeasured, artwork_names, planned, committed)

    def observe(self, stage, done, total, label):
        """Return whether a displayed count/activity changed; duplicates are harmless."""
        before = (self.activity, len(self._verified))
        if stage in {'iPod recovery verified', 'iPod recovery copy'}:
            if label not in self._recovery or type(done) is not int or not 1 <= done <= len(self.steps) + 1:
                return False
            kind, name = self._recovery.pop(label)
            if stage == 'iPod recovery verified':
                self._verified_new[kind].add(label)
                self._verified_new['managed'].add((kind, label))
                return True
            step = ('rockbox', label, False, name)
            self.steps = self.steps[:done - 1] + (step,) + self.steps[done - 1:]
        elif stage == 'iPod song':
            if (type(done) is int and type(total) is int and total == len(self.steps)
                    and 0 < done <= total and label == self.steps[done - 1][3]):
                self._started = done - 1
                self.activity = 'Copying songs'
        elif stage == 'iPod song verified':
            index = done - 1 if type(done) is int else -1
            if (index == self._started and 0 <= index < len(self.steps)
                    and type(total) is int and total == len(self.steps) and label == self.steps[index][3]
                    and index not in self._verified):
                self._verified.add(index)
                kind, path, updated, _name = self.steps[index]
                bucket = self._verified_updates if updated else self._verified_new
                bucket[kind].add(path)
                bucket['managed'].add((kind, path))
                self.activity = 'Songs verified · catalogs not yet saved'
        elif stage in {'Copying to device', 'Verifying device copy'} and label in self.artwork_names:
            self.activity = ('Copying Rockbox artwork' if stage == 'Copying to device'
                             else 'Verifying Rockbox artwork')
        elif stage in {'iTunes artwork', 'iTunes database', 'iTunes cleanup',
                       'Acquiring source', 'Waiting for cloud source'}:
            self.activity = {'iTunes artwork':'Updating iTunes artwork',
                             'iTunes database':'Saving iTunes catalog',
                             'iTunes cleanup':'Finalizing iPod',
                             'Acquiring source':'Preparing next song',
                             'Waiting for cloud source':'Waiting for cloud source'}[stage]
        return before != (self.activity, len(self._verified))

    def rows(self):
        """Small detached dashboard scalars; no progress is reported as committed."""
        rows = [('Export activity', self.activity)]
        for kind, caption in (('managed', 'Pending managed tracks'),
                              ('itunes', 'Pending iTunes tracks'),
                              ('rockbox', 'Pending Rockbox-only tracks')):
            if kind == 'rockbox' and self.planned[kind] is None:
                continue
            new = len(self._new[kind])
            updates = len(self._updates[kind])
            verified_new = len(self._verified_new[kind])
            verified_updates = len(self._verified_updates[kind])
            rows.append((caption, f'{verified_new}/{new} new verified · '
                         f'{verified_updates}/{updates} updates verified · not yet saved'))
        total = self.planned['playlists']
        rows.append(('Pending playlist catalog', f'{total} planned · awaiting catalog readback'
                     if total is not None else 'Awaiting catalog readback'))
        return tuple(rows)
