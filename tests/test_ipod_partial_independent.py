"""Independent native writer faults at partial cancellation boundaries."""
import io
import struct
import unittest
from unittest import mock

from clickwheel.ipod import get_ipod_tracks, parse_itunesdb
from soundbox import ipod_partial_export, stock_ipod
from soundbox.operation_control import (CancellationEvent,CancellationReason,
    OperationCancelled,operation_scope,user_cancelled)
from soundbox.stock_ipod_native_preserve import _datasets,_list,_rebuilt_dataset,_mhods
from soundbox.sync import DeviceSession
from tests import test_ipod_partial_export as builders
from tests import test_stock_ipod as native_fixtures


class IndependentPartialNativePublication(unittest.TestCase):
    def setUp(self):
        self.builder=builders.StockPartialExport();self.builder.setUp()
        self.addCleanup(self.builder.doCleanups)
        self.fixture=self.builder.fixture

    def test_authority_lost_after_projection_refuses_native_publication(self):
        plan=self.builder.plan();path=self.fixture.ipod/plan.database_relative_path
        before=path.read_bytes();event=CancellationEvent()
        project=ipod_partial_export.partial_stock_plan
        def invalidate(*args,**kwargs):
            result=project(*args,**kwargs)
            event.request(CancellationReason.STALE)
            return result
        with operation_scope(event),mock.patch.object(ipod_partial_export,'partial_stock_plan',side_effect=invalidate), \
                self.assertRaises(OperationCancelled):
            stock_ipod.commit_stock_ipod_sync(plan,
                lambda _path:event.request(CancellationReason.USER_CANCEL),
                should_finalize_partial=user_cancelled)
        self.assertEqual(path.read_bytes(),before)

    def test_cancelled_inflight_rewrite_restores_old_media_before_partial_catalog(self):
        f=self.fixture;(f.ipod/'.rockbox').mkdir()
        payload=f.base/'prepared'/'existing.wav';native_fixtures._wave(payload,442,321)
        destination=f.ipod/'iPod_Control/Music/F00/AAAA.wav';before=destination.read_bytes()
        plan=stock_ipod.plan_stock_ipod_sync(f.library,[f.playlist],f.ipod,
            model_number='MA446',filesystem='msdos',usb_family='iPod Video',
            allow_dual_boot=True,media_payloads={f.existing_source.resolve():payload.resolve()},
            identity_key='independent-rewrite',shadow_store=self.builder.shadow)
        self.assertTrue(plan.copies);self.assertEqual(len(plan.rewrites),1)
        copy=DeviceSession.atomic_copy;event=CancellationEvent()
        def cancel_rewrite(session,source,target,**kwargs):
            if target.resolve()==destination.resolve() and not kwargs.get('expected_sha256'):
                event.request(CancellationReason.USER_CANCEL)
                raise OperationCancelled('Generated interruption after original moved')
            return copy(session,source,target,**kwargs)
        with operation_scope(event),mock.patch.object(DeviceSession,'atomic_copy',cancel_rewrite):
            result=stock_ipod.commit_stock_ipod_sync(plan,should_finalize_partial=user_cancelled)
        self.assertTrue(result.cancelled)
        self.assertEqual(destination.read_bytes(),before)
        parsed=parse_itunesdb(io.BytesIO((f.ipod/plan.database_relative_path).read_bytes()))
        for row in get_ipod_tracks(parsed):
            location=row['location'].lstrip(':').replace(':','/')
            self.assertTrue((f.ipod/location).is_file(),location)

    def test_duplicate_unrelated_titles_preserve_exact_native_playlist_ids(self):
        f=self.fixture;path=f.ipod/'iPod_Control/iTunes/iTunesDB'
        root,datasets=_datasets(path.read_bytes());parts=[];original={}
        for kind,dataset in datasets.items():
            if kind not in (2,3):parts.append(dataset);continue
            rows=list(_list(dataset)[1])
            regular=next(row for row in rows if struct.unpack_from('<Q',row,0x1c)[0]==202)
            regular_index=rows.index(regular)
            regular=bytearray(regular)
            # Distinct, valid past Mac timestamps make raw preservation an
            # exact identity proof independent of the renderer's wall clock.
            for offset in (0x18,0x58):struct.pack_into('<I',regular,offset,0xa0000101)
            rows[regular_index]=bytes(regular)
            duplicate=bytearray(regular);struct.pack_into('<Q',duplicate,0x1c,204)
            # The native writer mirrors non-master playlist ID at +0x44.
            struct.pack_into('<Q',duplicate,0x44,204)
            for offset in (0x18,0x58):struct.pack_into('<I',duplicate,offset,0xa0000202)
            rows.append(bytes(duplicate));parts.append(_rebuilt_dataset(dataset,dataset,rows))
            original[kind]={202:bytes(regular),204:bytes(duplicate)}
        old_tracks={struct.unpack_from('<I',row,0x10)[0]:struct.unpack_from('<Q',row,0x70)[0]
                    for row in _list(datasets[1])[1]}
        value=bytearray(root+b''.join(parts));struct.pack_into('<I',value,8,len(value));path.write_bytes(value)
        plan=self.builder.plan();event=CancellationEvent()
        with operation_scope(event):
            result=stock_ipod.commit_stock_ipod_sync(plan,
                lambda _path:event.request(CancellationReason.USER_CANCEL),should_finalize_partial=user_cancelled)
        self.assertTrue(result.cancelled)
        _root,after=_datasets(path.read_bytes())
        track_ids={struct.unpack_from('<Q',row,0x70)[0]:struct.unpack_from('<I',row,0x10)[0]
                   for row in _list(after[1])[1]}
        for kind,expected in original.items():
            rows={struct.unpack_from('<Q',row,0x1c)[0]:row for row in _list(after[kind])[1]}
            for identity,raw in expected.items():
                normalized=bytearray(raw);offset=_mhods(raw)[1]
                for _ in range(struct.unpack_from('<I',raw,0x10)[0]):
                    old_id=struct.unpack_from('<I',raw,offset+0x18)[0]
                    struct.pack_into('<I',normalized,offset+0x18,track_ids[old_tracks[old_id]])
                    offset+=struct.unpack_from('<I',raw,offset+8)[0]
                self.assertEqual(rows[identity],bytes(normalized),[(at,left,right) for at,(left,right) in enumerate(zip(rows[identity],normalized)) if left!=right][:20])
