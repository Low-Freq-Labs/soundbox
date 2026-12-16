"""Measured audio publication shared by stock and composite iPod commits."""
from pathlib import Path

from .operation_control import phase_progress


class IpodSongProgress:
    """Count actual audio copies/rewrites; retained files and cleanup are not songs."""

    def __init__(self, total: int):
        self.total = total
        self.done = 0
        self.name = ''

    def start(self, source: Path) -> None:
        self.name = source.name
        phase_progress('iPod song', self.done + 1, self.total, self.name)

    def work(self, phase: str, done: int, total: int) -> None:
        # Both transfer and destination verification are real work. No extra IO
        # or timer advances this metric; the final entity check still owns done.
        measured = done + (total if phase == 'verifying' else 0)
        phase_progress('iPod song work', measured, 2 * total, '')

    def finish(self) -> None:
        self.done += 1
        phase_progress('iPod song verified', self.done, self.total, self.name)
