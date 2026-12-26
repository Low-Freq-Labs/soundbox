"""Confine the real native reader and its worker to a generated library tree."""
from contextlib import contextmanager
from pathlib import Path
import sys
from unittest.mock import patch


@contextmanager
def fixture_database(root: Path, source: Path):
    import pyrekordbox.config as config
    import pyrekordbox.db6.database as database
    from soundbox import rekordbox_db

    root = root.resolve(strict=True)
    original = rekordbox_db.load_live

    def checked(path):
        if not path or not Path(path).is_absolute() or not Path(path).resolve().is_relative_to(root):
            raise ValueError("Outside the generated library tree")
        return Path(path)

    def load(path=None, **kwargs):
        return original(checked(path), **kwargs)

    # The ORM queries configuration and running processes even for an
    # explicit snapshot. Keep its real encrypted connection and row readers.
    settings = {"db_path": str(checked(source))}
    with (
        patch.object(config, "update_config", side_effect=AssertionError("Unexpected configuration discovery")),
        patch.object(database, "get_config", return_value=settings),
        patch.object(database, "get_rekordbox_pid", return_value=None),
        patch.object(rekordbox_db, "load_live", load),
    ):
        yield


@contextmanager
def fixture_readers(root: Path, source: Path):
    from soundbox import native_reader_process
    from soundbox.worker_process import WorkerProcess

    reader = native_reader_process.NativeReaderProcess
    command = (sys.executable, str(Path(__file__).resolve()), str(root), str(source))

    def create(directory):
        process = WorkerProcess("native-read", directory, command=command)
        return reader(directory, process=process)

    with fixture_database(root, source), patch.object(native_reader_process, "NativeReaderProcess", create):
        yield create


if __name__ == "__main__":
    import runpy

    project = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(project))

    if sys.argv[3:5] != ["--soundbox-worker", "native-read"]:
        raise SystemExit(2)
    with fixture_database(Path(sys.argv[1]), Path(sys.argv[2])):
        # Retain the real helper entry point, including its pre-Qt dispatch.
        del sys.argv[1:3]
        runpy.run_path(str(project / "soundbox_app.py"), run_name="__main__")
