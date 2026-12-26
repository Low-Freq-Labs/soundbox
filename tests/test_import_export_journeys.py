"""Generated songs, encrypted fixture library and two private stock iPod trees."""

from contextlib import closing
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid
import wave

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from desktop import removal_checkpoint as checkpoint
from desktop.app import MainWindow
from desktop.graveyard import GraveyardController
from desktop.ipod_exports import PENDING
from desktop.trees import DEVPATH_ROLE, DEVROLE_ROLE
from soundbox import analysis, analysis_jobs, graveyard, imports, libcache, rekordbox_db
from soundbox import shared_imports, source_truth, stock_ipod, stock_ipod_capture, track_analysis
from soundbox import rekordbox_analysis_store as music, rekordbox_registration_store as registration
from soundbox import rekordbox_removal_plan as removal_plan, rekordbox_removal_store as removal
from soundbox import rekordbox_tags as tags
from soundbox.cache_process import CacheProcess
from soundbox.library import Library
from soundbox.rekordbox_grid import read_grid
from soundbox.rekordbox_write import _connect, _quote, _state
from soundbox.state_repository import StateRepository, read_state
from tests import test_fixture_analysis as packets, test_removal_store as disposal
from tests import test_ipod_target_integration as devices


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate(path):
    """32 seconds of a C major chord with a 120 BPM pulse."""
    rate = 44100
    t = np.arange(rate * 32, dtype=np.float64) / rate
    p = t % 0.5
    beat = 0.75 * np.exp(-p * 35) * np.sin(2 * np.pi * (54 * p + 2 * (1 - np.exp(-55 * p))))
    click = 0.6 * np.exp(-p * 270) * np.sin(2 * np.pi * 5100 * p)
    chord = sum(np.sin(2 * np.pi * f * t) for f in (130.8128, 261.6256, 329.6276, 391.9954))
    mono = 0.52 * beat + 0.43 * click + (0.08 + 0.04 * np.cos(2 * np.pi * t * 2)) * chord
    stereo = np.stack((mono, mono), axis=1)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setframerate(rate)
        out.setsampwidth(2)
        out.writeframes((stereo * 30000).astype("<i2").tobytes())


def complete_native_schema(database):
    """Overlay the native reader schema and writer-shaped analysis rows on the removal fixture."""
    data = packets.InitialFixtureAnalysis()
    data.setUp()
    schema_rows = data.plan()["changes"]
    with closing(_connect(database)) as db:
        for table in ("contentFile", "djmdMixerParam"):
            row = next(c["after"] for c in schema_rows if c["table"] == table)
            columns = [
                _quote(k)
                + " "
                + ("INTEGER" if type(v) is int else "TEXT")
                + (" PRIMARY KEY" if k == "ID" else "")
                for k, v in row.items()
            ]
            db.execute("DROP TABLE " + table)
            db.execute("CREATE TABLE " + _quote(table) + " (" + ",".join(columns) + ")")
        from pyrekordbox.db6 import tables
        from sqlalchemy.schema import CreateTable
        from sqlalchemy.dialects import sqlite

        for table in tables.Base.metadata.sorted_tables:
            if table.name in ("agentRegistry", "djmdContent", "contentFile", "djmdMixerParam"):
                continue
            db.execute("DROP TABLE IF EXISTS " + _quote(table.name))
            db.execute(str(CreateTable(table).compile(dialect=sqlite.dialect())).replace(" NOT NULL", ""))
        stamp = "2026-10-23 00:00:00.000 +00:00"
        db.execute(
            "UPDATE djmdContent SET FileType=11,created_at=?,updated_at=?,FileNameL='song.wav' WHERE ID='1'",
            (stamp, stamp),
        )
        db.execute(
            "INSERT INTO djmdProperty(DBID,DBVersion,DeviceID,created_at,updated_at) VALUES('123','6000',?,?,?)",
            (str(uuid.uuid4()), stamp, stamp),
        )
        for n in range(1, 13):
            for suffix in ("A", "B"):
                db.execute(
                    "INSERT INTO djmdKey(ID,ScaleName,rb_local_deleted,UUID,created_at,updated_at) VALUES(?,?,0,?,?,?)",
                    (
                        str(100 + n + (12 if suffix == "B" else 0)),
                        str(n) + suffix,
                        str(uuid.uuid4()),
                        stamp,
                        stamp,
                    ),
                )
        schema = tags._schema(db)
        before = _state(db)["tables"]

    return schema, before["unknown_table"]


