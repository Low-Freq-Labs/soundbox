"""Playlist/device selection and one queue over the existing guarded exporters."""
from dataclasses import dataclass, replace
import logging
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox,
    QHBoxLayout, QLabel, QMainWindow, QMessageBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from soundbox.manifest import playlist_key
from soundbox.device_operations import Phase
from soundbox.operation_control import OperationCancelled
from .devices import device_export_readiness, device_facts, device_target_profile, human
from . import theme


class DeviceRequestNotStarted(RuntimeError):
    """A desktop request refused before any device backend was admitted."""

    def __init__(self,message):
        super().__init__(message)
        self.recovery_status='not needed'


@dataclass(frozen=True)
class CompletedDualExport:
    plan: object
    result: object
    track_total: int
    playlist_keys: frozenset[str]
    playlist_names: tuple[str, ...]


def _retire_dual_capture_queue(host,device,owner,presentation,*,keep_presentation=False):
    """A refused capture retires its queue, never a replacement generation."""
    if owner is None or getattr(host,'_dual_batch_generation',None) is not owner:
        return False
    earlier_saved=any(value is not None for _plan,value in host._dual_batch_results)
    host._dual_sync_queue.pop(device,None)
    if host._dual_active_device in {'',device}:
        host._dual_active_device=''
        host._dual_active_playlist_keys.clear()
        host._dual_active_preconfirmed=False
        host._dual_active_confirmed=False
        host._dual_active_action='sync'
        host._dual_active_track_total=0
    host._reset_dual_batch()
    if (not keep_presentation and presentation is not None and getattr(host,'_ipod_export_progress',None) is presentation
            and getattr(host,'_ipod_export_device','')==device):
        host._ipod_export_progress=None
        host._ipod_export_device=''
    return earlier_saved


def queue_failure_guidance(host):
    text='Remaining playlists were stopped.'
    refresh_error=getattr(host,'_device_finalization_error',None)
    if refresh_error is not None:
        text+='\n\nFinal device refresh also failed:\n'+device_attention_text((str(refresh_error),))
    return text


def stock_export_summary(plan):
    """Expected format omissions are a result summary, not a failed export."""
    count=getattr(plan,'source_track_count',None)
    if type(count) is not int:return '', ''
    omitted=tuple(getattr(plan,'omissions',()))
    suffix=f' · {count} songs' + (f' · {len(omitted)} skipped' if omitted else '')
    details=''
    if omitted:
        details='\n\nSkipped for this iPod format:\n'+'\n'.join(
            f'{row.title}: {row.reason}' for row in omitted[:20])
        if len(omitted)>20:details+=f'\n…and {len(omitted)-20} more'
    return suffix,details


def device_result_warnings(result):
    notices=[]
    for obj in (result,getattr(result,'stock',None)):
        if obj is None:continue
        notices.extend(str(getattr(obj,key,'')) for key in ('shadow_warning','artwork_warning','catalog_warning')
                       if getattr(obj,key,''))
        cleanup=tuple(map(str,getattr(obj,'cleanup_failures',())))
        if cleanup:notices.append('Some device files could not be removed:\n'+'\n'.join(cleanup))
    return tuple(dict.fromkeys(notices))


def device_result_notices(result):
    """Optional association limits are diagnostics, not failed device work."""
    return tuple(dict.fromkeys(str(getattr(obj,'catalog_notice',''))
        for obj in (result,getattr(result,'stock',None))
        if obj is not None and getattr(obj,'catalog_notice','')))


def device_attention_text(issues):
    """Keep the failure visible without repeating a successful export report."""
    notes=tuple(dict.fromkeys(str(issue).strip() for issue in issues if str(issue).strip()))
    shown=[];clipped=False
    for note in notes[:3]:
        lines=note.splitlines()
        brief='\n'.join(lines[:5])
        if len(brief)>500:
            brief=brief[:497]+'…'
            clipped=True
        if len(lines)>5:clipped=True
        shown.append(brief)
    if len(notes)>3:clipped=True
    if clipped:shown.append('Additional failure details are retained in the export log.')
    return '\n\n'.join(shown) or 'The device operation needs attention. Review the export log before retrying.'


