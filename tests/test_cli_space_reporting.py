"""CLI success reflects the guarded exporter, not free space after copying."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from soundbox import cli
from soundbox.library import Library, Playlist
from soundbox.report import PlaylistReport,SyncReport
from tests.support.library import write_xml
from soundbox import manifest


class CliSpaceReporting(unittest.TestCase):
    def test_completed_export_is_not_reported_as_aborted_when_remaining_space_is_low(self):
        with tempfile.TemporaryDirectory() as area:
            target=Path(area)
            args=SimpleNamespace(dry_run=False,xml='generated.xml',playlists=None,
                target=str(target),layout='tree',derive_artists=False,clean=False)
            library=Library({},[Playlist('Generated',[])],'generated.xml')
            report=SyncReport(dry_run=False,bytes_to_copy=100)
            completed=[]
            def export(*args,**kwargs):
                (target/'export-finished').write_text('complete')
                completed.append(True)
                return report
            with mock.patch.object(cli.rekordbox_xml,'load',return_value=library), \
                    mock.patch.object(cli.sync_mod,'run',side_effect=export), \
                    mock.patch('shutil.disk_usage',return_value=SimpleNamespace(free=50)), \
                    redirect_stdout(io.StringIO()) as output:
                result=cli._cmd_sync(args)
            self.assertEqual(result,0)
            self.assertEqual(completed,[True])
            self.assertTrue((target/'export-finished').exists())
            self.assertNotIn('Aborting before copy',output.getvalue())
            self.assertIn('Total data copied',output.getvalue())


class CliConflictReporting(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source=root/'source';self.source.mkdir();self.target=root/'USB'
        self.first=self.source/'first.wav';self.first.write_bytes(b'AAAA')
        self.second=self.source/'second.wav';self.second.write_bytes(b'BBBBBB')
        self.xml=self.source/'library.xml'
        write_xml(self.xml,[('1','First','Artist',self.first),('2','Second','Artist',self.second)],['1','2'])
        self.args=SimpleNamespace(dry_run=False,xml=str(self.xml),playlists=None,target=str(self.target),
                                  layout='tree',derive_artists=False,clean=True)
        self.audio=self.target/'Music/Artist/First/First.wav'
        self.playlist=self.target/'Playlists/SETS/My Set.m3u8'

    def run_cli(self):
        with redirect_stdout(io.StringIO()) as output:result=cli._cmd_sync(self.args)
        return result,output.getvalue()

    def test_audio_conflict_preserves_equal_size_foreign_file_and_omits_its_playlist_reference(self):
        self.audio.parent.mkdir(parents=True);self.audio.write_bytes(b'ZZZZ');entity=self.audio.stat().st_ino
        with mock.patch.object(cli.sync_mod,'clean_applefiles') as clean:code,text=self.run_cli()
        self.assertEqual(code,1);clean.assert_not_called()
        self.assertEqual(self.audio.read_bytes(),b'ZZZZ');self.assertEqual(self.audio.stat().st_ino,entity)
        lines=self.playlist.read_text().splitlines()
        self.assertNotIn('/Music/Artist/First/First.wav',lines)
        self.assertIn('/Music/Artist/Second/Second.wav',lines)
        self.assertIn('# INCOMPLETE:',self.playlist.read_text())
        self.assertIn('Export incomplete',text)
        self.assertNotIn('/Music/Artist/First/First.wav',manifest.load(self.target)['files'])
        self.assertEqual(self.first.read_bytes(),b'AAAA')

    def test_unowned_playlist_conflict_returns_failure_without_claiming_it_was_written(self):
        self.playlist.parent.mkdir(parents=True);self.playlist.write_bytes(b'user playlist')
        entity=self.playlist.stat().st_ino
        with mock.patch.object(cli.sync_mod,'clean_applefiles') as clean:code,text=self.run_cli()
        self.assertEqual(code,1);clean.assert_not_called()
        self.assertEqual(self.playlist.read_bytes(),b'user playlist');self.assertEqual(self.playlist.stat().st_ino,entity)
        self.assertIn('Playlist file written: (none)',text)
        self.assertNotIn('/Playlists/SETS/My Set.m3u8',manifest.load(self.target)['files'])

    def test_retry_after_user_resolves_generated_collision_exports_all_correct_payloads(self):
        self.audio.parent.mkdir(parents=True);self.audio.write_bytes(b'foreign')
        self.assertEqual(self.run_cli()[0],1)
        self.audio.unlink()  # Only the generated fixture's user-resolved obstruction.
        code,text=self.run_cli();self.assertEqual(code,0);self.assertNotIn('Export incomplete',text)
        self.assertEqual(self.audio.read_bytes(),self.first.read_bytes())
        self.assertIn('/Music/Artist/First/First.wav',self.playlist.read_text().splitlines())
        self.assertNotIn('INCOMPLETE',self.playlist.read_text())

    def test_dry_run_reports_collision_without_any_target_mutation(self):
        self.audio.parent.mkdir(parents=True);self.audio.write_bytes(b'foreign')
        before={path.relative_to(self.target):path.read_bytes() for path in self.target.rglob('*') if path.is_file()}
        self.args.dry_run=True;self.assertEqual(self.run_cli()[0],1)
        self.assertEqual({path.relative_to(self.target):path.read_bytes() for path in self.target.rglob('*') if path.is_file()},before)
        self.assertFalse(self.playlist.exists());self.assertFalse(manifest.manifest_path(self.target).exists())

    def test_every_incomplete_report_returns_failure_before_cleanup(self):
        for kind in ('missing','errors','conflicts','cancelled'):
            with self.subTest(kind=kind):
                row=PlaylistReport('Generated');report=SyncReport(False,playlists=[row])
                if kind=='cancelled':report.cancelled=True
                else:setattr(row,kind,['generated failure'] if kind=='errors' else 1)
                with mock.patch.object(cli.sync_mod,'run',return_value=report), \
                        mock.patch.object(cli.sync_mod,'clean_applefiles') as clean:
                    self.assertEqual(self.run_cli()[0],1)
                clean.assert_not_called()
