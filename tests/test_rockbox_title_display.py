"""Exact one-setting publication and rollback on generated device files."""
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from soundbox import rockbox_title_display as display
from soundbox.sync import DeviceSession


class RockboxTitleDisplay(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name).resolve()
        self.target = self.root / 'generated-ipod'
        (self.target / '.rockbox').mkdir(parents=True)
        self.config = self.target / '.rockbox/config.cfg'
        self.fixed = self.target / '.rockbox/fixed.cfg'
        self.session = DeviceSession(self.target, [], create=False)

    def test_new_configuration_selects_tagged_titles_and_rollback_removes_only_our_file(self):
        update = display.plan_title_display(self.session)
        self.assertFalse(self.config.exists())
        published = update.publish(self.session)
        self.assertEqual(self.config.read_bytes(), b'playlist viewer track display: title from tags\n')
        self.assertIsNone(display.plan_title_display(self.session))
        update.rollback(self.session, published, Path('.soundbox/generated-recovery'))
        self.assertFalse(self.config.exists())

    def test_existing_configuration_retains_other_bytes_newlines_comments_and_explicit_tags(self):
        before = b'# theme\r\nvolume: -30\r\n playlist viewer track display:\ttrack name\r\nunknown: \xff\r\n'
        self.config.write_bytes(before)
        update = display.plan_title_display(self.session)
        published = update.publish(self.session)
        self.assertEqual(self.config.read_bytes(), before.replace(b'track name', b'title from tags'))
        update.rollback(self.session, published, Path('.soundbox/generated-recovery'))
        self.assertEqual(self.config.read_bytes(), before)
        self.config.write_bytes(b'playlist viewer track display: title and album from tags\n')
        self.assertIsNone(display.plan_title_display(self.session))

    def test_duplicate_settings_and_fixed_override_cannot_restore_four_letter_names(self):
        self.config.write_bytes(b'playlist viewer track display: title from tags\nvolume: -30\n')
        before = b'# fixed\nplaylist viewer track display: full path\nshuffle: on\nplaylist viewer track display: track name'
        self.fixed.write_bytes(before)
        update = display.plan_title_display(self.session)
        self.assertEqual(update.relative, Path('.rockbox/fixed.cfg'))
        update.publish(self.session)
        self.assertEqual(self.fixed.read_bytes(), before.replace(b'full path', b'title from tags').replace(b'track name', b'title from tags'))
        self.assertEqual(self.config.read_bytes(), b'playlist viewer track display: title from tags\nvolume: -30\n')

    def test_pending_configuration_is_the_effective_next_boot_file(self):
        current = b'playlist viewer track display: title from tags\nvolume: -30\n'
        self.config.write_bytes(current)
        pending = self.config.with_name('config.cfg.new')
        before = b'# pending preferences\r\nvolume: -10\r\n'
        pending.write_bytes(before)
        update = display.plan_title_display(self.session)
        self.assertEqual(update.relative, Path('.rockbox/config.cfg.new'))
        published = update.publish(self.session)
        self.assertEqual(pending.read_bytes(), before + b'playlist viewer track display: title from tags\r\n')
        self.assertEqual(self.config.read_bytes(), current)
        self.assertIsNone(display.plan_title_display(self.session))
        update.rollback(self.session, published, Path('.soundbox/generated-recovery'))
        self.assertEqual(pending.read_bytes(), before)

    def test_changed_or_appearing_configuration_is_preserved_before_publication(self):
        for changed in (self.config, self.fixed):
            with self.subTest(changed=changed.name):
                self.config.unlink(missing_ok=True)
                self.fixed.unlink(missing_ok=True)
                update = display.plan_title_display(self.session)
                changed.write_bytes(b'volume: -20\n')
                with self.assertRaisesRegex(RuntimeError, 'preferences changed'):
                    update.publish(self.session)
                self.assertEqual(changed.read_bytes(), b'volume: -20\n')

    def test_late_guard_refuses_changes_after_staging_and_never_overwrites_them(self):
        self.config.write_bytes(b'volume: -30\n')
        update = display.plan_title_display(self.session)
        original = update.require_current
        calls = []
        def changed(session):
            calls.append(True)
            if len(calls) == 2:
                self.config.write_bytes(b'volume: -10\n')
            original(session)
        with mock.patch.object(display.TitleDisplayUpdate, 'require_current', side_effect=changed):
            with self.assertRaisesRegex(RuntimeError, 'preferences changed'):
                update.publish(self.session)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.config.read_bytes(), b'volume: -10\n')
        self.assertFalse(list(self.config.parent.glob('*.sbpart')))

    def test_later_foreign_preferences_survive_failed_transaction_rollback(self):
        self.config.write_bytes(b'volume: -30\n')
        update = display.plan_title_display(self.session)
        published = update.publish(self.session)
        self.config.write_bytes(b'volume: -10\nplaylist viewer track display: title from tags\n')
        with self.assertRaisesRegex(RuntimeError, 'changed after publication'):
            update.rollback(self.session, published, Path('.soundbox/generated-recovery'))
        self.assertIn(b'volume: -10', self.config.read_bytes())

    def test_unknown_symlink_and_oversize_occupants_are_preserved(self):
        self.config.write_bytes(b'playlist viewer track display: future value\n')
        with self.assertRaisesRegex(ValueError, 'Unknown'):
            display.plan_title_display(self.session)
        self.config.unlink()
        foreign = self.root / 'foreign'
        foreign.write_bytes(b'volume: -10\n')
        self.config.symlink_to(foreign)
        with self.assertRaises((OSError, RuntimeError)):
            display.plan_title_display(self.session)
        self.assertEqual(foreign.read_bytes(), b'volume: -10\n')
        self.config.unlink()
        self.config.write_bytes(b' ' * (1024 * 1024 + 1))
        with self.assertRaisesRegex(ValueError, 'bounded'):
            display.plan_title_display(self.session)

    def test_same_name_mount_replacement_cannot_receive_the_setting(self):
        update = display.plan_title_display(self.session)
        self.target.rename(self.root / 'original')
        (self.target / '.rockbox').mkdir(parents=True)
        with self.assertRaisesRegex(RuntimeError, 'remounted'):
            update.publish(self.session)
        self.assertFalse(self.config.exists())