def device_failure_outcome(error,*,phase='unknown',committed=False,earlier_exports_saved=False):
    """Only transaction evidence establishes a commit or completed rollback."""
    if committed or getattr(error,'committed',False):
        return 'Device changes were committed; the operation did not finish.'
    if getattr(error, 'device_write_interrupted', False):
        return ('Keep the recovery files. Eject normally and check the device connection. '
                'After reconnecting, use Sync to verify existing copies and finish the pending playlists.')
    recovery=getattr(error,'__dict__',{}).get('recovery_status')
    if earlier_exports_saved and (phase=='plan' or recovery=='not needed'):
        return 'This queued job made no device changes. Earlier exports remain saved.'
    if recovery=='not needed':
        return 'The operation stopped before device writes. No device files were changed.'
    if recovery=='rolled back':
        return 'The device rollback completed.'
    if recovery=='recovery required':
        return ('The device rollback was incomplete. Keep the recovery files; '
                'recovery needs review before retrying.')
    if phase=='plan':return 'No device files were changed.'
    return 'Device recovery status could not be established. Check the device status before retrying.'


def device_failure_text(error,*,phase='unknown',committed=False,earlier_exports_saved=False):
    """Bound the popup while retaining its full cause and outcome in the log."""
    reason=str(error) or type(error).__name__
    outcome=device_failure_outcome(error,phase=phase,committed=committed,
        earlier_exports_saved=earlier_exports_saved)
    traceback=getattr(error,'__traceback__',None)
    recovery=getattr(error,'recovery_directory',None) or getattr(getattr(error,'result',None),'recovery_directory',None)
    logging.getLogger('soundbox').error('Device failure (phase=%s, committed=%s, recovery=%r, recovery_directory=%r): %s\n%s',
        phase,bool(committed or getattr(error,'committed',False)),getattr(error,'recovery_status',None),
        recovery,reason,outcome,exc_info=(type(error),error,traceback) if traceback is not None else None)
    return device_attention_text((reason,outcome))


def present_ipod_failure(host,device,title,error,*,phase='unknown',committed=False,critical=False,guidance='',earlier_exports_saved=False):
    """An owned export batch presents one terminal failure, not two dialogs."""
    committed=bool(committed or getattr(error,'committed',False))
    message=device_failure_text(error,phase=phase,committed=committed,
        earlier_exports_saved=earlier_exports_saved)
    if guidance:
        message+='\n\n'+guidance
        logging.getLogger('soundbox').error('%s: %s',title,guidance)
    host._last_device_failure=dict(device=device,title=title,diagnostic=str(error),
        outcome=device_failure_outcome(error,phase=phase,committed=committed,
            earlier_exports_saved=earlier_exports_saved),
        recovery=getattr(error,'recovery_status',None),committed=committed,guidance=guidance)
    batch=getattr(host,'_export_batch',None)
    target=batch.get('active') if batch else None
    if (target and target.get('path')==device
            and target.get('kind') in {'stock_ipod','dual_boot','rockbox'}):
        failure=error if isinstance(error,Exception) else RuntimeError(str(error))
        if committed and not getattr(failure,'committed',False):
            from soundbox.operation_control import CommittedOperationError
            failure=CommittedOperationError(str(error))
        host._export_target_result(device,failure)
        if batch.get('outcome') in {'failed','attention'}:
            key='note' if batch.get('outcome')=='attention' else 'error'
            batch[key]=device_failure_outcome(error,phase=phase,committed=committed,
                earlier_exports_saved=earlier_exports_saved)+(
                '\n'+guidance if guidance else '')+'\n\n'+str(error)
        return False
    (QMessageBox.critical if critical else QMessageBox.warning)(host,title,message)
    return True


def persist_ipod_export_witness(result,store,device_key):
    """Save only engine-verified readback evidence, off the GUI thread."""
    from soundbox.stock_ipod import StockIpodCommitResult, StockIpodDeleteResult
    from soundbox.stock_ipod_catalog_state import StockCatalogWitness
    stock=getattr(result,'stock',result)
    if not isinstance(stock,(StockIpodCommitResult,StockIpodDeleteResult)):return result
    witness=stock.catalog_witness
    if witness is None:return result
    try:
        if not isinstance(witness,StockCatalogWitness) or witness.device_key!=device_key:
            raise ValueError('The returned comparison cache belongs to another iPod')
        store.save(witness)
    except Exception as exc:
        warning='Device changes saved; the optional Sync comparison cache could not be saved: '+str(exc)
        revised=replace(stock,catalog_warning='\n'.join(filter(None,(stock.catalog_warning,warning))))
        return replace(result,stock=revised) if stock is not result else revised
    return result


