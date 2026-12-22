"""SoundBox folder menus and local state changes, independent of source writers."""
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QInputDialog, QMessageBox, QTreeWidgetItem
from .choices import Menu as QMenu, exec_transient_menu

from soundbox import playlist_folders as folders
from .track_menu import source_scope
from .trees import COLLECTION_ROLE, CUSTOM_ROLE, CUSTOM_FOLDER_ROLE, NATIVE_TREE_ROLE


class PlaylistFoldersMixin:
    def _local_edit_capture(self):
        repository=getattr(self,'_state_repository',None)
        epoch=(repository.generation,repository.area.generation) if repository is not None else None
        controller=getattr(self,'unification_controller',None)
        state=controller.state() if controller is not None else None
        return self.lib,source_scope(self.lib),repository,epoch,bool(state and state['customs_done'])

    def _local_edit_current(self,captured):
        library,source,repository,epoch,adopted=self._local_edit_capture()
        if (getattr(self,'_shutting_down',False) or getattr(self,'_state_maintenance',False)
                or adopted or captured[4] or library is not captured[0] or source!=captured[1]
                or repository is not captured[2] or epoch!=captured[3]):
            self._flash_status('Library changed; reopen the playlist action',8);return False
        return True

    def _local_edit_action(self,callback):
        captured=self._local_edit_capture()
        def invoke():
            if self._local_edit_current(captured):return callback()
            return False
        return invoke

    def _local_playlist_token(self, name):
        if name not in self.custom:return None
        if not hasattr(self,'_local_import_tokens'):self._local_import_tokens:dict[str,object]={}
        # Membership edits replace lists; only durable removal/rename ends this
        # destination's lineage. Logical source permits compatible readbacks.
        return self._local_import_tokens.setdefault(name,object())

    def _local_import_capture(self,name):
        token = self._local_playlist_token(name)
        if token is None:return None
        return name,token,*self._local_edit_capture()[1:]

    def _local_import_current(self,captured,name):
        if captured is not None:
            destination,token,source,repository,epoch,adopted=captured
            _library,current_source,current_repository,current_epoch,current_adopted=self._local_edit_capture()
            if (not self._shutting_down and not self._state_maintenance
                    and not adopted and not current_adopted and name==destination and name in self.custom
                    and getattr(self,'_local_import_tokens',{}).get(name) is token
                    and current_source==source and current_repository is repository and current_epoch==epoch):
                return True
        self._flash_status('That playlist changed while importing; choose it again',8)
        return False

    def _local_playlist_tree(self):
        return folders.reconcile(self.custom, self.settings.get('custom_playlist_tree'))

    def _local_parent(self, item=None):
        item = item or self.sb_tree.currentItem()
        if item is None:return ''
        if item.data(0, CUSTOM_FOLDER_ROLE):return item.data(0, CUSTOM_FOLDER_ROLE)
        return item.parent().data(0, CUSTOM_FOLDER_ROLE) if item.parent() else ''

    def _commit_local_tree(self, nodes, custom=None, *, select=None, icon_rename=None):
        # A full-save refusal flushes dirty preferences. Do not stage renamed
        # layout tokens into that flush while an earlier durable ACK owns it.
        if (getattr(self,'_state_publication',False) or getattr(self,'_state_maintenance',False)
                or getattr(self,'_shutting_down',False)):
            if not getattr(self,'_shutting_down',False):self._flash_status('Finishing the current save; try the playlist edit again',8)
            return False
        if not self._local_edit_current(self._local_edit_capture()):return False
        previous = self.custom
        existed = 'custom_playlist_tree' in self.settings
        old_tree = self.settings.get('custom_playlist_tree')
        old_expanded = self.settings.get('custom_playlist_expanded')
        old_icons=self.settings.get('playlist_icons');had_icons='playlist_icons' in self.settings
        from .browser_columns import KEY as column_key,local_changes
        old_columns=self.settings.get(column_key);had_columns=column_key in self.settings
        members = previous if custom is None else custom
        local = getattr(getattr(self, '_state_committer', None), 'local', None)
        if local is not None and local.pending_for(previous.keys() - members.keys()):
            self._flash_status('Save pending for this playlist; retry the edit after saving', 8)
            return False
        column_changes=local_changes(self,previous,members,icon_rename)
        nodes = folders.reconcile(members, nodes)
        if column_changes is not None:self.settings[column_key]=column_changes
        self.custom = {n['playlist']:members[n['playlist']] for n, _ in folders.walk(nodes) if 'playlist' in n}
        self.settings['custom_playlist_tree'] = nodes
        icon_key=getattr(self,'_local_playlist_icon_key',None)
        if isinstance(old_icons,dict) and icon_key:
            icons=dict(old_icons)
            if icon_rename:
                old,new=map(icon_key,icon_rename)
                if old in icons:icons[new]=icons[old]
            for name in previous.keys()-members.keys():icons.pop(icon_key(name),None)
            self.settings['playlist_icons']=icons
        if old_expanded is not None:
            live = {n['folder'] for n, _ in folders.walk(nodes) if 'folder' in n}
            self.settings['custom_playlist_expanded'] = [key for key in old_expanded if key in live]
        if not self._save_state():
            self.custom = previous
            if existed:self.settings['custom_playlist_tree'] = old_tree
            else:self.settings.pop('custom_playlist_tree', None)
            if old_expanded is not None:self.settings['custom_playlist_expanded'] = old_expanded
            if had_icons:self.settings['playlist_icons']=old_icons
            else:self.settings.pop('playlist_icons',None)
            if had_columns:self.settings[column_key]=old_columns
            else:self.settings.pop(column_key,None)
            return False
        # Expire asynchronous destination captures only after canonical success;
        # a refused rename/delete leaves its pending folder import valid.
        tokens=getattr(self,'_local_import_tokens',{})
        for name in previous.keys()-self.custom.keys():tokens.pop(name,None)
        self._refresh_custom()
        if select:
            for item in self.sb_tree.findItems('', Qt.MatchContains | Qt.MatchRecursive):
                if item.data(0, select[0]) == select[1]:
                    parent = item.parent()
                    while parent:
                        parent.setExpanded(True); parent = parent.parent()
                    self.sb_tree.setCurrentItem(item); break
        return True

    def _populate_custom_folders(self, keep_name, keep_folder):
        expanded = set(self.settings.get('custom_playlist_expanded', []))
        root_index=next((i for i in range(self.sb_tree.topLevelItemCount())
                         if self.sb_tree.topLevelItem(i).data(0,NATIVE_TREE_ROLE)),self.sb_tree.topLevelItemCount())
        def add(nodes, parent=None):
            nonlocal root_index
            for node in nodes:
                if 'folder' in node:
                    item = QTreeWidgetItem([node['name']])
                    item.setData(0, CUSTOM_FOLDER_ROLE, node['folder'])
                    item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
                    item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                else:
                    key = node['playlist']
                    item = QTreeWidgetItem([f'★  {key}  ({len(self.custom[key])})'])
                    item.setData(0, CUSTOM_ROLE, key)
                if parent:parent.addChild(item)
                else:
                    self.sb_tree.insertTopLevelItem(root_index,item);root_index+=1
                if 'folder' in node:
                    add(node['children'], item); item.setExpanded(node['folder'] in expanded)
                if (item.data(0, CUSTOM_ROLE) == keep_name and keep_name is not None
                        or item.data(0, CUSTOM_FOLDER_ROLE) == keep_folder and keep_folder is not None):
                    self.sb_tree.setCurrentItem(item)
        add(self._local_playlist_tree())

    def _local_folder_expanded(self, item, expanded):
        key = item.data(0, CUSTOM_FOLDER_ROLE)
        if not key:return
        values = set(self.settings.get('custom_playlist_expanded', []))
        if expanded:values.add(key)
        else:values.discard(key)
        self.settings['custom_playlist_expanded'] = sorted(values)
        self._schedule_settings_save('custom_playlist_expanded')

    def _new_local_playlist(self, parent=None):
        if self.lib is None:
            QMessageBox.information(self, 'Open a library first', 'Load your music library first.'); return
        captured=self._local_edit_capture()
        if not self._local_edit_current(captured):return
        parent = self._local_parent() if parent is None else parent
        value, ok = QInputDialog.getText(self, 'New SoundBox Playlist', 'Name:')
        value = value.strip()
        if not ok or not value:return
        if not self._local_edit_current(captured):return
        try:
            folders.name(value)
            if self._custom_name_taken(value):raise ValueError('That playlist name is already used')
            nodes = self._local_playlist_tree(); folders.children(nodes, parent).append({'playlist':value})
            self._commit_local_tree(nodes, {**self.custom, value:[]}, select=(CUSTOM_ROLE, value))
        except (ValueError, KeyError) as exc:QMessageBox.information(self, 'Could not create playlist', str(exc))

    def _new_local_folder(self, parent=None):
        captured=self._local_edit_capture()
        if not self._local_edit_current(captured):return
        parent = self._local_parent() if parent is None else parent
        value, ok = QInputDialog.getText(self, 'New SoundBox Folder', 'Name:')
        value = value.strip()
        if not ok or not value:return
        if not self._local_edit_current(captured):return
        try:
            nodes = self._local_playlist_tree(); key = str(uuid4())
            folders.children(nodes, parent).append(dict(folder=key, name=value, children=[]))
            folders.validate(nodes)
            self._commit_local_tree(nodes, select=(CUSTOM_FOLDER_ROLE, key))
        except (ValueError, KeyError) as exc:QMessageBox.information(self, 'Could not create folder', str(exc))

    def _rename_local_node(self, kind, key, value=None):
        captured=self._local_edit_capture()
        if not self._local_edit_current(captured):return
        nodes = self._local_playlist_tree()
        try:_siblings, _index, node = folders.locate(nodes, kind, key)
        except KeyError:
            self._flash_status('That '+kind+' has changed; select it again');return
        old = node['name'] if kind == 'folder' else key
        if value is None:
            role=CUSTOM_FOLDER_ROLE if kind=='folder' else CUSTOM_ROLE
            item=next((i for i in self.sb_tree.findItems('',Qt.MatchContains|Qt.MatchRecursive)
                       if i.data(0,role)==key),None)
            return self.sb_tree.rename_inline(item,old,lambda text:
                self._rename_local_node(kind,key,text) if self._local_edit_current(captured) else None)
        value = value.strip()
        if not value or value == old:return
        try:
            folders.name(value); custom = self.custom
            if kind == 'folder':node['name'] = value
            else:
                if self._custom_name_taken(value, exclude_custom=key):raise ValueError('That playlist name is already used')
                node['playlist'] = value
                custom = {value if name == key else name:ids for name, ids in self.custom.items()}
            folders.validate(nodes)
            self._commit_local_tree(nodes, custom, select=(CUSTOM_FOLDER_ROLE if kind == 'folder' else CUSTOM_ROLE,
                                                         key if kind == 'folder' else value),
                                    icon_rename=(key,value) if kind=='playlist' else None)
        except ValueError as exc:QMessageBox.information(self, 'Could not rename '+kind, str(exc))

    def _delete_local_node(self, kind, key):
        captured=self._local_edit_capture()
        if not self._local_edit_current(captured):return
        try:
            nodes = self._local_playlist_tree(); _siblings, _index, node = folders.locate(nodes, kind, key)
        except KeyError:
            self._flash_status('That '+kind+' has changed; select it again');return
        names = [n['playlist'] for n, _ in folders.walk([node]) if 'playlist' in n]
        members = {name: (self._local_playlist_token(name), tuple(self.custom[name])) for name in names}
        label = node['name'] if kind == 'folder' else key
        detail = f' and its {len(names)} playlist(s)' if kind == 'folder' and names else ''
        if QMessageBox.question(self, 'Delete '+kind,
                f'Delete SoundBox {kind} “{label}”{detail}?\nSongs remain in Collection and audio files are preserved.',
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:return
        if not self._local_edit_current(captured):return
        current = self._local_playlist_tree()
        try:siblings, index, reviewed = folders.locate(current, kind, key)
        except KeyError:
            self._flash_status('That '+kind+' has changed; select it again');return
        if reviewed != node or any(self._local_playlist_token(name) is not token
                                   or tuple(self.custom.get(name, ())) != ids
                                   for name, (token, ids) in members.items()):
            self._flash_status('That '+kind+' has changed; review it again before deleting');return
        siblings.pop(index)
        if self._commit_local_tree(current, {name:ids for name, ids in self.custom.items() if name not in names}):
            # Folder selection deliberately leaves the active song view alone.
            # Only a playlist removed from that view needs a new complete page.
            if getattr(self, '_view_key', None) in {'sb:'+name for name in names}:
                self._stash_view()
                self._select_only(self.sb_tree)
                item = self.sb_tree.topLevelItem(0)
                if item and item.data(0, COLLECTION_ROLE):
                    blocked = self.sb_tree.blockSignals(True)
                    try:self.sb_tree.setCurrentItem(item)
                    finally:self.sb_tree.blockSignals(blocked)
                self._show_collection()
                self._restore_view('sb:Collection')

    def _move_local_node(self, token, parent, index):
        kind, _, key = token.partition(':')
        if kind not in ('playlist', 'folder'):return
        try:
            nodes = folders.move(self._local_playlist_tree(), kind, key, parent, index)
            self._commit_local_tree(nodes, select=(CUSTOM_FOLDER_ROLE if kind == 'folder' else CUSTOM_ROLE, key))
        except (ValueError, KeyError) as exc:self._flash_status(str(exc))

    def _new_soundbox_item_menu(self):
        menu = QMenu(self); parent = self._local_parent()
        menu.addAction('New Playlist', self._local_edit_action(lambda:self._new_local_playlist(parent)))
        menu.addAction('New Folder', self._local_edit_action(lambda:self._new_local_folder(parent)))
        exec_transient_menu(menu, QCursor.pos())

    def _soundbox_context_menu(self, pos):
        icon=self.sb_tree.playlist_icon_item_at(pos)
        chooser=getattr(self,'_playlist_icon_menu',None)
        menu=chooser(self.sb_tree,icon) if chooser and icon is not None else None
        if menu is not None:
            exec_transient_menu(menu, self.sb_tree.viewport().mapToGlobal(pos));return
        item = self.sb_tree.itemAt(pos)
        menu = self._local_context_menu(item)
        exec_transient_menu(menu, self.sb_tree.viewport().mapToGlobal(pos))

    def _local_context_menu(self, item):
        parent = self._local_parent(item) if item else ''
        key = item.data(0, CUSTOM_FOLDER_ROLE) if item else None
        kind = 'folder' if key else 'playlist'
        key = key or (item.data(0, CUSTOM_ROLE) if item else None)
        menu = QMenu(self)
        menu.addAction('New Playlist', self._local_edit_action(lambda:self._new_local_playlist(parent)))
        menu.addAction('New Folder', self._local_edit_action(lambda:self._new_local_folder(parent)))
        rename = menu.addAction('Rename', self._local_edit_action(lambda:self._rename_local_node(kind, key))); rename.setEnabled(bool(key))
        delete = menu.addAction('Delete', self._local_edit_action(lambda:self._delete_local_node(kind, key))); delete.setEnabled(bool(key))
        return menu
