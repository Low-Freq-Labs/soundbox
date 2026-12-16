"""Compact, searchable keyboard editor with adjacent controls and explicit conflicts."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from .keyboard import BY_ID, COMMANDS, Keymap, display, event_binding


class BindingDialog(QDialog):
    def __init__(self, keymap, action, parent=None, *, old=""):
        super().__init__(parent)
        self.keymap, self.action = keymap, action
        self.binding = ""
        self.unbind_requested = False
        self.move = False
        self.setWindowTitle("Shortcut · " + BY_ID[action].label)
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        self.prompt = QLabel("Press a key or modifier combination")
        self.prompt.setAlignment(Qt.AlignCenter)
        self.prompt.setMinimumHeight(70)
        self.prompt.setObjectName("ShortcutCapture")
        layout.addWidget(self.prompt)
        self.feedback = QLabel("Esc cancels. Modifier-only keys are ignored.")
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.unbind_button = QPushButton("Unbind")
        self.unbind_button.setEnabled(bool(old and old in keymap.bindings(action)))
        self.unbind_button.clicked.connect(self._unbind)
        buttons.addWidget(self.unbind_button)
        self.save = QPushButton("Save")
        self.save.setEnabled(False)
        self.save.clicked.connect(self.accept)
        buttons.addWidget(self.save)
        layout.addLayout(buttons)
        self.setFocusPolicy(Qt.StrongFocus)
        # Capture before buttons/text fields or a native shortcut can consume it.
        from PySide6.QtWidgets import QApplication
        QApplication.instance().installEventFilter(self)
        self.finished.connect(lambda _result: QApplication.instance().removeEventFilter(self))

    def _unbind(self):
        self.unbind_requested = True
        self.accept()

    def eventFilter(self, obj, event):
        if event.type() not in (QEvent.ShortcutOverride, QEvent.KeyPress, QEvent.KeyRelease):
            return False
        if event.type() != QEvent.KeyPress:
            event.accept()
            return True
        if event.key() == Qt.Key_Escape:
            self.reject()
            return True
        if event.isAutoRepeat():
            return True
        binding = event_binding(event)
        if binding:
            self.binding = binding
            self.prompt.setText(display(binding))
            conflicts = self.keymap.conflicts(binding, self.action)
            self.move = bool(conflicts)
            if conflicts:
                self.feedback.setText("Assigned to " + ", ".join(BY_ID[item].label for item in conflicts)
                                      + ". Move this shortcut to " + BY_ID[self.action].label + "?")
                self.save.setText("Move shortcut")
            else:
                self.feedback.setText("Ready to assign to " + BY_ID[self.action].label)
                self.save.setText("Save")
            self.save.setEnabled(True)
        return True


class KeyboardPage(QWidget):
    def __init__(self, keymap, save, parent=None, *, before_capture=None):
        super().__init__(parent)
        self.keymap, self.save = keymap, save
        self.before_capture = before_capture
        self._expanded_groups = {'Transport'}
        self._search_collapsed = set()
        self._last_query = ''
        self.setFocusPolicy(Qt.StrongFocus)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 16, 0, 0)
        head = QHBoxLayout()
        head.setContentsMargins(24,0,24,0)
        self.search = QLineEdit()
        self.search.setFocusPolicy(Qt.ClickFocus)
        self.search.setPlaceholderText("Find an action or shortcut…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(400)
        self.search.textChanged.connect(self._filter)
        head.addWidget(self.search)
        head.addStretch()
        reset = QPushButton("Reset all…")
        reset.clicked.connect(self._reset_all)
        head.addWidget(reset)
        layout.addLayout(head)
        note = QLabel("Click a shortcut to change it. Add more than one per action. Hold actions release with the key.")
        note.setObjectName("SettingsSub")
        note.setContentsMargins(24,0,24,0)
        note.setWordWrap(True)
        layout.addWidget(note)
        self.message = QLabel()
        self.message.setObjectName("SettingsSub")
        self.message.setContentsMargins(24,0,24,0)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        layout.addWidget(self.scroll, 1)
        self._render()

    def showEvent(self, event):
        super().showEvent(event)
        self.setFocus(Qt.OtherFocusReason)

    def set_keymap(self, keymap):
        self.keymap = keymap
        self._render()

    def _render(self):
        position = self.scroll.verticalScrollBar().value()
        host = QWidget()
        columns = QHBoxLayout(host)
        columns.setContentsMargins(24, 0, 24, 20)
        columns.setSpacing(18)
        sides = []
        for _ in range(2):
            side = QVBoxLayout()
            side.setSpacing(8)
            sides.append(side)
            columns.addLayout(side, 1)
        self.rows, self.groups, self.group_buttons = [], {}, {}
        group = None
        group_index = -1
        for command in COMMANDS:
            if group != command.group:
                group = command.group
                group_index += 1
                card = QWidget()
                box = QVBoxLayout(card)
                box.setContentsMargins(0, 0, 0, 0)
                box.setSpacing(5)
                sides[group_index % 2].addWidget(card)
                header = QToolButton()
                header.setObjectName("SettingsSection")
                header.setText(group)
                header.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
                header.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                header.setCursor(Qt.PointingHandCursor)
                header.setCheckable(True)
                header.clicked.connect(lambda checked, name=group: self._toggle_group(name, checked))
                box.addWidget(header)
                self.groups[group] = card
                self.group_buttons[group] = header
            row = QWidget()
            row.setObjectName("ShortcutRow")
            line = QHBoxLayout(row)
            line.setContentsMargins(10, 4, 10, 4)
            line.setSpacing(6)
            title = QLabel(command.label)
            title.setFixedWidth(175)
            title.setToolTip("Hold to preview; release to return" if command.hold else "Press once")
            line.addWidget(title, 0, Qt.AlignTop)
            controls = QGridLayout()
            controls.setContentsMargins(0, 0, 0, 0)
            controls.setSpacing(5)
            line.addLayout(controls)
            keys = self.keymap.bindings(command.id)
            for index, key in enumerate(keys):
                chip = QWidget()
                chip_line = QHBoxLayout(chip)
                chip_line.setContentsMargins(0, 0, 0, 0)
                chip_line.setSpacing(3)
                button = QPushButton(display(key))
                button.setObjectName("ShortcutKey")
                button.setMinimumWidth(60)
                button.setToolTip("Change " + display(key))
                button.clicked.connect(lambda _checked=False, action=command.id, old=key: self._capture(action, old))
                chip_line.addWidget(button)
                remove = QPushButton("×")
                remove.setObjectName("ShortcutRemove")
                remove.setFixedWidth(25)
                remove.setToolTip("Remove " + display(key))
                remove.clicked.connect(lambda _checked=False, action=command.id, old=key:
                                       self._change(lambda: self.keymap.remove(action, old)))
                chip_line.addWidget(remove)
                controls.addWidget(chip, index // 2, index % 2, Qt.AlignLeft)
            add = QPushButton("Add shortcut…" if not keys else "+")
            add.setToolTip("Add a shortcut for " + command.label)
            add.clicked.connect(lambda _checked=False, action=command.id: self._capture(action))
            controls.addWidget(add, len(keys) // 2, len(keys) % 2, Qt.AlignLeft)
            if command.id in self.keymap.overrides:
                reset = QPushButton("Reset")
                reset.clicked.connect(lambda _checked=False, action=command.id:
                                      self._change(lambda: self.keymap.reset(action)))
                controls.addWidget(reset, (len(keys) + 1) // 2, (len(keys) + 1) % 2, Qt.AlignLeft)
            line.addStretch()
            row.setEnabled(self.keymap.editable)
            box.addWidget(row)
            self.rows.append((command, row))
        for side in sides:
            side.addStretch()
        old = self.scroll.takeWidget()
        if old:
            old.deleteLater()
        self.scroll.setWidget(host)
        self._filter()
        self.scroll.verticalScrollBar().setValue(position)
        if not self.keymap.editable:
            self.message.setText("This keymap uses a newer format. Existing settings were preserved.")

    def _filter(self):
        query = self.search.text().casefold().strip()
        if query != self._last_query:
            self._search_collapsed.clear()
            self._last_query = query
        visible = set()
        for command, row in self.rows:
            text = " ".join((command.group, command.label, *self.keymap.bindings(command.id),
                             *(display(key) for key in self.keymap.bindings(command.id)))).casefold()
            match = all(word in text for word in query.split())
            expanded = (command.group not in self._search_collapsed if query
                        else command.group in self._expanded_groups)
            row.setVisible(match and expanded)
            if match:
                visible.add(command.group)
        for group, card in self.groups.items():
            card.setVisible(group in visible)
            expanded = (group not in self._search_collapsed if query
                        else group in self._expanded_groups)
            header = self.group_buttons[group]
            header.setChecked(expanded)
            header.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)

    def _toggle_group(self, group, expanded):
        if self._last_query:
            if expanded:
                self._search_collapsed.discard(group)
            else:
                self._search_collapsed.add(group)
        elif expanded:
            self._expanded_groups.add(group)
        else:
            self._expanded_groups.discard(group)
        self._filter()

    def _change(self, mutation):
        before = self.keymap.dump()
        try:
            mutation()
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        if not self.save(self.keymap.dump()):
            self.keymap = Keymap(before)
            self.message.setText("Shortcuts were not saved. The previous mappings are still active.")
        else:
            self.message.clear()
        self._render()

    def _capture(self, action, old=""):
        # The recorder consumes releases before the application router sees
        # them. Retire existing physical holds before installing that filter.
        if self.before_capture is not None:self.before_capture()
        dialog = BindingDialog(self.keymap, action, self, old=old)
        if dialog.exec() == QDialog.Accepted:
            if dialog.unbind_requested and old:
                self._change(lambda: self.keymap.remove(action, old))
            elif dialog.binding:
                self._change(lambda: self.keymap.assign(action, dialog.binding, replace=old, move=dialog.move))
        dialog.deleteLater()
        if self.isVisible():
            self.setFocus(Qt.OtherFocusReason)

    def _reset_all(self):
        if QMessageBox.question(self, "Reset keyboard shortcuts", "Reset all customized shortcuts to the defaults?",
                                QMessageBox.Reset | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Reset:
            self._change(lambda: self.keymap.reset())