def verify_ipod_export_capture(capture,art_cache):
    """Worker-side selected fences and artwork selection, never GUI state."""
    if capture is None:return
    capture.verify_worker()
    if capture.artwork is not None and not art_cache.selection_current(capture.artwork):
        raise ValueError('Selected artwork changed; review it before exporting')


def captured_ipod_noop_result(plan,store):
    """Read back a no-write generation before saving its optional association."""
    from soundbox.dual_ipod import DualIpodSyncPlan,commit_dual_ipod_sync
    from soundbox.stock_ipod import accept_stock_ipod_noop
    if isinstance(plan,DualIpodSyncPlan):
        result=commit_dual_ipod_sync(plan)
        stock_plan=plan.stock
        if stock_plan.catalog_witness is not None and result.stock.catalog_witness is None:
            raise ValueError(result.stock.catalog_warning or 'The iPod changed after its read-only comparison')
    else:
        stock_plan=plan
        result=accept_stock_ipod_noop(plan)
    return persist_ipod_export_witness(result,store,stock_plan.identity_key)


def _device_icon(ipod):
    """Neutral, scalable device outlines; no system icons or device reads."""
    pixmap=QPixmap(96,96);pixmap.setDevicePixelRatio(2);pixmap.fill(Qt.transparent)
    painter=QPainter(pixmap);painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor(theme.TEXT),2,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
    painter.setBrush(Qt.NoBrush)
    if ipod:
        painter.drawRoundedRect(QRectF(9,2,30,44),4,4)
        painter.drawRoundedRect(QRectF(13,7,22,15),1,1)
        painter.drawEllipse(QRectF(16,27,16,16));painter.drawEllipse(QRectF(21,32,6,6))
    else:
        painter.drawRoundedRect(QRectF(12,17,24,29),4,4)
        painter.drawRect(QRectF(16,3,16,14))
        painter.drawLine(21,7,21,11);painter.drawLine(27,7,27,11)
    painter.end()
    return QIcon(pixmap)


