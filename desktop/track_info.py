"""Track information with complete artwork on its first visible frame."""
from copy import deepcopy
from PySide6.QtCore import Qt, QThread, QEventLoop, QSize
from PySide6.QtGui import QColor, QCursor, QImage, QPixmap
from PySide6.QtWidgets import (QApplication,QDialog,QDialogButtonBox,QGridLayout,QHBoxLayout,
    QLabel,QLineEdit,QMessageBox,QPlainTextEdit,QPushButton,QTabWidget,QVBoxLayout,QWidget)
from .choices import ComboBox as QComboBox
from soundbox.track_info import EDITABLE
from soundbox import metadata_catalog, metadata_fields
from soundbox.rekordbox_write import WriteProofError
from .task_owner import TaskOwner
from .image_decode import read_image
from . import theme


def _edit_identity(library,track):
    return (str(library.source),library.source_kind,library.source_library_id,track.track_id,
            track.native_id,track.source_uuid,str(track.path),str(track.native_path))


def _edit_owner(window):
    repository=getattr(window,'_state_repository',None)
    return (repository,getattr(repository,'generation',None),
            getattr(getattr(repository,'area',None),'generation',None))


def _edit_current(window,owner):
    current=_edit_owner(window)
    return (current[0] is owner[0] and current[1:]==owner[1:] and not getattr(window,'_state_maintenance',False)
            and not getattr(window,'_shutting_down',False))


def _native_form(window,track):
    """Detach exact catalog meanings and raw editor baselines at dialog opening."""
    if window.lib.source_kind!='rekordbox-db':return {},None,None,None
    catalogs=deepcopy(window.lib.source_metadata_catalogs)
    try:
        metadata_catalog.validate(catalogs)
        choices={name:metadata_catalog.choices(catalogs,name) for name in metadata_catalog.TABLES}
    except WriteProofError:
        catalogs={};choices={}
    values={}
    info=getattr(window,'settings',{}).get('track_info',{}).get(track.track_id,{})
    controller=getattr(window,'metadata_controller',None)
    pending=controller.display_fields(track) if controller is not None else {}
    for field in metadata_fields.FIELDS:
        if (field.name in ('title','artist') or field.encoding=='related' or field.column not in track.source_metadata_raw):continue
        if field.editor in info or field.editor in pending:continue
        try:values[field.editor]=metadata_fields.display_value(field.name,track.source_metadata_raw[field.column])
        except WriteProofError:continue  # Browsing remains usable; native admission still rejects these raw types.
    # Musical labels cannot reconstruct a Key ID. A pending catalog gesture
    # carries that exact selected identity independently of its display caption.
    if controller is not None:
        from .metadata_save_controller import is_save,intents,validate_job
        for job in controller.pending:
            if (not is_save(job) or (job['source'],job['library_id'],job['local_id'],job['native_id'],job['track_uuid'],job['path'])!=
                    (str(window.lib.source),window.lib.source_library_id,track.track_id,track.native_id,track.source_uuid,
                     track.source_native_path or str(track.path))):continue
            try:validate_job(job)
            except (ValueError,WriteProofError):continue
            for name,value in intents(job):
                if name in metadata_catalog.TABLES:values[metadata_fields.field_contract(name).editor]=value
        admission=getattr(controller,'admission',None)
        if admission is not None:values.update(admission.editor_values(track))
    return {name:rows for name,rows in choices.items() if rows},values,catalogs,deepcopy(track.source_metadata_raw)


def _themed_wait_cursor():
    cursor=QCursor(Qt.WaitCursor)
    # Use the pinned Cocoa plugin's own wheel so its silhouette and black
    # details stay exact. Other platforms/Qt resources retain their native wait.
    image=QImage(':/qt-project.org/mac/cursors/images/spincursor.png')
    if image.isNull():return cursor
    accent=QColor(theme.PURPLE)
    for y in range(image.height()):
        for x in range(image.width()):
            pixel=image.pixelColor(x,y)
            if pixel.red()==pixel.green()==pixel.blue()==255 and pixel.alpha():
                image.setPixelColor(x,y,QColor(accent.red(),accent.green(),accent.blue(),pixel.alpha()))
    hotspot=cursor.hotSpot()
    return QCursor(QPixmap.fromImage(image),hotspot.x(),hotspot.y())


