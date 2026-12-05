"""Independent full-row inspection oracle on generated local catalogs only."""
import base64
import json
from pathlib import Path
import re
import tempfile
import unittest
import zlib

from soundbox.cdj_usb import DATABASE_FILES, run_renderer


ROOT = Path(__file__).resolve().parents[1]


class CdjInspectProjection(unittest.TestCase):
    def setUp(self):
        self.area = tempfile.TemporaryDirectory(prefix='soundbox-inspect-projection-')
        self.addCleanup(self.area.cleanup)
        self.root = Path(self.area.name).resolve()
        request = self.root / 'initialize.json'
        request.write_text(json.dumps({'name': 'Generated projection'}))
        self.catalog = self.root / 'catalog'
        run_renderer('initialize', self.root, request, self.catalog)
        self.database = self.catalog / DATABASE_FILES[2]
        from sqlcipher3 import dbapi2 as sqlcipher
        # This is the pinned offline export-format key, never a user's native key.
        source = (ROOT / 'native/cdj/vendor/rbxport/crates/rbl-onelibrary/src/key.rs').read_text()
        blob = re.search(r'const BLOB: &str = "([^"]+)";', source).group(1)
        mask = re.search(r'const XOR_KEY: &\[u8\] = b"([^"]+)";', source).group(1).encode()
        encoded = base64.b85decode(blob)
        key = zlib.decompress(bytes(value ^ mask[index % len(mask)]
                                   for index, value in enumerate(encoded))).decode()
        self.connection = sqlcipher.connect(self.database)
        self.addCleanup(self.connection.close)
        self.connection.execute("PRAGMA key='" + key.replace("'", "''") + "'")
        self.insert('artist', artist_id=101, name='Artist Unicode Ω')
        self.insert('artist', artist_id=102, name='Lyricist distinct')
        self.insert('album', album_id=103, name='Album distinct')
        self.insert('genre', genre_id=104, name='Genre distinct')
        self.insert('label', label_id=105, name='Label distinct')
        self.insert('key', key_id=106, name='8A')
        self.insert('image', image_id=107, path='/PIONEER/Artwork/generated.jpg')
        self.insert('myTag', myTag_id=108, name='Tag distinct')
        self.insert('myTag_content', myTag_id=108, content_id=17)
        self.insert('content', content_id=17, masterContentId=170, masterDbId=42,
            path='Contents//Cafe\u0301/Track.WAV', analysisDataFilePath='PIONEER//USBANLZ/Fixture/ANLZ0000.DAT',
            title='Title distinct', artist_id_artist=101, artist_id_lyricist=102,
            album_id=103, genre_id=104, label_id=105, key_id=106, image_id=107,
            bpmx100=12345, length=321, bitrate=1411, dateAdded='2026-10-28',
            fileSize=123456, cueUpdateCount=8, analysisDataUpdateCount=9,
            informationUpdateCount=10, releaseYear=2026, releaseDate='2026-10-29',
            djComment='Comments distinct', djPlayCount=12, rating=4, color_id=6,
            kuvoDeliveryComment='Message distinct', isHotCueAutoLoadOn=1,
            isKuvoDeliverStatusOn=0, dateCreated='2026-10-27', samplingRate=44100,
            bitDepth=24, fileType=11)
        self.connection.commit()

    def insert(self, table, **values):
        # Fill only this generated schema; no source/database discovery is used.
        columns = self.connection.execute('PRAGMA table_info("' + table + '")').fetchall()
        row = {column[1]: 0 if 'INT' in column[2].upper() else '' for column in columns}
        self.assertLessEqual(values.keys(), row.keys())
        row.update(values)
        names = ','.join('"' + name + '"' for name in row)
        self.connection.execute('INSERT INTO "' + table + '" (' + names + ') VALUES ('
                                + ','.join('?' for _ in row) + ')', tuple(row.values()))

    def inspect(self):
        return run_renderer('inspect', self.catalog)

    def expected_track(self):
        return dict(id=17, source_id=170, master_db_id=42,
            audio='Contents//Cafe\u0301/Track.WAV', analysis='PIONEER//USBANLZ/Fixture/ANLZ0000.DAT',
            title='Title distinct', artist='Artist Unicode Ω', bpm=12345, duration=321,
            key='8A', bitrate=1411, genre='Genre distinct', date_added='2026-10-28',
            artwork='/PIONEER/Artwork/generated.jpg', file_size=123456,
            cue_update_count=8, analysis_data_update_count=9, information_update_count=10,
            info=dict(album='Album distinct', year='2026', releaseDate='2026-10-29',
                comments='Comments distinct', playCount='12', rating='4', label='Label distinct',
                color='6', message='Message distinct', dateCreated='2026-10-27',
                sampleRate='44100', bitDepth='24', lyricist='Lyricist distinct',
                myTags='Tag distinct', hotCueAutoLoad='On', publishInfo='Off', size='123456'))

    def test_complete_projection_preserves_every_distinct_column_and_raw_alias(self):
        before = self.database.read_bytes()
        result = self.inspect()
        self.assertEqual(result['track_rows'], [self.expected_track()])
        self.assertEqual(result['tracks'], 1)
        self.assertEqual(result['classic_track_rows'], [])
        self.assertEqual(result['divergent_tracks'], [17])
        self.assertEqual(self.database.read_bytes(), before)

    def test_integer_text_and_unsupported_metadata_values_keep_original_encodings(self):
        self.connection.execute('UPDATE content SET releaseYear=?,releaseDate=?,kuvoDeliveryComment=?, '
            'djPlayCount=?,samplingRate=?,bitDepth=?,isHotCueAutoLoadOn=?,isKuvoDeliverStatusOn=?',
            ('legacy-year', 42, b'opaque message', None, 44.5, None, 0, -1))
        self.connection.commit()
        expected = self.expected_track()
        expected['info'].update(year='legacy-year', releaseDate='42', message='', playCount='',
            sampleRate='', bitDepth='', hotCueAutoLoad='Off', publishInfo='On')
        self.assertEqual(self.inspect()['track_rows'], [expected])

    def test_unsupported_snapshot_rating_retains_later_catalog_refusal(self):
        # The projection can display a blank Real, but the separate complete
        # catalog snapshot still rejects that unsupported rating type.
        self.connection.execute('UPDATE content SET rating=?', (2.5,))
        self.connection.commit()
        before = self.database.read_bytes()
        with self.assertRaisesRegex(RuntimeError, 'Invalid column type Real'):
            self.inspect()
        self.assertEqual(self.database.read_bytes(), before)

    def test_null_joined_names_and_counters_keep_complete_default_projection(self):
        self.connection.execute('UPDATE content SET artist_id_artist=NULL,artist_id_lyricist=NULL, '
            'album_id=NULL,genre_id=NULL,label_id=NULL,key_id=NULL,image_id=NULL,fileSize=NULL, '
            'cueUpdateCount=NULL,analysisDataUpdateCount=NULL,informationUpdateCount=NULL, '
            'isHotCueAutoLoadOn=NULL,isKuvoDeliverStatusOn=NULL')
        self.connection.execute('DELETE FROM myTag_content')
        self.connection.commit()
        expected = self.expected_track()
        expected.update(artist='', key='', genre='', artwork='', file_size=0,
            cue_update_count=0, analysis_data_update_count=0, information_update_count=0)
        expected['info'].update(album='', label='', lyricist='', myTags='', size='0',
            hotCueAutoLoad='Off', publishInfo='Off')
        self.assertEqual(self.inspect()['track_rows'], [expected])

    def test_unsupported_switch_type_refuses_without_coercion_or_catalog_mutation(self):
        self.connection.execute('UPDATE content SET isHotCueAutoLoadOn=?', ('native-on',))
        self.connection.commit()
        before = self.database.read_bytes()
        with self.assertRaises(RuntimeError):
            self.inspect()
        self.assertEqual(self.database.read_bytes(), before)

    def test_inspection_rejects_catalog_symlink_outside_explicit_workspace(self):
        self.connection.close()
        outside = self.root / 'outside.db'
        self.database.rename(outside)
        self.database.symlink_to(outside)
        before = outside.read_bytes()
        with self.assertRaisesRegex(RuntimeError, 'explicit local workspace'):
            self.inspect()
        self.assertEqual(outside.read_bytes(), before)
