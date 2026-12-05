"""Independent pure Year proposal oracles; no source or authority is provisioned.

The native reference supplies scalar facts only. Every path/identity/witness here
is synthetic captured data, never an observation of this machine or a library.
"""
from contextlib import ExitStack
from dataclasses import FrozenInstanceError, asdict, fields, is_dataclass, replace
import hashlib
import json
from pathlib import Path
from pkgutil import resolve_name
import unittest
from unittest import mock

from soundbox import metadata_enrollment as enrollment


REFUSALS = frozenset(('malformed_observation', 'unsupported_source', 'unsupported_schema',
    'unsupported_profile', 'unsupported_version', 'ambiguous_installations',
    'invalid_source_witness', 'source_identity_mismatch', 'invalid_sample',
    'unmeasured_transition', 'recovery_unavailable', 'foreign_authority_slot',
    'unproved_authority_slot', 'invalid_evidence'))
REFERENCE_BYTES = (Path(__file__).parent / 'fixtures/native-scalar-pilot-688.json').read_bytes()
REFERENCE = json.loads(REFERENCE_BYTES)['cases'][0]


class PendingYearEnrollmentTests(unittest.TestCase):
    def observation(self, *, home='/Users/generated-a', library_id='GENERATED-DBID'):
        database = home + '/Music/rekordbox library/master.db'
        data = home + '/Library/Application Support/Generated SoundBox'
        recovery_key = hashlib.sha256((database + '\0' + library_id).encode()).hexdigest()[:24]
        scope = enrollment.SourceScope('rekordbox-db', database, library_id, '6000', 'a' * 64)
        epoch = enrollment.FileEpoch(7, 1234, 4096, 1700000000123456789, 1700000000987654321)
        witness = enrollment.SourceWitness(database, 501, 501, True, False, epoch, epoch, epoch, epoch)
        identity = enrollment.TrackIdentity('42', '11111111-2222-3333-4444-555555555555',
                                             home + '/Music/Generated Audio/Étude.wav')
        raw = REFERENCE['target_before']
        sample = enrollment.YearSample(identity, raw['ReleaseYear'], raw['TrackInfoUpdated'],
            REFERENCE['counter_before'], raw['rb_local_usn'], raw['Analysed'], raw['rb_data_status'],
            raw['rb_local_data_status'], raw['rb_local_deleted'], raw['rb_local_synced'], raw['usn'])
        recovery = enrollment.RecoveryObservation(data + '/rekordbox_recovery/tag-writes/' + recovery_key,
                                                  'absent', None)
        slot = enrollment.AuthoritySlotObservation(data + '/rekordbox-metadata-field-year-authority.json', 'absent')
        return enrollment.CapturedYearObservation(data, scope, witness,
            (enrollment.InstallationObservation('/Applications/Generated rekordbox.app', '6.8.8.0308'),),
            identity, sample, recovery, slot,
            enrollment.EvidenceReference('generated', hashlib.sha256(REFERENCE_BYTES).hexdigest()))

    def pending(self, observation):
        before = asdict(observation)
        result = enrollment.prepare_year_enrollment(observation)
        self.assertIs(type(result), enrollment.PendingYearEnrollment)
        self.assertEqual(result.status, 'pending_native_acceptance')
        self.assertEqual(result.reason, 'native_acceptance_required')
        self.assertEqual(result.observation, observation)
        self.assertEqual(asdict(observation), before)
        self.assertIs(type(result.proposal_id), str)
        self.assertEqual(len(result.proposal_id), 64)
        self.assertTrue(all(character in '0123456789abcdef' for character in result.proposal_id))
        return result

    def refused(self, observation, reason=None):
        result = enrollment.prepare_year_enrollment(observation)
        self.assertIs(type(result), enrollment.EnrollmentRefusal)
        self.assertEqual(result.status, 'refused')
        code = getattr(result.reason, 'value', result.reason)
        self.assertIn(code, REFUSALS)
        if reason is not None:
            self.assertEqual(code, reason)
        return result

    def test_reference_facts_remain_exact_pending_without_authority_or_save(self):
        observation = self.observation()
        result = self.pending(observation)
        self.assertEqual(result.observation.sample.release_year, 0)
        self.assertIs(type(result.observation.sample.release_year), int)
        self.assertEqual(result.observation.sample.track_info_updated, '11')
        self.assertEqual(result.observation.sample.local_counter, 383224)
        self.assertEqual(result.observation.desired_year, 2026)
        self.assertEqual({field.name for field in fields(result)},
                         {'proposal_id', 'observation', 'status', 'reason', 'format'})
        self.assertEqual(result.format, 'soundbox-metadata-enrollment-proposal-v1')
        for forbidden in ('accepted', 'enabled', 'ready', 'authority', 'request', 'operation_id', 'timestamp'):
            self.assertFalse(hasattr(result, forbidden))
        self.assertEqual(self.pending(observation), result)

    def test_generated_and_historical_native_reference_never_become_acceptance(self):
        observation = self.observation()
        generated = self.pending(observation)
        historical = self.pending(replace(observation,
            evidence=enrollment.EvidenceReference('native_reference', hashlib.sha256(REFERENCE_BYTES).hexdigest())))
        self.assertNotEqual(generated.proposal_id, historical.proposal_id)
        for kind in ('accepted', 'native_acceptance', 'issuer', '', None):
            with self.subTest(kind=kind):
                self.refused(replace(observation, evidence=enrollment.EvidenceReference(kind, 'b' * 64)))
        for digest in ('', 'a' * 63, 'A' * 64, 'z' * 64, None, True):
            with self.subTest(digest=digest):
                self.refused(replace(observation, evidence=enrollment.EvidenceReference('generated', digest)))

    def test_only_measured_year_edge_can_prepare_pending(self):
        observation = self.observation()
        for before, after in ((2025, 2026), (0, 2025), (2026, 2026), (2026, 0), (0, 9999), (9999, 1)):
            with self.subTest(before=before, after=after):
                self.refused(replace(observation, sample=replace(observation.sample, release_year=before),
                                     desired_year=after))
        for field, profile in (('title', observation.profile), ('year', 'generated-v1'),
                               ('hot_cue_auto_load', 'analysed105-toggle-v1')):
            with self.subTest(field=field, profile=profile):
                self.refused(replace(observation, field=field, profile=profile))

    def test_strict_year_cells_never_coerce_false_null_float_or_display_strings(self):
        observation = self.observation()
        for value in (False, True, None, 0.0, '', '0', '2026', -1, 10000, [], {}):
            with self.subTest(value=value):
                self.refused(replace(observation, sample=replace(observation.sample, release_year=value)))
        for value in (True, 2026.0, '2026', None, False):
            with self.subTest(desired=value):
                self.refused(replace(observation, desired_year=value))

    def test_revision_and_counter_bounds_are_pending_not_new_measured_edges(self):
        observation = self.observation()
        for revision, counter, local in (('0', 0, 0), ('2147483646', 2147483645, 2147483645),
                                          ('9', 40, 0), ('10', 41, 40)):
            with self.subTest(revision=revision, counter=counter):
                changed = replace(observation, sample=replace(observation.sample,
                    track_info_updated=revision, local_counter=counter, rb_local_usn=local))
                self.pending(changed)
        for revision in (None, '', '00', '01', '+1', ' 1', '1 ', '١', '１', '2147483647',
                         '99999999999', 11, 11.0, True):
            with self.subTest(revision=revision):
                self.refused(replace(observation, sample=replace(observation.sample, track_info_updated=revision)))
        for counter in (-1, 2147483646, 2147483647, True, False, 0.0, '383224', None):
            with self.subTest(counter=counter):
                self.refused(replace(observation, sample=replace(observation.sample, local_counter=counter, rb_local_usn=0)))
        for local in (-1, 383225, True, False, 383224.0, '383224', None):
            with self.subTest(local=local):
                self.refused(replace(observation, sample=replace(observation.sample, rb_local_usn=local)))

    def test_each_local_status_analysis_and_remote_cell_is_exact(self):
        observation = self.observation()
        for name in ('analysed', 'rb_data_status', 'rb_local_data_status', 'rb_local_deleted', 'rb_local_synced'):
            for value in (False, True, 0.0, '0', None, 1, -1):
                with self.subTest(cell=name, value=value):
                    self.refused(replace(observation, sample=replace(observation.sample, **{name: value})))
        for value in (0, False, '', '0', 1, 0.0):
            with self.subTest(usn=value):
                self.refused(replace(observation, sample=replace(observation.sample, usn=value)))

    def test_distinct_homes_unicode_and_aba_keep_whole_scopes_separate(self):
        a = self.observation(home='/Users/Generated DJ')
        b = self.observation(home='/Users/生成 Étude')
        first = self.pending(a)
        second = self.pending(b)
        returned = self.pending(a)
        self.assertEqual(a.scope.library_id, b.scope.library_id)
        self.assertEqual(first, returned)
        self.assertNotEqual(first.proposal_id, second.proposal_id)
        self.assertEqual(first.observation.scope.database, '/Users/Generated DJ/Music/rekordbox library/master.db')
        self.assertEqual(second.observation.sample.identity.raw_path, '/Users/生成 Étude/Music/Generated Audio/Étude.wav')

    def test_selected_binding_must_match_but_valid_new_identity_gets_distinct_pending(self):
        observation = self.observation()
        base = self.pending(observation)
        for changed in (replace(observation.selected, track_id='43'),
                        replace(observation.selected, track_uuid='aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'),
                        replace(observation.selected, raw_path='/Generated Other/É.wav')):
            with self.subTest(identity=changed):
                self.refused(replace(observation, selected=changed))
                self.refused(replace(observation, sample=replace(observation.sample, identity=changed)))
                complete = replace(observation, selected=changed, sample=replace(observation.sample, identity=changed))
                self.assertNotEqual(self.pending(complete).proposal_id, base.proposal_id)
        for name in ('track_id', 'track_uuid', 'raw_path'):
            for value in ('', None, True, 42):
                with self.subTest(identity_cell=name, value=value):
                    changed = replace(observation.selected, **{name: value})
                    self.refused(replace(observation, selected=changed, sample=replace(observation.sample, identity=changed)))

    def test_closed_observation_rejects_missing_mutable_and_invented_issuer_facts(self):
        observation = self.observation()
        self.refused(None)
        self.refused({})
        self.refused(asdict(observation))
        for extra in ('accepted', 'enabled', 'issuer', 'acceptance_id'):
            raw = {**asdict(observation), extra: True}
            self.refused(raw)
        for name in ('scope', 'witness', 'sample', 'selected', 'recovery', 'slot', 'evidence'):
            with self.subTest(missing=name):
                self.refused(replace(observation, **{name: None}))
        self.refused(replace(observation, sample=asdict(observation.sample)))
        mutable_installations = list(observation.installations)
        self.refused(replace(observation, installations=mutable_installations))
        self.assertEqual(mutable_installations, list(observation.installations))
        for field in fields(enrollment.YearSample):
            raw = {item.name: getattr(observation.sample, item.name)
                   for item in fields(enrollment.YearSample) if item.name != field.name}
            with self.subTest(missing_cell=field.name):
                with self.assertRaises(TypeError):
                    enrollment.YearSample(**raw)

    def test_source_schema_and_lexical_path_observations_cannot_be_guessed(self):
        observation = self.observation()
        for name, values in (('kind', ('xml', 'unknown', '', None)),
                             ('database', ('relative/master.db', '/Generated/not-master.db', '', None)),
                             ('library_id', ('', None, True, 17)),
                             ('property_schema_version', ('5999', '', 6000, None)),
                             ('schema_sha256', ('', 'a' * 63, 'x' * 64, None, True))):
            for value in values:
                with self.subTest(scope=name, value=value):
                    self.refused(replace(observation, scope=replace(observation.scope, **{name: value})))
        for value in ('', 'relative-root', None):
            with self.subTest(data_root=value):
                self.refused(replace(observation, data_root=value))

    def test_lexical_source_spelling_and_unicode_are_never_normalized(self):
        observation = self.observation()

        def rebind(database):
            scope = replace(observation.scope, database=database)
            key = hashlib.sha256((database + '\0' + scope.library_id).encode()).hexdigest()[:24]
            return replace(observation, scope=scope, witness=replace(observation.witness, database=database),
                recovery=replace(observation.recovery,
                    root=observation.data_root + '/rekordbox_recovery/tag-writes/' + key))

        for database in ('/Generated/../master.db', '//Generated/master.db',
                         '/Generated//master.db', '/Generated/./master.db',
                         '/Generated/master.db/', '/Volumes/Generated/master.db', 'relative/master.db'):
            with self.subTest(database=database):
                self.refused(rebind(database))
        composed = self.pending(rebind('/Users/Généré/Music/master.db'))
        decomposed = self.pending(rebind('/Users/Ge\u0301ne\u0301re\u0301/Music/master.db'))
        self.assertNotEqual(composed.proposal_id, decomposed.proposal_id)
        self.assertNotEqual(composed.observation.scope.database, decomposed.observation.scope.database)
        for raw_path in ('relative.wav', '', '\0', '/Generated/\0song.wav'):
            with self.subTest(raw_path=raw_path):
                identity = replace(observation.selected, raw_path=raw_path)
                self.refused(replace(observation, selected=identity,
                    sample=replace(observation.sample, identity=identity)))
        for uuid in ('AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE', 'not-a-uuid'):
            identity = replace(observation.selected, track_uuid=uuid)
            self.refused(replace(observation, selected=identity,
                sample=replace(observation.sample, identity=identity)))

    def test_file_witness_requires_exact_typed_matching_owner_and_epochs(self):
        observation = self.observation()
        witness = observation.witness
        bool_owner = replace(witness, owner_uid=True, user_uid=True)
        self.refused(replace(observation, witness=bool_owner))
        for name, value in (('database', '/Users/generated-other/master.db'), ('owner_uid', 502),
                            ('regular', False), ('regular', 1), ('redirected', True),
                            ('redirected', 0), ('owner_uid', True), ('user_uid', None)):
            with self.subTest(witness=name, value=value):
                self.refused(replace(observation, witness=replace(witness, **{name: value})))
        for name in ('before', 'opened', 'closed', 'after'):
            for changed in (None, replace(witness.before, inode=4321), replace(witness.before, size=4097),
                            replace(witness.before, mtime_ns=witness.before.mtime_ns + 1),
                            replace(witness.before, ctime_ns=witness.before.ctime_ns + 1)):
                with self.subTest(epoch=name, changed=changed):
                    self.refused(replace(observation, witness=replace(witness, **{name: changed})))
        earlier = replace(witness.before, mtime_ns=-1, ctime_ns=-2**63)
        self.pending(replace(observation, witness=replace(witness,
            before=earlier, opened=earlier, closed=earlier, after=earlier)))
        for name in ('device', 'inode', 'size', 'mtime_ns', 'ctime_ns'):
            invalid = (True, None, '7', -2**63 - 1) if name in ('mtime_ns', 'ctime_ns') else (True, None, '7', -1)
            for value in invalid:
                epoch = replace(witness.before, **{name: value})
                changed = replace(witness, before=epoch, opened=epoch, closed=epoch, after=epoch)
                with self.subTest(epoch_cell=name, value=value):
                    self.refused(replace(observation, witness=changed))

    def test_installations_are_captured_complete_and_version_specific(self):
        observation = self.observation()
        extra = enrollment.InstallationObservation('/Users/Generated/Applications/rekordbox.app', '6.8.8.0308')
        self.pending(replace(observation, installations=(*observation.installations, extra)))
        for installs in ((), (replace(extra, version='6.8.8'),),
                         (*observation.installations, replace(extra, version='7.0.0')),
                         (replace(extra, version=''),), (replace(extra, version=None),)):
            with self.subTest(installations=installs):
                self.refused(replace(observation, installations=installs))

    def test_recovery_requires_explicit_absence_or_known_clear_exact_root(self):
        observation = self.observation()
        self.pending(replace(observation, recovery=replace(observation.recovery, state='clear', identity=(7, 5678))))
        for state, identity in (('pending', (7, 5678)), ('unknown', None), ('clear', None),
                                ('absent', (7, 5678)), ('clean', None)):
            with self.subTest(state=state, identity=identity):
                self.refused(replace(observation, recovery=replace(observation.recovery, state=state, identity=identity)))
        for root in ('', 'relative', '/Users/another/foreign-recovery', None):
            with self.subTest(root=root):
                self.refused(replace(observation, recovery=replace(observation.recovery, root=root)))
        for identity in ((True, 5678), (7,), [7, 5678], (7, -1)):
            with self.subTest(identity=identity):
                self.refused(replace(observation, recovery=replace(observation.recovery, state='clear', identity=identity)))

    def test_singleton_occupants_are_never_adopted_or_replaced(self):
        observation = self.observation()
        occupied = replace(observation.slot, state='same_scope', scope=observation.scope,
            field='year', profile='local-bare-year-v1', file_epoch=observation.witness.before, sha256='c' * 64,
            application_version='6.8.8.0308', format='soundbox-native-metadata-field-authority-v1')
        same = enrollment.prepare_year_enrollment(replace(observation, slot=occupied))
        # An exactly proved same-scope occupant still grants no new acceptance.
        self.assertIs(type(same), enrollment.PendingYearEnrollment)
        self.assertEqual(same.reason, 'native_acceptance_required')
        for state in ('foreign', 'malformed', 'unknown'):
            with self.subTest(state=state):
                self.refused(replace(observation, slot=replace(occupied, state=state)))
        foreign_scope = replace(observation.scope, database='/Users/other/Music/master.db')
        self.refused(replace(observation, slot=replace(occupied, scope=foreign_scope)))
        self.refused(replace(observation, slot=replace(occupied,
            scope=replace(observation.scope, library_id='ANOTHER-GENERATED-DBID'))))
        for name, value in (('sha256', None), ('file_epoch', None), ('profile', 'other'), ('field', 'title'),
                            ('application_version', '7.0.0'), ('format', 'other')):
            with self.subTest(occupied=name):
                self.refused(replace(observation, slot=replace(occupied, **{name: value})))
        self.refused(replace(observation, slot=replace(observation.slot, path='/Users/other/foreign-authority.json')))
        self.refused(replace(observation, slot=replace(observation.slot, sha256='c' * 64)))

    def test_pending_output_is_deeply_immutable_and_has_no_mutable_alias(self):
        observation = self.observation()
        result = self.pending(observation)

        def immutable(value):
            if is_dataclass(value):
                self.assertTrue(value.__dataclass_params__.frozen)
                for field in fields(value):
                    immutable(getattr(value, field.name))
            elif type(value) is tuple:
                for item in value:
                    immutable(item)
            else:
                self.assertIn(type(value), (str, int, bool, type(None)))

        immutable(result)
        for value, attribute, replacement in ((result, 'status', 'accepted'),
                (result.observation, 'desired_year', 2025), (result.observation.scope, 'database', '/other/master.db'),
                (result.observation.sample, 'release_year', 2026),
                (result.observation.witness.before, 'inode', 99)):
            with self.subTest(value=type(value).__name__):
                with self.assertRaises((FrozenInstanceError, AttributeError)):
                    setattr(value, attribute, replacement)
        self.assertEqual(self.pending(observation), result)

    def test_preparation_is_pure_without_any_filesystem_discovery_sql_or_entropy(self):
        observation = self.observation()
        targets = ('builtins.open', 'os.open', 'os.stat', 'os.lstat', 'os.scandir', 'os.listdir',
            'os.getuid', 'pathlib.Path.resolve', 'pathlib.Path.stat', 'pathlib.Path.lstat',
            'pathlib.Path.open', 'pathlib.Path.read_bytes', 'pathlib.Path.read_text',
            'pathlib.Path.write_bytes', 'pathlib.Path.write_text', 'pathlib.Path.mkdir',
            'pathlib.Path.home', 'sqlite3.connect', 'socket.socket', 'socket.create_connection',
            'uuid.uuid1', 'uuid.uuid4', 'os.urandom', 'secrets.token_hex', 'secrets.token_bytes',
            'time.time', 'time.time_ns', 'time.monotonic',
            'soundbox.state_repository.StateRepository',
            'soundbox.rekordbox_installations.installed_rekordbox',
            'soundbox.rekordbox_installations.installed_version')
        # Resolve/import trap owners before blocking IO; test setup must not be
        # mistaken for work performed by the pure preparer.
        traps = []
        for target in targets:
            owner_name, attribute = target.rsplit('.', 1)
            traps.append((resolve_name(owner_name), attribute, target))
        with ExitStack() as stack:
            for owner, attribute, target in traps:
                stack.enter_context(mock.patch.object(owner, attribute,
                    side_effect=AssertionError('Pure enrollment touched ' + target)))
            result = enrollment.prepare_year_enrollment(observation)
            refusal = enrollment.prepare_year_enrollment(None)
        self.assertIs(type(result), enrollment.PendingYearEnrollment)
        self.assertIs(type(refusal), enrollment.EnrollmentRefusal)