class NativeSongLifecycle(unittest.TestCase):
    def setUp(self):
        case = self.case = disposal.RemovalStore()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.enterContext(patch.object(music, "assert_rekordbox_closed", return_value=None))
        self.enterContext(patch.object(music, "_installed_version", return_value=tags.NATIVE_VERSION))
        from tests.support.native_fixture_reader import fixture_database
        self.database = case.source / "master.db"
        self.enterContext(fixture_database(case.root, self.database))
        schema, self.unknown = complete_native_schema(self.database)
        self.auth = (str(self.database), "123", schema, "0" * 64, True)
        self.app = case.root / "appdata"
        self.app.mkdir(exist_ok=True)
        self.repo = StateRepository(self.app / "library.json")
        self.audio = case.root / "Synthetic pulse in C.wav"
        generate(self.audio)
        self.digest = sha(self.audio)
        self.keep = {p: sha(p) for p in (case.audio, case.resource, case.source / "masterPlaylists6.xml")}

    def read_library(self):
        self.assertTrue(self.database.is_relative_to(self.case.root) and self.database.is_file())
        return rekordbox_db.load_live(self.database, resolve_media_paths=False)

    def sql(self):
        return closing(_connect(self.database, readonly=True))

    def register(self):
        audio, digest, database = self.audio, self.digest, self.database
        repo = self.repo
        observed = imports.observe_import(audio)
        self.assertTrue(observed and observed.current())
        local = imports.new_id()
        record = observed.record
        self.assertEqual(record[imports.AUDIO_SHA256_KEY], digest)
        self.assertEqual(record["time"], 32)
        lib = Library({}, [], str(database), source_kind="rekordbox-db", source_library_id="123")
        imported = {local: record}
        imports.inject(lib, imported, repair_missing=False)
        track = lib.tracks_by_id[local]
        queue = shared_imports.admit([], lib, [track], dict(kind="collection"), dict(automatic=True))
        doc = dict(
            imported=imported,
            title_overrides={},
            artist_overrides={},
            artist_aliases={},
            custom={},
            hidden_tracks={},
            playlist_removals={},
            playlist_additions={},
            settings={shared_imports.KEY: queue},
        )
        repo.save(doc)
        self.assertEqual(read_state(repo.path)["imported"][local], record)
        common = music.shared_root(self.app, database, "123")
        reg = registration.RegistrationStore(registration.RegistrationAuthority(*self.auth), common)
        req = reg.prepare([dict(id=local, path=str(audio), sha256=digest)], operation_id=queue[0]["id"])
        queue[0].update(request=req, media_ready=True)
        shared_imports.validate(queue)
        repo.save(doc)
        out = reg.apply(req)
        self.assertTrue(out[0]["registered"])
        bindings = shared_imports.remember(
            [], [{k: v for k, v in row.items() if k != "registered"} for row in out]
        )
        native = bindings[0]["native_id"]
        ident = bindings[0]["native_uuid"]
        with self.sql() as db:
            self.assertEqual(
                db.execute("SELECT ID,UUID,FolderPath,BPM FROM djmdContent WHERE ID=?", (native,)).fetchone(),
                (native, ident, str(audio), 0),
            )
        doc["settings"].update({shared_imports.KEY: [], shared_imports.BINDINGS: bindings})
        repo.save(doc)

        self.assertFalse(reg.journal.exists())
        return local, bindings, doc

    def analyze_registered(self, local, bindings, doc):
        audio, digest, app = self.audio, self.digest, self.app
        repo = self.repo
        native = bindings[0]["native_id"]
        ident = bindings[0]["native_uuid"]
        library = self.read_library()
        self.assertEqual(set(library.tracks_by_id), {"1", native})
        projected = shared_imports.project(library, bindings, unavailable={})
        track = projected.tracks_by_id[local]
        result = analysis.analyze(projected, track, automatic=True, expected_sha256=digest)
        self.assertEqual(result["sha256"], digest)
        self.assertEqual((result["bpm"], result["key"]), (120.0, "8B"))
        self.assertGreaterEqual(len(result["beats"]), 58)
        doc["settings"]["analysis_results"] = {analysis.result_key(audio): result}
        repo.save(doc)
        saved = analysis.saved_result(read_state(repo.path)["settings"]["analysis_results"], track)
        self.assertEqual(saved["sha256"], digest)
        op = str(uuid.uuid4())
        folder = app / "native-analysis-plans" / op
        authority = music.AnalysisAuthority(*self.auth)
        music.prepare(authority, native, ident, saved, folder, data_root=app, operation_id=op)
        writer = music.AnalysisStore(authority, folder)
        self.assertEqual(writer.apply(), native)
        with self.sql() as db:
            row = db.execute(
                "SELECT djmdContent.BPM,djmdKey.ScaleName FROM djmdContent "
                "JOIN djmdKey ON djmdContent.KeyID=djmdKey.ID WHERE djmdContent.ID=?",
                (native,),
            ).fetchone()
            self.assertEqual(row, (round(result["bpm"] * 100), result["key"]))
            files = db.execute(
                "SELECT rb_local_path,Hash FROM contentFile WHERE ContentID=?", (native,)
            ).fetchall()
        self.assertCountEqual([Path(path).suffix for path, _ in files], [".DAT", ".EXT", ".2EX"])
        for file, md5 in files:
            self.assertTrue(Path(file).is_relative_to(self.case.source / "share"))
            self.assertEqual(hashlib.md5(Path(file).read_bytes()).hexdigest(), md5)
        dat = next(Path(p) for p, _ in files if p.endswith(".DAT"))
        beats = read_grid(dat.read_bytes())
        self.assertEqual(
            [(b.number, b.time_ms, b.tempo) for b in beats],
            [(n, ms, round(tempo * 100)) for n, ms, tempo in result["beats"]],
        )
        self.assertEqual(sha(audio), digest)

        self.assertFalse(writer.journal.exists())
        return [Path(path) for path, _ in files]

    def hide(self, projected, local, doc):
        app, audio, digest, repo = self.app, self.audio, self.digest, self.repo
        result = doc["settings"]["analysis_results"][analysis.result_key(audio)]
        imported = doc["imported"]
        waveforms = track_analysis.analyze_soundfile(audio, result["bpm"])
        self.assertTrue(waveforms)
        cache_record = track_analysis.store(
            app / "track-analysis", local, audio, waveforms, expected_epoch=result["epoch"]
        )
        self.assertTrue(
            cache_record
            and cache_record.is_file()
            and track_analysis.verify_complete(app / "track-analysis", local, audio)
        )
        win = SimpleNamespace(
            lib=projected,
            hidden=set(),
            hidden_dates={},
            _track_analysis_dir=app / "track-analysis",
            player_bar=SimpleNamespace(cancel_analysis_cache_writes=lambda _ids: None),
            _after_track_edit=lambda *_a, **_kw: None,
        )

        def save():
            doc["hidden_tracks"] = dict(win.hidden_dates)
            repo.save(source_truth.stage_scope(doc, projected, previous=projected))
            return True

        win._save_state = save
        win._discard_graveyard_analysis = lambda ids: MainWindow._discard_graveyard_analysis(win, ids)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.assertTrue(MainWindow._delete_tracks(win, [local]))
        self.assertIn(local, read_state(repo.path)["hidden_tracks"])
        self.assertEqual(sha(audio), digest)
        self.assertFalse(cache_record.exists())
        win.settings = read_state(repo.path)["settings"]
        win.imported = imported
        win.tag_controller = SimpleNamespace(verified=True)
        self.assertEqual(GraveyardController.ids(SimpleNamespace(window=win)), {local})

        return win

    def test_import_analyze_hide_and_confirm_removal(self):
        local, bindings, doc = self.register()
        files = self.analyze_registered(local, bindings, doc)
        real = self.read_library()
        projected = shared_imports.project(deepcopy(real), bindings, unavailable={})
        native, ident = bindings[0]["native_id"], bindings[0]["native_uuid"]
        self.assertEqual(projected.tracks_by_id[local].native_id, native)
        win = self.hide(projected, local, doc)
        imported = doc["imported"]
        database, repo, app = self.database, self.repo, self.app
        audio, digest, trash = self.audio, self.digest, self.case.trash
        entries = graveyard.catalog(database, "123", [local], imported=imported, bindings=bindings)
        entry = entries[local]
        self.assertTrue(entry["exists"] and entry["native"]["active"] and (entry["native"]["uuid"] == ident))
        self.assertTrue(entry["canonical"] == str(audio) and entry["size"] == audio.stat().st_size)

        def sandbox_trash(path):
            self.assertTrue(Path(path) == audio and path.parent == self.case.root and (sha(path) == digest))
            destination = trash / path.name
            self.assertFalse(destination.exists())
            path.rename(destination)
            return destination

        dispose = removal.RemovalStore(
            removal.RemovalAuthority(*self.auth, unsynced_accepted=True),
            app,
            trash=sandbox_trash,
            trash_root=trash,
        )
        review = dict(id=str(uuid.uuid4()), source=str(database), library_id="123", ids=[local], error="")
        review["approval"] = removal_plan.selection_approval(projected, [local], entries)
        prepared = dispose.prepare([entry])
        removal_plan.verify_approved_plan(review["approval"], prepared["plan"])
        intent = dict(
            folder=prepared["folder"],
            sha256=prepared["sha256"],
            selection_sha256=removal.confirmation(prepared["plan"]),
            source=str(database),
            library_id="123",
            ids=[local],
            error="",
        )
        baseline = read_state(repo.path)
        baseline["settings"][checkpoint.REVIEW] = [review]
        repo.save(baseline)
        cache = CacheProcess(app)
        cache.start()
        self.addCleanup(cache.close)
        checkpoint_job = checkpoint._Request(
            real, repo, (), source_truth.scope(real), review, intent, None, None, None
        )

        def publish(job):
            patch = checkpoint._prepare(job, cache, None)
            repo.commit_patch(patch.patch, library_cache=patch.payload)

        publish(checkpoint_job)
        self.assertEqual(read_state(repo.path)["settings"][checkpoint.KEY], intent)
        self.assertEqual(sha(audio), digest)
        raw = (Path(intent["folder"]) / "plan.json").read_bytes()
        done = dispose.apply(intent["folder"], intent["sha256"], intent["selection_sha256"])
        self.assertEqual(done["outcome"], "committed")
        self.assertFalse(audio.exists())
        self.assertEqual(sha(trash / audio.name), digest)
        for file in files:
            self.assertFalse(file.exists(), file)
        for path, old in self.keep.items():
            self.assertEqual(sha(path), old, path)
        with self.sql() as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM djmdContent WHERE ID=?", (native,)).fetchone(), (0,)
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM contentFile WHERE ContentID=?", (native,)).fetchone(), (0,)
            )
            self.assertEqual(db.execute("SELECT count(*) FROM djmdContent WHERE ID='1'").fetchone(), (1,))
            self.assertEqual(_state(db)["tables"]["unknown_table"], self.unknown)
        after = self.read_library()
        payload = dict(
            **done, library=after, approved_delete=True, prepared_plan=json.loads(raw), prepared_plan_raw=raw
        )
        publish(replace(checkpoint_job, library=after, kind="ack", result=payload))
        self.assertEqual(set(after.tracks_by_id), {"1"})
        state = read_state(repo.path)
        settings = state["settings"]
        fresh = shared_imports.project(after, bindings, unavailable={})
        imports.inject(fresh, imported, repair_missing=False)
        self.assertEqual(
            graveyard.disposed_ids(fresh, settings, [local], verified=True, imported=imported), {local}
        )
        cold = libcache.load(repo.area.path("libcache.json"))
        self.assertIsNotNone(cold)
        cold = shared_imports.project(cold, bindings, unavailable={})
        imports.inject(cold, imported, repair_missing=False)
        win.lib = cold
        win.settings = settings
        win.tag_controller.verified = False
        self.assertNotIn(local, cold.tracks_by_id)
        self.assertFalse(GraveyardController.ids(SimpleNamespace(window=win)))
        self.assertNotIn(checkpoint.KEY, settings)
        self.assertFalse(settings[checkpoint.REVIEW])
        self.assertEqual(len(settings[graveyard.DISPOSAL_KEY]), 1)

        self.assertFalse(dispose.journal.exists())


