"""An ongoing export admits only delta work and retains its verified prefix."""
from dataclasses import replace
from threading import Thread
import unittest

from soundbox.export_session import ExportAsset, ExportIntent, ExportSession, SessionPhase


SOURCE = ('rekordbox-db', '/generated/library.db', 'library')
ATTACHMENT = ('/generated/device', 7, 'attachment-epoch', 'volume')


def session():
    return ExportSession(SOURCE, ATTACHMENT, 'cdj')


def accept(owner, key, ids):
    return owner.accept((ExportIntent(key, key.encode(), tuple(ids)),),
                        source=SOURCE, attachment=ATTACHMENT, domain='cdj')


def audio(key, *ids, reused=False):
    return ExportAsset(key, ids, size=10, fingerprint='sha:' + key, requires_transfer=not reused)


class ExpandableExportSession(unittest.TestCase):
    def test_addition_is_acknowledged_immediately_without_touching_current_transfer(self):
        owner = session()
        accept(owner, 'first', ('one', 'two'))
        ticket = owner.take_delta()
        owner.resolve_delta(ticket, (audio('one', 'one'), audio('two', 'two')))
        owner.start_asset('one', 'original-one.wav')
        owner.observe_work('one', 5, 10)
        before = owner.snapshot()
        accept(owner, 'Collection', ('one', 'two', 'three'))
        pending = owner.snapshot()
        self.assertEqual(owner.operation_id, before.operation_id)
        self.assertEqual((pending.completed, pending.active_ordinal), (0, 1))
        self.assertEqual((pending.current_filename, pending.active_work_done), ('original-one.wav', 5))
        self.assertIsNone(pending.total)
        self.assertTrue(pending.planning)
        owner.verify_asset('one')
        delta = owner.take_delta()
        self.assertEqual(tuple(intent.key for intent in delta.intents), ('Collection',))
        self.assertEqual(delta.known_asset_ids, frozenset({'one', 'two'}))
        fresh = owner.resolve_delta(delta, (audio('three', 'three'),))
        self.assertEqual(tuple(asset.key for asset in fresh), ('three',))
        resolved = owner.snapshot()
        self.assertEqual((resolved.completed, resolved.total), (1, 3))
        self.assertEqual(resolved.current_filename, 'original-one.wav')
        self.assertFalse(resolved.planning)

    def test_repeated_memberships_aliases_and_retained_media_never_inflate_work(self):
        owner = session()
        accept(owner, 'set', ('one', 'one', 'alias', 'already-there'))
        ticket = owner.take_delta()
        fresh = owner.resolve_delta(ticket, (
            audio('same-physical', 'one', 'alias'), audio('retained', 'already-there', reused=True)),
            verified_ids=('retained',))
        self.assertEqual(tuple(asset.key for asset in fresh), ('same-physical',))
        self.assertEqual((owner.snapshot().completed, owner.snapshot().total), (0, 1))
        owner.start_asset('same-physical', 'one.wav')
        owner.verify_asset('same-physical')
        self.assertFalse(owner.verify_asset('same-physical'))
        self.assertFalse(owner.start_asset('same-physical', 'must-not-copy-again.wav'))
        accept(owner, 'overlap', ('one', 'alias', 'already-there'))
        owner.resolve_delta(owner.take_delta(), ())
        self.assertEqual((owner.snapshot().completed, owner.snapshot().total), (1, 1))

    def test_planning_additions_coalesce_behind_current_delta_without_global_plan_swap(self):
        owner = session()
        accept(owner, 'first', ('one',))
        first = owner.take_delta()
        accept(owner, 'second', ('two',))
        accept(owner, 'third', ('three',))
        self.assertIsNone(owner.take_delta())
        owner.resolve_delta(first, (audio('one', 'one'),))
        second = owner.take_delta()
        self.assertEqual(tuple(intent.key for intent in second.intents), ('second', 'third'))
        with self.assertRaises(ValueError):
            owner.resolve_delta(first, (audio('one', 'one'),))
        owner.resolve_delta(second, (audio('two', 'two'), audio('three', 'three')))
        self.assertEqual(owner.snapshot().total, 3)

    def test_changed_binding_intention_and_physical_asset_refuse_atomically(self):
        owner = session()
        accept(owner, 'set', ('one',))
        initial = owner.snapshot()
        with self.assertRaises(ValueError):
            owner.accept((ExportIntent('different', b'other', ('two',)),),
                         source=SOURCE, attachment=(*ATTACHMENT[:-1], 'another-volume'), domain='cdj')
        with self.assertRaises(ValueError):
            owner.accept((ExportIntent('fresh', b'fresh', ('two',)), ExportIntent('set', b'changed', ('one',))),
                         source=SOURCE, attachment=ATTACHMENT, domain='cdj')
        self.assertEqual(owner.snapshot(), initial)
        owner.resolve_delta(owner.take_delta(), (audio('one', 'one'),))
        accept(owner, 'another', ('two',))
        ticket = owner.take_delta()
        with self.assertRaises(ValueError):
            owner.resolve_delta(ticket, (ExportAsset('one', ('two',), size=10, fingerprint='different'),))
        self.assertIsNone(owner.snapshot().total)
        owner.resolve_delta(ticket, (audio('two', 'two'),))
        self.assertEqual(owner.snapshot().total, 2)

    def test_failed_addition_preserves_admitted_transfers_and_full_intention_for_retry(self):
        owner = session()
        accept(owner, 'first', ('one',))
        owner.resolve_delta(owner.take_delta(), (audio('one', 'one'),))
        owner.start_asset('one', 'one.wav')
        accept(owner, 'later', ('two',))
        owner.reject_delta(owner.take_delta(), RuntimeError('new source unavailable'))
        owner.verify_asset('one')
        snapshot = owner.snapshot()
        self.assertEqual(snapshot.completed, 1)
        self.assertFalse(snapshot.planning)
        self.assertIsNone(snapshot.total)
        self.assertEqual(snapshot.errors, ('new source unavailable',))
        self.assertIsNone(owner.seal())
        self.assertEqual(tuple(intent.key for intent in owner.intents), ('first', 'later'))
        owner.retry_failed()
        owner.resolve_delta(owner.take_delta(), (audio('two', 'two'),))
        self.assertEqual(owner.snapshot().total, 2)

    def test_selective_retry_does_not_resubmit_unselected_failures_or_duplicates(self):
        owner = session()
        accept(owner, 'first', ('one',))
        accept(owner, 'second', ('two',))
        owner.reject_delta(owner.take_delta(), RuntimeError('Prepare failed'))
        self.assertEqual(owner.retry_failed(('second', 'second')), ('second',))
        retry = owner.take_delta()
        self.assertEqual([intent.key for intent in retry.intents], ['second'])
        owner.resolve_delta(retry, (audio('two', 'two'),))
        self.assertEqual(owner.snapshot().errors, ('Prepare failed',))
        self.assertFalse(owner.snapshot().planning)
        self.assertIsNone(owner.seal())
        owner.retry_failed()
        self.assertEqual([intent.key for intent in owner.take_delta().intents], ['first'])

    def test_seal_refuses_unresolved_work_and_late_additions_keep_same_session(self):
        owner = session()
        accept(owner, 'first', ('one',))
        self.assertIsNone(owner.seal())
        owner.resolve_delta(owner.take_delta(), (audio('one', 'one'),))
        self.assertIsNone(owner.seal())
        owner.start_asset('one', 'one.wav')
        owner.verify_asset('one')
        stale = owner.seal()
        accept(owner, 'second', ('two',))
        with self.assertRaises(ValueError):
            owner.begin_publication(stale)
        owner.resolve_delta(owner.take_delta(), (audio('two', 'two'),))
        owner.start_asset('two', 'two.wav')
        owner.verify_asset('two')
        seal = owner.seal()
        owner.begin_publication(seal)
        accept(owner, 'late', ('three',))
        self.assertFalse(owner.finish_publication(seal))
        self.assertEqual(owner.snapshot().phase, SessionPhase.OPEN)
        owner.resolve_delta(owner.take_delta(), (audio('three', 'three'),))
        owner.start_asset('three', 'three.wav')
        owner.verify_asset('three')
        final = owner.seal()
        owner.begin_publication(final)
        self.assertTrue(owner.finish_publication(final))
        self.assertEqual(owner.snapshot().completed, 3)
        self.assertEqual(owner.snapshot().phase, SessionPhase.COMPLETE)
        with self.assertRaises(RuntimeError):
            accept(owner, 'finished', ('four',))

    def test_forged_tickets_unaccounted_songs_and_reuse_without_receipt_refuse(self):
        owner = session()
        accept(owner, 'first', ('one',))
        ticket = owner.take_delta()
        with self.assertRaises(ValueError):
            owner.resolve_delta(replace(ticket), (audio('one', 'one'),))
        with self.assertRaises(ValueError):
            owner.resolve_delta(ticket, ())
        with self.assertRaises(ValueError):
            owner.resolve_delta(ticket, (audio('one', 'one', reused=True),))
        owner.resolve_delta(ticket, (), omitted_ids=('one',))
        self.assertEqual(owner.snapshot().total, 0)

    def test_concurrent_identical_additions_have_one_capture_and_one_pending_delta(self):
        owner = session()
        failures = []
        def enqueue():
            try:
                accept(owner, 'same', ('one',))
            except Exception as error:
                failures.append(error)
        threads = [Thread(target=enqueue) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(failures, [])
        self.assertEqual(len(owner.intents), 1)
        self.assertEqual(len(owner.take_delta().intents), 1)

    def test_capture_limit_failure_preserves_prior_admitted_request(self):
        owner = ExportSession(SOURCE, ATTACHMENT, 'cdj', max_payload_bytes=5)
        accept(owner, 'first', ('one',))
        with self.assertRaises(ValueError):
            accept(owner, 'second', ('two',))
        self.assertEqual(tuple(intent.key for intent in owner.intents), ('first',))


    def test_mutable_bindings_and_duplicate_start_cannot_retarget_or_reset_transfer(self):
        with self.assertRaises(ValueError):
            ExportSession(SOURCE, ('/generated/device', ['mutable-epoch']), 'cdj')
        owner = session()
        accept(owner, 'first', ('one',))
        owner.resolve_delta(owner.take_delta(), (audio('one', 'one'),))
        owner.start_asset('one', 'original.wav')
        owner.observe_work('one', 5, 10)
        snapshot = owner.snapshot()
        self.assertFalse(owner.start_asset('one', 'retargeted.wav'))
        self.assertEqual(owner.snapshot(), snapshot)
        owner.stop(cancelled=True)
        self.assertFalse(owner.observe_work('one', 6, 10))


    def test_one_by_one_folder_additions_equal_one_batch_and_coalesce_collection_overlap(self):
        additions = tuple(ExportIntent(f'playlist:{index}', str(index).encode(), ('seed', f'song:{index}'))
                          for index in range(120))
        additions += (ExportIntent('Collection', b'captured collection',
                      ('seed', *(f'song:{index}' for index in range(150)))),)
        owners = (session(), session())
        for owner in owners:
            accept(owner, 'seed', ('seed',))
            owner.resolve_delta(owner.take_delta(), (audio('seed', 'seed'),))
            owner.start_asset('seed', 'seed.wav')
            owner.verify_asset('seed')
        for intent in additions:
            owners[0].accept((intent,), source=SOURCE, attachment=ATTACHMENT, domain='cdj')
        owners[1].accept(additions, source=SOURCE, attachment=ATTACHMENT, domain='cdj')
        for owner in owners:
            ticket = owner.take_delta()
            self.assertEqual(len(ticket.intents), 121)
            self.assertEqual(ticket.known_asset_ids, frozenset({'seed'}))
            new = tuple(audio(f'asset:{index}', f'song:{index}') for index in range(150))
            self.assertEqual(len(owner.resolve_delta(ticket, new)), 150)
            self.assertIsNone(owner.take_delta())
            self.assertEqual((owner.snapshot().completed, owner.snapshot().total), (1, 151))
            self.assertEqual(owner.snapshot().current_filename, 'seed.wav')
        self.assertEqual(owners[0].intents, owners[1].intents)

    def test_new_delta_never_enumerates_old_asset_or_intention_ledgers(self):
        class MembershipOnly(dict):
            def __iter__(self):
                raise AssertionError('Old ledger enumeration while admitting delta')
            def items(self):
                raise AssertionError('Old ledger items while admitting delta')
            def values(self):
                raise AssertionError('Old ledger values while admitting delta')
            def keys(self):
                raise AssertionError('Old ledger keys while admitting delta')
        owner = session()
        accept(owner, 'original', tuple(f'song:{index}' for index in range(1000)))
        owner.resolve_delta(owner.take_delta(), tuple(audio(f'asset:{index}', f'song:{index}') for index in range(1000)))
        owner._assets = MembershipOnly(owner._assets)
        owner._intents = MembershipOnly(owner._intents)
        owner._logical_admissions = MembershipOnly(owner._logical_admissions)
        owner._asset_admissions = MembershipOnly(owner._asset_admissions)
        accept(owner, 'later', ('song:999', 'new-song'))
        ticket = owner.take_delta()
        self.assertIn('asset:999', ticket.known_asset_ids)
        self.assertNotIn('new-asset', ticket.known_asset_ids)
        self.assertEqual(len(owner.resolve_delta(ticket, (audio('new-asset', 'new-song'),))), 1)
        self.assertEqual(owner.snapshot().total, 1001)
        self.assertNotIn('new-asset', ticket.known_asset_ids)

    def test_cancelled_delta_planner_stops_uncertainty_but_current_copy_completes(self):
        from soundbox.operation_control import OperationCancelled
        owner = session()
        accept(owner, 'first', ('one',))
        owner.resolve_delta(owner.take_delta(), (audio('one', 'one'),))
        owner.start_asset('one', 'current.wav')
        accept(owner, 'later', ('two',))
        owner.reject_delta(owner.take_delta(), OperationCancelled('Additional selection planning cancelled'))
        self.assertFalse(owner.snapshot().planning)
        self.assertEqual(owner.snapshot().current_filename, 'current.wav')
        self.assertEqual(owner.snapshot().phase, SessionPhase.OPEN)
        owner.verify_asset('one')
        self.assertEqual(owner.snapshot().completed, 1)
        self.assertEqual(len(owner.intents), 2)

    def test_bad_new_addition_does_not_retarget_or_cancel_existing_admitted_asset(self):
        owner = session()
        accept(owner, 'first', ('one',))
        owner.resolve_delta(owner.take_delta(), (audio('one', 'one'),))
        owner.start_asset('one', 'current.wav')
        with self.assertRaises(ValueError):
            owner.accept((ExportIntent('first', b'conflicting membership', ('two',)),),
                         source=SOURCE, attachment=ATTACHMENT, domain='cdj')
        self.assertEqual(owner.snapshot().current_filename, 'current.wav')
        self.assertFalse(owner.snapshot().planning)
        owner.verify_asset('one')
        self.assertEqual((owner.snapshot().completed, owner.snapshot().total), (1, 1))