class ArtworkWorker(QThread):
    def __init__(self, resolve, side=640):
        super().__init__();self.resolve=resolve;self.side=side;self.image=QImage()

    def run(self):
        try:
            source=self.resolve()
            if source and not self.isInterruptionRequested():
                bounds=QSize(self.side,self.side)
                image=read_image(source,bounds=bounds)
                if not image.isNull() and not self.isInterruptionRequested():
                    self.image=image.scaled(bounds,Qt.KeepAspectRatio,Qt.SmoothTransformation)
        except (OSError,ValueError):
            pass


class TrackInfoDialog(QDialog):
    def __init__(self, row, *, artwork=None, pick_art=None, save=None, parent=None, desktop_artwork=True,
                 artwork_current=None, artwork_cache=None,native_choices=None,native_values=None):
        super().__init__(parent)
        self.setWindowTitle('Track information')
        self.row=dict(row);self.controls={};self.save_callback=save
        self._native_choices=deepcopy(native_choices or {});self._native_values=dict(native_values or {})
        self._native_editors=({'lyricist'}|({'key'} if self._native_choices.get('key') else set())
                              if native_values is not None else set())
        self._artwork=artwork;self._pick_art=pick_art;self._image=QImage()
        self._desktop_artwork=desktop_artwork
        self._artwork_current=artwork_current
        self._artwork_cache=artwork_cache
        self._artwork_scope = getattr(artwork_cache, 'scope_owner', None)
        self._owner=TaskOwner(self);self._art_worker=None
        self._art_ready=False;self._art_dirty=False
        self._art_invalid=False
        self._covers=[]
        layout=QVBoxLayout(self);layout.setContentsMargins(16,12,16,12)
        self.tabs=QTabWidget();layout.addWidget(self.tabs,1)
        summary=QWidget();sv=QVBoxLayout(summary);sv.setSpacing(16)
        centered=QHBoxLayout()
        group=QWidget()
        top=QHBoxLayout(group);top.setContentsMargins(0,0,0,0);top.setSpacing(20)
        cover=self._cover(320);top.addWidget(cover,0,Qt.AlignTop);top.addSpacing(20)
        titles=QGridLayout();titles.setHorizontalSpacing(20);titles.setVerticalSpacing(16)
        titles.setContentsMargins(0,48,0,0)
        for at,(key,label) in enumerate((('title','Track title'),('artist','Artist'),('album','Album'))):
            caption=QLabel(label);caption.setObjectName('SettingsSub');titles.addWidget(caption,at,0,Qt.AlignTop)
            value=QLabel(str(row.get(key) or '—'));value.setTextFormat(Qt.PlainText);value.setWordWrap(True)
            value.setMinimumWidth(0)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse);titles.addWidget(value,at,1,Qt.AlignTop)
        titles.setColumnStretch(1,1);titles.setRowStretch(3,1)
        top.addLayout(titles,1);centered.addWidget(group);sv.addLayout(centered)
        details=QWidget();details.setObjectName('TrackDetails');form=QGridLayout(details)
        form.setContentsMargins(14,12,14,12);form.setHorizontalSpacing(18);form.setVerticalSpacing(10)
        for at,(key,label) in enumerate((('time','Time'),('format','File type'),('size','Size'),('dateCreated','Date created'),
                ('sampleRate','Sample rate'),('bitrate','Bitrate'),('playCount','DJ play count'),('location','Location'))):
            value=str(row.get(key) or '—')
            if key=='size' and value.isdigit():
                from .devices import human
                value=human(int(value))
            elif key=='sampleRate' and value!='—':value+=' Hz'
            elif key=='bitrate' and value!='—':value+=' kbps'
            caption=QLabel(label);caption.setObjectName('SettingsSub')
            text=QLabel(value);text.setTextFormat(Qt.PlainText);text.setWordWrap(True);text.setMinimumWidth(0)
            text.setTextInteractionFlags(Qt.TextSelectableByMouse)
            if key=='location':text.setToolTip(value)
            form.addWidget(caption,at,0,Qt.AlignTop);form.addWidget(text,at,1)
        form.setColumnStretch(1,1);sv.addWidget(details);sv.addStretch()
        self.tabs.addTab(summary,'Summary');self.tabs.addTab(QWidget(),'Info')
        self._build_info_tab()
        actions=QHBoxLayout()
        note=QLabel('Edits are saved to the shared rekordbox library.' if native_values is not None else
                    'Edits are saved in SoundBox and used for USB export.');note.setObjectName('SettingsSub')
        if save is None:note.hide()
        actions.addWidget(note);actions.addStretch()
        buttons=QDialogButtonBox(QDialogButtonBox.Close);buttons.rejected.connect(self.reject)
        if save:
            apply=buttons.addButton('Save',QDialogButtonBox.AcceptRole);apply.clicked.connect(self._save)
        actions.addWidget(buttons);layout.addLayout(actions)
        # Both pages determine the initial height, so opening Info never hides
        # its first or last fields inside a second scrolling surface.
        self.resize(800,self.sizeHint().height())

    def prepare_artwork(self):
        """Resolve off-thread before showing, while timers/results keep running.

        This waits only for this dialog's selected cover, never library-wide art
        preparation. No placeholder-to-cover swap reaches the first paint.
        """
        if self._art_ready or self._owner.stopping:return
        loop=QEventLoop()
        self._owner.drained.connect(loop.quit)
        QApplication.setOverrideCursor(_themed_wait_cursor())
        try:
            self._load_artwork()
            if self._owner.pending:loop.exec(QEventLoop.ExcludeUserInputEvents)
        finally:
            QApplication.restoreOverrideCursor()
            self._owner.drained.disconnect(loop.quit)

    def exec(self):
        self.prepare_artwork()
        if self._owner.stopping or self._art_invalid:return QDialog.Rejected
        return super().exec()

    def _cover(self,size):
        cover=QLabel('No artwork');cover.setFixedSize(size,size);cover.setAlignment(Qt.AlignCenter)
        self._covers.append(cover);self._paint_artwork();return cover

    def _paint_artwork(self):
        for cover in self._covers:
            if self._image.isNull():cover.setText('No artwork')
            else:
                ratio=cover.devicePixelRatioF()
                image=QPixmap.fromImage(self._image).scaled(round(cover.width()*ratio),round(cover.height()*ratio),Qt.KeepAspectRatio,Qt.SmoothTransformation)
                image.setDevicePixelRatio(ratio);cover.setPixmap(image)

    def _load_artwork(self):
        if self._owner.stopping:return
        if self._artwork_current is not None and not self._artwork_current():
            self._art_ready=True;self._art_invalid=True;return
        if self._art_worker is not None:
            self._art_dirty=True;return
        if self._artwork is None:
            self._art_ready=True;return
        self._art_dirty=False
        worker=ArtworkWorker(self._artwork,max(640,round(320*self.devicePixelRatioF())))
        self._art_worker=worker
        def retired(w):
            self._art_worker=None
            if self._owner.stopping:return
            if self._artwork_current is not None and not self._artwork_current():
                self._art_ready=True;self._art_invalid=True;return
            if self._art_dirty:
                self._load_artwork();return
            self._image=w.image;self._art_ready=True;self._paint_artwork()
        self._owner.adopt(worker,retired);worker.start()

    def _build_info_tab(self):
        info=self.tabs.widget(1);iv=QVBoxLayout(info)
        iv.setSpacing(10)
        art=QHBoxLayout();art.addStretch();art.addWidget(self._cover(208));art.addSpacing(16)
        choose=QPushButton('Change artwork…');choose.setEnabled(self._pick_art is not None)
        def pick():
            # Publication notifies this dialog after a local save or online
            # fetch actually lands. Returning from the picker is too early.
            if self._pick_art:self._pick_art()
        choose.clicked.connect(pick);art.addWidget(choose);art.addStretch();iv.addLayout(art)
        host=QWidget();grid=QGridLayout(host);grid.setContentsMargins(0,2,0,2)
        grid.setHorizontalSpacing(12);grid.setVerticalSpacing(8)
        visible=[('title','Track title'),('artist','Artist'),('album','Album'),('year','Year'),
            ('releaseDate','Release date'),('bpm','BPM'),('key','Key'),('playCount','DJ play count'),
            ('rating','Rating'),('genre','Genre'),('label','Label'),('color','Color'),
            ('hotCueAutoLoad','Hot cue auto load'),('publishInfo','Publish track information'),
            ('lyricist','Lyricist'),('comments','Comments'),('message','Message'),('myTags','My Tag')]
        for at,(key,label) in enumerate(visible):
            field=QWidget();fl=QVBoxLayout(field);fl.setContentsMargins(0,0,0,0);fl.setSpacing(4)
            caption=QLabel(label);caption.setObjectName('SettingsSub');fl.addWidget(caption)
            value=self._editor_value(key)
            if key in ('color','rating','hotCueAutoLoad') or key in self._native_choices:
                control=QComboBox()
                choices=(self._native_choices[key] if key in self._native_choices else
                    list(enumerate(metadata_catalog.COLOR_NAMES))
                    if key=='color' else [(i,'Unrated' if i==0 else '★'*i) for i in range(6)] if key=='rating'
                    else [('Off','Off'),('On','On')])
                for token,text in choices:control.addItem(text,str(token))
                index=control.findData(value)
                if index<0:
                    caption=(str(self.row['key']) if key=='key' and value=='0' and self.row.get('key') else
                             value if key=='hotCueAutoLoad' and value else
                             'None' if value=='0' else '—' if not value else str(self.row.get(key) or 'Unavailable'))
                    control.addItem(caption,value);index=control.count()-1
                control.setCurrentIndex(index);control.setFixedHeight(28)
            elif key=='comments':
                control=QPlainTextEdit()
                control.setObjectName('TrackComments');control.setPlainText(value);control.setFixedHeight(64)
            else:
                control=QLineEdit();control.setText(value)
            control.setAccessibleName(label)
            editable=self.save_callback is not None and key in EDITABLE|{'title','artist'}|self._native_editors
            if isinstance(control,QComboBox):control.setEnabled(editable)
            else:control.setReadOnly(not editable)
            if key=='bpm':control.setToolTip('Edit BPM with the loaded track’s beatgrid controls')
            if key=='releaseDate':control.setPlaceholderText('YYYY-MM-DD')
            if editable:self.controls[key]=control
            fl.addWidget(control)
            field.setProperty('infoField',key)
            if key=='title':grid.addWidget(field,0,0,1,2)
            elif key=='artist':grid.addWidget(field,0,2)
            elif key=='lyricist':grid.addWidget(field,5,0,1,3)
            elif key=='comments':grid.addWidget(field,6,0,1,3)
            elif key=='message':grid.addWidget(field,7,0)
            elif key=='myTags':grid.addWidget(field,7,1,1,2)
            else:grid.addWidget(field,1+(at-2)//3,(at-2)%3,Qt.AlignTop)
        for column in range(3):grid.setColumnStretch(column,1)
        grid.setRowStretch(8,1)
        iv.addWidget(host,1)

    def _editor_value(self,key):
        return str(self._native_values[key] if key in self._native_values else self.row.get(key) or (
            '0' if key in ('year','playCount','rating','color') else ''))

    def done(self,result):
        self._owner.drain()
        super().done(result)


    def _save(self):
        changes={key:(control.toPlainText() if isinstance(control,QPlainTextEdit) else
                    control.currentData() if isinstance(control,QComboBox) else control.text())
                 for key,control in self.controls.items()}
        changes={key:value for key,value in changes.items() if value!=self._editor_value(key)}
        try:
            if changes and self.save_callback and not self.save_callback(changes):return
        except ValueError as exc:
            QMessageBox.warning(self,'Could not save information',str(exc));return
        self.accept()


def _exec_info(dialog):
    try:
        return dialog.exec()
    finally:
        # A parented dialog otherwise retains its controls/images until app
        # exit. Finish every owned decode before releasing the widget tree.
        dialog._owner.drain()
        dialog.deleteLater()


class TrackInfoMixin:
    def _open_usb_track_info(self,snapshot,song,row):
        if snapshot is None or snapshot.error or snapshot.notice:
            return
        defer=getattr(self,'_defer_device_operation_until_scan_finishes',None)
        if defer and defer(lambda:self._open_usb_track_info(snapshot,song,row)):
            return
        busy=getattr(self,'_device_operation_owned',None)
        if busy and busy():
            self._flash_status('Wait for the current device operation');return
        from soundbox.cdj_usb import read_artwork
        dialog=TrackInfoDialog(dict(row,location=str(snapshot.target)+song.path),
            artwork=lambda:read_artwork(snapshot.target,snapshot.mount_token,song),parent=self,desktop_artwork=False)
        # Keep timer-driven discovery out of this selected read while its
        # TaskOwner dispatches Qt events and joins the finished decoder.
        exporting=getattr(self,'_exporting',False)
        self._exporting=True
        try:
            dialog.prepare_artwork()
        finally:
            self._exporting=exporting
        _exec_info(dialog)

    def _refresh_info_artwork(self,track_ids):
        ids=set(track_ids)
        for dialog in self.findChildren(TrackInfoDialog):
            if (dialog._desktop_artwork and dialog.row.get('id') in ids and not dialog._owner.stopping
                    and (dialog._artwork_scope is self.art_cache.scope_owner
                         if dialog._artwork_scope is not None else
                         dialog._artwork_cache is None or dialog._artwork_cache is self.art_cache)
                    and (dialog._artwork_current is None or dialog._artwork_current())):
                dialog._load_artwork()
        preparation=vars(self).get('_track_info_preparation')
        if preparation is not None:preparation.schedule()

    def _open_track_info(self):
        from .usb_device_view import CdjSong
        if self.stack.currentIndex()==1 and self.device_content_stack.currentIndex()==1:
            self._flash_status('iPod track details are shown in the device view');return
        if self.stack.currentIndex()==1 and self.device_content_stack.currentIndex()==2:
            item=self.usb_device_pages.playlist_tree.currentItem()
            song=item.data(0,Qt.UserRole) if item else None
            if isinstance(song,CdjSong):
                row=dict(self.usb_device_pages._display_rows.get(song.id,{}))
                self._open_usb_track_info(self.usb_device_pages._snapshot,song,row)
                return
            self._flash_status('Select a USB track to view its information');return
        grave=getattr(self,'_grave',None)
        if grave is not None and grave.isVisible():
            from .settings_page import _GRAVE_ROLE
            item=grave.currentItem()
            if item is None or not item.isSelected():
                item=next(iter(grave.selectedItems()),None)
            data=item.data(0,_GRAVE_ROLE) if item is not None else None
            track=self.lib.tracks_by_id.get(data[1]) if self.lib and data else None
            if track is None:
                controller=getattr(self,'graveyard_controller',None)
                row=controller.info(data[1]) if controller and data else None
                if row:
                    tid=data[1]
                    cache=self.art_cache
                    scope_owner = cache.scope_owner
                    entry=controller.entries.get(tid,{})
                    native=entry.get('native') or {}
                    source=(str(self.lib.source),self.lib.source_kind,self.lib.source_library_id) if self.lib else None
                    edit_owner=_edit_owner(self)
                    owns=(source is not None and getattr(controller,'_source_identity',None)==source)
                    def historical_artwork():
                        lookup=getattr(self.art_cache,'historical_image_path',None)
                        return (lookup(tid,source_uuid=native.get('uuid',''),
                                       native_id=native.get('id',''),native_path=entry.get('path',''))
                                if owns and lookup is not None else None)
                    def historical_current():
                        return (self.art_cache.scope_owner is scope_owner and self.lib is not None
                                and _edit_current(self,edit_owner)
                                and (str(self.lib.source),self.lib.source_kind,self.lib.source_library_id)==source)
                    _exec_info(TrackInfoDialog(row,artwork=historical_artwork,parent=self,
                        artwork_current=historical_current,artwork_cache=cache));return
                if controller:controller.schedule()
                self._flash_status('Track is no longer in the library' if data else
                                   'Select a Graveyard track to view its information');return
        else:
            track=self._selected_track()
            if track is None and self.lib:
                track=self._loaded_info_track()
        if track is None:
            self._flash_status('Select a track to view its information');return
        preparation=vars(self).get('_track_info_preparation')
        if (preparation is not None and (grave is None or not grave.isVisible())
                and preparation.open(track)):
            return
        dialog=self._make_track_info_dialog(track)
        if dialog is not None:_exec_info(dialog)

    def _make_track_info_dialog(self,track,*,wait_manual=True):
        """Build one captured editor; hidden preparation never waits on input."""
        tid=track.track_id
        identity=_edit_identity(self.lib,track)
        edit_owner=_edit_owner(self)
        requests=getattr(self,'_art_requests',None)
        if requests is not None:
            if not wait_manual and requests.manual_pending(tid):return None
            if wait_manual:requests.wait_for_manual(tid)
            selected=self.lib.tracks_by_id.get(tid) if self.lib else None
            if selected is None or _edit_identity(self.lib,selected)!=identity or not _edit_current(self,edit_owner):
                self._flash_status('The song identity changed; reopen Track information before editing');return
            track=selected
        cache=self.art_cache
        scope_owner = cache.scope_owner
        def binding_current():
            selected=self.lib.tracks_by_id.get(tid) if self.lib else None
            return (self.art_cache.scope_owner is scope_owner and selected is not None
                    and _edit_current(self,edit_owner)
                    and _edit_identity(self.lib,selected)==identity)
        def current(*,metadata_save=False):
            if not binding_current():
                self._flash_status('The song identity changed; reopen Track information before editing');return False
            admission=getattr(getattr(self,'metadata_controller',None),'admission',None)
            if getattr(self,'_state_publication',False) and not (metadata_save and admission is not None and admission.enabled):
                self._flash_status('Finishing the current save; try the information edit again',8);return False
            return True
        def save(changes):
            if not current(metadata_save=True):return False
            return (self._save_track_info(tid,changes,native_catalogs=native_catalogs,native_observations=native_observations)
                    if native_catalogs is not None
                    else self._save_track_info(tid,changes))
        def pick_art():
            return self._art_pick(tid) if current() else None
        row=self._row_for(track)
        native_choices,native_values,native_catalogs,native_observations=_native_form(self,track)
        dialog=TrackInfoDialog(row,native_choices=native_choices,native_values=native_values,
            artwork=lambda:self.art_cache.image_path(tid) if binding_current() else None,
            pick_art=pick_art,save=save,parent=self,artwork_current=binding_current,artwork_cache=cache)
        return dialog

    def _save_track_info(self,tid,changes,*,native_catalogs=None,native_observations=None):
        from copy import deepcopy
        from soundbox.track_info import validate
        from soundbox.paths import TITLE_MAX,ARTIST_MAX
        controller=getattr(self,'metadata_controller',None)
        if controller is not None and self.lib and self.lib.source_kind=='rekordbox-db':
            return (controller.enqueue(tid,changes,catalogs=native_catalogs,observations=native_observations)
                    if native_catalogs is not None
                    else controller.enqueue(tid,changes))
        admission=getattr(controller,'admission',None)
        if admission is not None and admission.enabled:
            return admission.enqueue_local(tid,changes)
        extra=validate({k:v for k,v in changes.items() if k not in ('title','artist')})
        for key,limit in (('title',TITLE_MAX),('artist',ARTIST_MAX)):
            if key in changes and (not changes[key].strip() or len(changes[key])>limit):
                raise ValueError(f'{key.title()} must contain 1–{limit} characters')
        before=(dict(self.titles),dict(self.overrides),deepcopy(self.settings.get('track_info',{})))
        if 'title' in changes:self.titles[tid]=changes['title']
        if 'artist' in changes:self.overrides[tid]=changes['artist']
        info=deepcopy(before[2]);info.setdefault(tid,{}).update(extra)
        self.settings['track_info']=info
        if not self._save_state():
            self.titles,self.overrides=before[:2];self.settings['track_info']=before[2];return False
        self.lib.info_overrides=info
        self._invalidate_rows([tid]);self._apply_and_refresh(persist=False)
        self._flash_status('Track information saved in SoundBox')
        return True