class _DeviceChoices(QTreeWidget):
    """Fill the panel evenly with up to five generous device choices."""
    def resizeEvent(self,event):
        super().resizeEvent(event)
        slots=max(1,min(5,self.topLevelItemCount()))
        height=max(68,self.viewport().height()//slots)
        for at in range(self.topLevelItemCount()):
            self.topLevelItem(at).setSizeHint(0,QSize(0,height))


class ExportDialog(QDialog):
    def __init__(self, playlists, devices, *, preferred='', parent=None):
        super().__init__(parent)
        self.setWindowTitle('Export');self.resize(800,600)
        self.setMinimumSize(640,400)
        self._playlists={};self._targets={}
        layout=QVBoxLayout(self);layout.setContentsMargins(16,12,16,12)
        intro=QLabel('Choose playlists and where to export them.')
        intro.setObjectName('SettingsSub');layout.addWidget(intro)
        columns=QHBoxLayout();columns.setSpacing(16);layout.addLayout(columns,1)
        self.playlists=self._column(columns,'Playlists',3)
        self.devices=self._column(columns,'Connected devices',2,devices=True)
        folders={}
        for playlist in playlists:
            key=playlist_key(playlist)
            if key in self._playlists:continue
            parent_item=self.playlists.invisibleRootItem()
            for at,name in enumerate(playlist.folder_path):
                path=tuple(playlist.folder_path[:at+1])
                if path not in folders:
                    item=QTreeWidgetItem(parent_item,[name])
                    item.setFlags(item.flags()|Qt.ItemIsUserCheckable|Qt.ItemIsAutoTristate)
                    item.setCheckState(0,Qt.Unchecked);folders[path]=item
                parent_item=folders[path]
            item=QTreeWidgetItem(parent_item,[playlist.name])
            item.setData(0,Qt.UserRole,key)
            item.setFlags(item.flags()|Qt.ItemIsUserCheckable)
            item.setCheckState(0,Qt.Unchecked)
            item.setToolTip(0,playlist.display_path)
            self._playlists[key]=item
        for target in devices:
            path=target['path']
            reason=target.get('reason', '')
            repeated = sum(row['name'] == target['name'] for row in devices) > 1
            label=target['name']+(f" · {target['label']}" if repeated else '')
            item=QTreeWidgetItem(self.devices,[label + (f' · {reason}' if reason else '')])
            available=target.get('selectable', True)
            item.setFlags((item.flags()|Qt.ItemIsUserCheckable) if available else
                          (item.flags() & ~Qt.ItemIsUserCheckable & ~Qt.ItemIsEnabled))
            item.setIcon(0,_device_icon(target.get('kind') in ('stock_ipod','dual_boot','rockbox')))
            item.setCheckState(0,Qt.Checked if available and len(devices)==1 else Qt.Unchecked)
            item.setToolTip(0,f"{target['label']} · {human(target['free'])} free\n{path}"
                            + (f'\n{reason}' if reason else ''))
            key=(path,target['role']) if target.get('role') else path
            self._targets[key]=(item,target)
        if not devices:
            QTreeWidgetItem(self.devices,['Connect a writable USB or iPod'])
            self.devices.setEnabled(False)
        footer=QHBoxLayout();self.summary=QLabel();self.summary.setObjectName('SettingsSub')
        footer.addWidget(self.summary);footer.addStretch()
        buttons=QDialogButtonBox(QDialogButtonBox.Cancel)
        self.export_button=buttons.addButton('Export',QDialogButtonBox.AcceptRole)
        self.export_button.setDefault(True)
        buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject)
        footer.addWidget(buttons);layout.addLayout(footer)
        self.playlists.itemChanged.connect(self._changed)
        self.devices.itemChanged.connect(self._changed)
        self._changed()

    @staticmethod
    def _column(layout,title,stretch,*,devices=False):
        card=QWidget();card.setObjectName('TrackDetails');box=QVBoxLayout(card)
        box.setContentsMargins(12,12,12,12)
        caption=QLabel(title);box.addWidget(caption)
        tree=_DeviceChoices() if devices else QTreeWidget()
        tree.setObjectName('ExportDevices' if devices else 'ExportPlaylists')
        tree.setHeaderHidden(True)
        tree.setSelectionMode(QAbstractItemView.NoSelection)
        tree.setUniformRowHeights(True);tree.setIndentation(18)
        if devices:
            tree.setRootIsDecorated(False);tree.setIndentation(0)
            tree.setIconSize(QSize(44,44))
        box.addWidget(tree,1);layout.addWidget(card,stretch)
        return tree

    def selection(self):
        keys=[key for key,item in self._playlists.items() if item.checkState(0)==Qt.Checked]
        targets=[target for item,target in self._targets.values()
                 if target.get('selectable', True) and item.checkState(0)==Qt.Checked]
        return keys,targets

    def _changed(self,*_):
        keys,targets=self.selection()
        self.summary.setText(f"{len(keys)} {'playlist' if len(keys)==1 else 'playlists'} · {len(targets)} {'device' if len(targets)==1 else 'devices'}")
        self.export_button.setEnabled(bool(keys and targets))