class ConcurrentSongImport(unittest.TestCase):
    """Overlap an automatic import with two distinct snapshots of the pre-import library."""

    @classmethod
    def setUpClass(cls):
        devices.NativeTargetIntegration.setUpClass()
        cls.addClassCleanup(devices.NativeTargetIntegration.tearDownClass)

    def setUp(self):
        case = self.case = devices.NativeTargetIntegration()
        self.addCleanup(case.doCleanups)
        case.setUp()
        window = self.window = case.window
        # This fixture normally silences unrelated automatic analysis. Exercise the real workers here.
        window._resume_analysis_jobs = MainWindow._resume_analysis_jobs.__get__(window)
        window.settings["analysis"] = {**analysis.DEFAULTS, "automatic": True}
        window.settings["auto_artwork"] = False
        for module in ("desktop.cdj", "desktop.workers", "desktop.usb_settings"):
            case.enterContext(
                patch(module + ".device_facts", side_effect=lambda path, **kw: case.facts[str(path)])
            )
        window.resize(1300, 850)
        window.show()
        case.app.processEvents()
        tokens = {path: Path(path).stat().st_dev for path in case.paths}
        window._mount_snapshot = tuple(
            (path, tokens[path], 0, f"/dev/disk9{i}s1") for i, path in enumerate(case.paths)
        )
        window._on_devices_scanned(
            [(Path(path).name, path, 6000, 0, window._device_profiles[path]) for path in case.paths],
            mount_tokens=tokens,
        )
        self.audio = case.fixture.sources.resolve() / "Synthetic pulse in C.wav"
        generate(self.audio)
        self.digest = sha(self.audio)
        ready = []
        for path in case.paths:
            case.manager.read(path, window._device_profiles[path], after_result=ready.append)
        case.until(lambda: len(ready) == 2)
        self.assertEqual(ready, [None, None])
        self.select_device(case.paths[0])

    def click(self, tree, item):
        tree.scrollToItem(item)
        self.case.app.processEvents()
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, tree.visualItemRect(item).center())
        self.case.app.processEvents()

    def select_device(self, path):
        tree = self.window.device_tree
        items = (tree.topLevelItem(i) for i in range(tree.topLevelItemCount()))
        item = next(i for i in items if i.data(0, DEVPATH_ROLE) == path and not i.data(0, DEVROLE_ROLE))
        self.click(tree, item)
        self.assertEqual(self.window._current_device_path, path)
        self.window._set_device_tab(1)

    def collection(self):
        tree = self.window.sb_tree
        self.click(tree, tree.topLevelItem(0))
        self.assertEqual(self.window._view_key, "sb:Collection")
        self.assertTrue(self.window.table.isVisible())

    def test_import_during_plan_and_copy(self):
        case = self.case
        first, second = case.paths
        entered, releases = case._held_actual_native_copies()
        plan = stock_ipod.plan_stock_ipod_sync

        def hold_plan(*args, **kwargs):
            result = plan(*args, **kwargs)
            if args[2] == first:
                entered[first].set()
                self.assertTrue(releases[first].wait(12))
            return result

        case.enterContext(patch.object(stock_ipod, "plan_stock_ipod_sync", side_effect=hold_plan))
        self.run_import(entered[first], entered[second], "_stock_plan_worker")

    def test_import_during_readback_and_copy(self):
        case = self.case
        first, second = case.paths
        entered, releases = case._held_actual_native_copies()
        releases[first].set()
        capture = stock_ipod_capture.capture_stock_ipod_native
        reading, resume = Event(), Event()
        case.releases.append(resume)

        def hold_readback(*args, **kwargs):
            result = capture(*args, **kwargs)
            if case.manager.get(first)._device_finalization_refreshing:
                reading.set()
                self.assertTrue(resume.wait(12))
            return result

        case.enterContext(
            patch.object(stock_ipod_capture, "capture_stock_ipod_native", side_effect=hold_readback)
        )
        self.run_import(reading, entered[second], "_stock_view_worker")

    def run_import(self, first_ready, second_ready, first_worker):
        from clickwheel.ipod import read_ipod

        case, window = self.case, self.window
        first, second = case.paths
        initial = set(window.lib.tracks_by_id)
        for path in case.paths:
            window._begin_stock_ipod_sync(path, [case.fixture.playlist])
        case.until(lambda: first_ready.is_set() and second_ready.is_set())

        def assert_overlap():
            self.assertTrue(getattr(case.manager.get(first), first_worker).isRunning())
            self.assertTrue(case.manager.get(second)._stock_commit_worker.isRunning())
            self.assertTrue(all(window._device_operation_owned(path) for path in case.paths))
            self.assertEqual(len(window._device_export_footer.live), 2)

        assert_overlap()
        self.select_device(second)
        self.collection()
        gui = get_ident()
        analyze = analysis.analyze
        threads = []

        def observe_analysis(*args, **kwargs):
            threads.append(get_ident())
            return analyze(*args, **kwargs)

        case.enterContext(patch.object(analysis, "analyze", side_effect=observe_analysis))
        window._import_files([str(self.audio)])
        case.until(lambda: len(set(window.lib.tracks_by_id) - initial) == 1)
        (tid,) = set(window.lib.tracks_by_id) - initial
        case.until(lambda: getattr(window, "_analysis_worker", None) is not None or bool(threads))
        self.select_device(first)
        self.collection()
        key = analysis.result_key(self.audio)
        case.until(
            lambda: (
                window.settings.get("analysis_results", {}).get(key, {}).get("key")
                and not window.settings.get(analysis_jobs.KEY)
            )
        )
        self.assertTrue(threads)
        self.assertNotIn(gui, threads)
        state = read_state(window._data_file)
        record = state["settings"]["analysis_results"][key]
        self.assertEqual(record["sha256"], self.digest)
        self.assertEqual((record["bpm"], record["key"]), (120.0, "8B"))
        self.assertGreaterEqual(len(record["beats"]), 58)
        self.assertEqual(state["imported"][tid][imports.AUDIO_SHA256_KEY], self.digest)
        self.assertTrue(track_analysis.verify_complete(window._track_analysis_dir, tid, self.audio))
        case.until(
            lambda: any(
                row["id"] == tid and row["bpm"] == "120.00" and row["key"] == "8B"
                for row in window.model._rows
            )
        )
        self.assertEqual(len(state["settings"][PENDING]), 2)
        assert_overlap()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.assertTrue(window._delete_tracks([tid]))
        self.assertIn(tid, read_state(window._data_file)["hidden_tracks"])
        self.assertFalse(track_analysis.verify_complete(window._track_analysis_dir, tid, self.audio))
        self.assertEqual(sha(self.audio), self.digest)
        assert_overlap()

        for event in case.releases:
            event.set()
        case.until(
            lambda: all(
                target.request is None and not target.busy for target in case.manager.targets.values()
            )
        )
        self.assertEqual(window._view_key, "sb:Collection")
        self.assertTrue(window.table.isVisible())
        saved = read_state(window._data_file)
        self.assertFalse(saved["settings"].get(PENDING))
        self.assertEqual(saved["settings"]["analysis_results"][key], record)
        self.assertIn(tid, saved["hidden_tracks"])
        self.assertNotIn(tid, [row["id"] for row in window.model._rows])
        self.assertEqual(case.messages, [])
        for path in case.paths:
            target = case.manager.get(path)
            self.assertEqual(target.native_session.copied_media, 1)
            self.assertEqual(target.result.copied_tracks, 1)
            self.assertIn(case.fixture.playlist.name, [p["Title"] for p in read_ipod(path)["mhlp"]])