class ExportSelectionMixin:
    def _export_playlists(self, *, include_views=True):
        if self.lib is None:return []
        extras=self._sync_playlists() if include_views else self._custom_playlists()
        return list({playlist_key(p):p for p in [*self.lib.playlists,*extras]}.values())

    def _show_export_dialog(self, preferred=''):
        if (self.lib is None or getattr(self, '_shutting_down', False)
                or getattr(self, '_state_maintenance', False)):return
        binding=(str(self.lib.source),str(self.lib.source_library_id))
        targets=[]
        for path,profile in self._device_profiles.items():
            if (getattr(self, '_usb_format_device', '')
                    and path in getattr(self, '_usb_format_volumes', (self._usb_format_device,))):continue
            facts=device_facts(path,cached_only=True)
            token=self._device_mount_tokens.get(path,0)
            cached=getattr(self,'_stock_view_cache',{}).get(path)
            row=self._usb_device_rows.get(path)
            readiness=device_export_readiness(profile,facts,token,
                stock_snapshot=cached[0] if cached is not None else None)
            name=row[0] if row else Path(path).name
            targets.append(dict(path=path,name=name,role='',
                label=profile.label,free=row[1] if row else facts.free_bytes,
                token=token,uuid=facts.volume_uuid,kind=profile.kind,
                attachment=getattr(getattr(self,'_device_coordinator',None),'mounts',{}).get(path),
                selectable=readiness.selectable,reason=readiness.reason))
        if not targets:
            self._flash_status('Connected devices are being formatted; wait for completion'
                if self._device_profiles else 'Connect a USB or iPod to export')
            return
        dialog=ExportDialog(self._export_playlists(),targets,preferred=preferred,parent=self)
        try:
            if dialog.exec()!=QDialog.DialogCode.Accepted:return
            keys,targets=dialog.selection()
            keys=list(keys);targets=[dict(target) for target in targets]
        finally:
            dialog.deleteLater()
        targets=[target for target in targets if target.get('selectable', True)]
        if not keys or not targets:return
        available = {playlist_key(playlist): playlist for playlist in self._export_playlists()}
        if any(key not in available for key in keys):
            self._flash_status('A selected playlist changed; choose its current row again', 15)
            return
        selected = [available[key] for key in keys]
        ipods = []
        for target in targets:
            attachment = target.get('attachment')
            if (attachment is not None and self._device_coordinator.mounts.get(target['path']) != attachment):
                self._flash_status('A selected device changed; choose its current row again', 15)
                continue
            if isinstance(self, QMainWindow) and target['kind'] == 'generic_usb':
                self._begin_cdj_export(target['path'], selected, from_drop=True,
                    drop_target=(target['token'],target['uuid']), target_role=target.get('role') or 'generic_usb')
            else:
                ipods.append(target)
        if not ipods:
            return
        if isinstance(self, QMainWindow):
            for target in ipods:
                identity = self._device_coordinator.mounts.get(target['path'])
                facts = device_facts(target['path'], cached_only=True)
                if (identity != target.get('attachment')
                        or (self._device_mount_tokens.get(target['path'], 0), facts.volume_uuid)
                        != (target['token'], target['uuid'])):
                    self._flash_status('A selected iPod changed; choose the connected target again', 15)
                    continue
                from .ipod_playlist_preview import handle_pending_export
                if handle_pending_export(self, target['path'], target['kind'], selected):
                    continue
                if target['kind'] == 'stock_ipod':
                    self._begin_stock_ipod_sync(target['path'], selected)
                elif target['kind'] == 'dual_boot':
                    self._start_confirmed_dual_jobs(target['path'], selected)
                else:
                    self._begin_rockbox_ipod_sync(target['path'], selected)
            return
        if getattr(self, '_export_batch', None) or self._device_operation_owned(''):
            for target in ipods:
                self._queue_dual_ipod_playlists(target['path'], selected)
            return
        targets = ipods
        self._export_batch=dict(binding=binding,keys=keys,pending=list(targets),active=None,
            results=[],outcomes=[],cancelled=False,error='',started=False)
        self._update_device_action_state()
        self._start_next_export_target()

    def _start_next_export_target(self):
        batch=getattr(self,'_export_batch',None)
        if batch is None or self._shutting_down or batch['active'] is not None:return
        from .cdj import _source_edits_pending,_source_edits_error
        # Generic USB retains its source-save contract. Each iPod target uses
        # its own selected, durable capture and must not inherit another
        # target's native migration error or paused backlog.
        while (not batch['cancelled'] and batch['pending']
               and batch['pending'][0]['kind'] not in {'stock_ipod','dual_boot','rockbox'}):
            error=_source_edits_error(self)
            if not error:break
            target=batch['pending'].pop(0)
            batch['results'].append((target['name'],error))
            batch.setdefault('outcomes',[]).append('failed')
        if batch['cancelled'] or not batch['pending']:
            self._export_batch=None
            # Source waiting owns no device; a different command may now own
            # the progress controls. Ending this batch must not hide its work.
            if not self._device_operation_owned():
                self._stop_pulse();self.cancel_btn.setVisible(False);self.progress.setVisible(False)
            self._update_device_action_state()
            outcomes=batch.get('outcomes',[])
            completed=sum(outcome in {'complete','attention'} for outcome in outcomes)
            failed=any(outcome in {'failed','attention'} for outcome in outcomes)
            cancelled=batch['cancelled'] or 'cancelled' in outcomes
            self._last_export_batch_results=tuple(batch['results'])
            if not failed and (completed or cancelled):
                summaries=tuple(batch.get('summaries',{}).values())
                summary=(summaries[0][1] if len(summaries)==1 and completed==1 else
                         ' · '+'; '.join(name+text for name,text in summaries) if summaries else '')
                presentation=getattr(self,'_ipod_export_progress',None)
                if not cancelled and batch.get('active_kind') in {'stock_ipod','dual_boot'} and presentation is not None:
                    from .app import MainWindow
                    self._set_device_progress(1000)
                    MainWindow._complete_ipod_export_presentation(self,presentation)
                else:
                    self._flash_status(('Export cancelled' if cancelled else 'Export complete')
                        + (f' — {completed} target(s) completed' if completed else '')
                        + (summary if not cancelled else ''),15)
            else:
                issues=[f'{name}: {note}' for index,(name,note) in enumerate(batch['results'])
                        if index>=len(outcomes) or outcomes[index] in {'failed','attention'}]
                QMessageBox.warning(self,'Export needs attention',
                    device_attention_text(issues or ['No targets were exported.']))
            if getattr(self, '_usb_format_device', ''):self._show_usb_format_status()
            return
        if self._device_operation_owned(''):
            QTimer.singleShot(100,self._start_next_export_target)
            return
        if (batch['pending'][0]['kind'] not in {'stock_ipod','dual_boot','rockbox'}
                and _source_edits_pending(self)):
            self._start_pulse('Waiting for source edits')
            self.cancel_btn.setVisible(True)
            QTimer.singleShot(100,self._start_next_export_target)
            return
        target=batch['pending'].pop(0);batch['active']=target
        batch['active_kind']=target['kind']
        batch['error']='';batch['started']=False;batch['outcome']='';batch['note']=''
        try:
            if self.lib is None or (str(self.lib.source),str(self.lib.source_library_id))!=batch['binding']:
                raise ValueError('Source library changed; choose playlists again')
            available={playlist_key(p):p for p in self._export_playlists()}
            if any(key not in available for key in batch['keys']):
                raise ValueError('A selected playlist was removed; choose playlists again')
            playlists=[available[key] for key in batch['keys']]
            dev=target['path']
            self._validate_export_target(dev,device_facts(dev,cached_only=True))
            if target['kind'] == 'generic_usb':
                options=dict(from_drop=True,drop_target=(target['token'],target['uuid']))
                if target.get('role'):options['target_role']=target['role']
                self._begin_cdj_export(dev,playlists,**options)
            elif target['kind']=='stock_ipod':
                from .stock_catalog_sync import stock_export_selection
                expanded,stock_scope=stock_export_selection(self,dev,playlists)
                playlists=list(expanded)
                catalog_selections=()
                if (stock_scope is None or not stock_scope.removed_keys) and getattr(self,'_stock_view_cache',{}).get(dev):
                    from .stock_catalog_sync import source_sync_selection
                    catalog_selections=source_sync_selection(self,dev,playlists)
                if catalog_selections:
                    from .stock_catalog_sync import request_sync
                    request_sync(self,catalog_selections,device=dev,confirmed=True,
                                 source_playlists=playlists)
                else:
                    self._begin_stock_ipod_sync(dev,playlists,
                        **({'_stock_export_scope':stock_scope,'reconcile':bool(stock_scope.removed_keys)}
                           if stock_scope is not None else {}))
            elif target['kind']=='dual_boot':
                self._begin_dual_ipod_sync(dev,playlists)
            else:
                self._on_device_drop(dev,[('rb',p.display_path) if p.pid else ('sbview','collection') if p.name=='Collection'
                    else ('sbview','artists') if p.name=='Artists' else ('cust',p.name) for p in playlists],_from_export=True)
            source_wait = any(command.get('batch') is batch and command.get('batch_target') is target
                              for command in (getattr(self, '_source_sync_waiting', None) or ()))
            batch['started']=bool(self._device_operation_owned('') or self._cdj_waiting or source_wait)
            if not batch['started'] and not batch.get('error'):batch['error']='Export did not start or was cancelled'
        except Exception as exc:
            batch['error']=str(exc)
            if self.lib is None or (str(self.lib.source),str(self.lib.source_library_id))!=batch['binding']:
                batch['results'].extend((remaining['name'],batch['error']) for remaining in batch['pending'])
                batch.setdefault('outcomes',[]).extend('failed' for _ in batch['pending'])
                batch['pending'].clear()
        self._maybe_finish_export_target()

    def _validate_export_target(self,dev,facts):
        batch=getattr(self,'_export_batch',None)
        target=batch['active'] if batch else None
        if target and target['path']==dev:
            profile=device_target_profile(self._device_profiles.get(dev),target.get('role',''))
            if ((getattr(self, '_usb_format_device', '') and
                    dev in getattr(self, '_usb_format_volumes', (self._usb_format_device,)))
                    or not profile or profile.kind!=target['kind'] or not facts.writable
                    or (self._device_mount_tokens.get(dev,0),facts.volume_uuid)!=(target['token'],target['uuid'])):
                raise ValueError('Device disconnected or changed; select the connected device again')

    def _maybe_finish_export_target(self):
        batch=getattr(self,'_export_batch',None)
        if (batch is None or batch['active'] is None or self._shutting_down
                or self._device_operation_owned('') or self._cdj_waiting):return
        if any(command.get('batch') is batch and command.get('batch_target') is batch['active']
               for command in (getattr(self, '_source_sync_waiting', None) or ())):return
        target=batch['active']
        outcome=batch.get('outcome') or ('cancelled' if batch['cancelled'] else
            'failed' if batch['error'] or not batch['started'] else 'complete')
        note=batch.get('note') or batch['error'] or ('Cancelled' if outcome=='cancelled' else
            'Export complete' if outcome=='complete' else 'Export did not start')
        batch['results'].append((target['name'],note))
        batch.setdefault('outcomes',[]).append(outcome)
        batch['active']=None
        QTimer.singleShot(0,self._start_next_export_target)

    def _export_target_result(self,dev,result):
        batch=getattr(self,'_export_batch',None)
        if not (batch and batch['active'] and batch['active']['path']==dev):return
        if getattr(result, 'cancelled', False) and hasattr(result, 'saved_tracks'):
            batch['outcome'] = 'cancelled'
            batch['note'] = f'Cancelled — {result.saved_tracks} of {result.intended_tracks} songs saved'
            return
        from soundbox.report import SyncReport
        if isinstance(result,SyncReport):
            self._export_target_result(dev,[(dev,result)])
            return
        if isinstance(result,Exception):
            from soundbox.operation_control import CommittedOperationError,OperationCancelled
            if isinstance(result,CommittedOperationError) or getattr(result,'committed',False):
                device_failure_text(result)
                batch['outcome']='attention';batch['note']=device_failure_outcome(result)+'\n\n'+str(result)
                return
            cancelled=(isinstance(result,OperationCancelled)
                and not getattr(result,'committed',False)
                and getattr(result,'recovery_status',None) in {None,'not needed','rolled back'})
            batch['error']=str(result) or ('Cancelled' if isinstance(result,OperationCancelled) else 'Export failed')
            if (not cancelled
                    and batch['active'].get('kind') in {'stock_ipod','dual_boot','rockbox'}):
                device_failure_text(result)
                if not (isinstance(result,DeviceRequestNotStarted)
                        and result.__dict__.get('recovery_status')=='not needed'):
                    batch['error']=device_failure_outcome(result)+'\n\n'+batch['error']
            batch['outcome']='cancelled' if cancelled else 'failed'
            batch['note']=''
            return
        if isinstance(result,list):
            selected=[report for path,report in result if path in {dev,'(worker)'}]
            errors=[report for report in selected if isinstance(report,str)]
            reports=[report for report in selected if isinstance(report,SyncReport)]
            errors.extend(error for report in reports for playlist in report.playlists for error in playlist.errors)
            errors.extend(f'{playlist.name}: {playlist.missing} missing song(s), {playlist.conflicts} conflicting file(s)'
                for report in reports for playlist in report.playlists if playlist.missing or playlist.conflicts)
            if errors:
                batch['outcome']='failed';batch['error']='; '.join(errors)
            elif any(report.cancelled for report in reports) or not result and getattr(self,'_cancelling',False):
                batch['outcome']='cancelled';batch['note']='Cancelled; any verified partial export is retained for retry'
            elif reports:
                batch['outcome']='complete'
            elif not result:
                batch['outcome']='failed';batch['error']='The export returned no result; retry this target'
            return
        from soundbox.stock_ipod import StockIpodCommitResult
        stock=getattr(result,'stock',result)
        if not isinstance(stock,StockIpodCommitResult):return
        warnings=device_result_warnings(result)
        if warnings:
            batch['outcome']='attention';batch['note']='Export saved — needs attention:\n'+'\n'.join(dict.fromkeys(warnings))

    def _export_target_complete(self,dev,note='Export complete'):
        batch=getattr(self,'_export_batch',None)
        if (batch and batch['active'] and batch['active']['path']==dev
                and batch.get('outcome') not in {'failed','cancelled'}):
            if batch.get('outcome')=='attention':
                batch['note']=note
            else:batch['outcome']='complete';batch['note']=note

    def _request_ipod_export_capture(self,kind,dev,playlists,**options):
        """Keep an asynchronous checkpoint bound to its original batch target."""
        from .ipod_export_capture import request_ipod_export
        batch=getattr(self,'_export_batch',None)
        target=batch.get('active') if batch else None
        context=dict(batch=batch if target and target.get('path')==dev else None,
                     batch_target=target)
        queue_owner=(getattr(self,'_dual_batch_generation',None)
            if kind=='dual' and options.get('preconfirmed') else None)
        presentation=(getattr(self,'_ipod_export_progress',None)
            if getattr(self,'_ipod_export_device','')==dev else None)
        coordinator=getattr(self,'_device_coordinator',None)
        identity=coordinator.mounts.get(dev) if coordinator is not None else None
        order_drop=(getattr(self,'_playlist_order_drop',None)
                    if kind=='dual' and options.get('action')=='order' else None)
        def failed(error,request):
            from .export_wait import retire_source_presentation
            batch=request.get('batch');target=request.get('batch_target')
            if batch is not None and (getattr(self,'_export_batch',None) is not batch or batch.get('active') is not target):return
            queue_owned=queue_owner is not None and getattr(self,'_dual_batch_generation',None) is queue_owner
            active=getattr(coordinator,'active',None)
            refresh=bool(queue_owned and not self._shutting_down and identity is not None
                and coordinator.mounts.get(dev)==identity
                and getattr(self,'_device_finalization_token',None) is request.get('view_owner')
                and (active is None or active.phase==Phase.DISCOVERING))
            earlier_saved=_retire_dual_capture_queue(self,dev,queue_owner,presentation,keep_presentation=refresh)
            restore=getattr(self,'_restore_playlist_order_drop',None)
            if restore is not None and order_drop is not None and getattr(self,'_playlist_order_drop',None)==order_drop:
                restore(dev)
            def finish_failure():
                if batch is not None and (getattr(self,'_export_batch',None) is not batch or batch.get('active') is not target):return
                if (presentation is not None and getattr(self,'_ipod_export_progress',None) is presentation
                        and getattr(self,'_ipod_export_device','')==dev):
                    self._ipod_export_progress=None;self._ipod_export_device=''
                if batch is not None:
                    retire_source_presentation(self)
                    self._export_target_result(dev,error)
                    self._maybe_finish_export_target()
                elif not self._shutting_down:
                    retired=retire_source_presentation(self)
                    if getattr(error,'choose_playlists',False):
                        QTimer.singleShot(0,lambda:self._show_export_dialog(preferred=dev)
                                          if not self._shutting_down and self.lib is not None else None)
                    else:
                        notice=self._flash_status if retired else getattr(self,'_background_notice',self._flash_status)
                        if isinstance(error,OperationCancelled) and not getattr(self,'_device_finalization_error',None):
                            notice('iPod export cancelled — earlier exports saved' if earlier_saved
                                else 'iPod request cancelled — no export was started',15)
                            return
                        brief=device_failure_text(error,phase='plan',earlier_exports_saved=earlier_saved).splitlines()[0]
                        prefix=('iPod export stopped — earlier exports saved' if earlier_saved
                            else 'iPod export needs attention')
                        if refresh and getattr(self,'_device_finalization_error',None) is not None:
                            prefix+='; final device refresh failed'
                        notice(prefix+' — '+(brief[:237]+'…' if len(brief)>240 else brief),20)
            if refresh:
                self._finalize_ipod_operation(dev,finish_failure,terminal_text='iPod export stopped',operation_failed=True)
            else:finish_failure()

        def cancelled(request):
            if queue_owner is None or getattr(self,'_dual_batch_generation',None) is not queue_owner:return False
            failed(OperationCancelled('Queued iPod request cancelled before device writes'),request)
            return True

        def ready(capture):
            try:
                capture.require_current(self,dev)
                selected=list(capture.selected_playlists)
                getattr(self,f'_begin_{kind}_ipod_sync')(
                    dev,selected,_export_capture=capture,**options)
            except Exception as exc:
                failed(exc,context)

        try:
            return request_ipod_export(self,kind,dev,playlists,options=options,ready=ready,failed=failed,
                **({'cancelled':cancelled} if queue_owner is not None else {}))
        except Exception as exc:
            failed(exc,context)
            return True

