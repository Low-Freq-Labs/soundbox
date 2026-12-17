"""Present the explicitly selected device's independently owned footer panel."""
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QStackedWidget, QWidget


class DeviceExportFooter(QObject):
    selection_changed = Signal(object)

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.panels = {}
        self.current_key = None
        self.stack = QStackedWidget(host)
        self.stack.setObjectName('DeviceExportStack')
        self.legacy = vars(host).get('_legacy_status_panel') or QWidget(host)
        self.legacy.setObjectName('DeviceExportPanel')
        layout = getattr(host, '_device_footer_layout', host._status_footer_layout)
        layout.removeWidget(self.legacy)
        self.stack.addWidget(self.legacy)
        layout.addWidget(self.stack, 1)

    def register(self, key, label, panel):
        previous = self.panels.get(key)
        if previous is not None and previous is not panel:
            raise RuntimeError('A different device operation owns this footer')
        self.panels[key] = panel
        panel.setObjectName('DeviceExportPanel')
        if self.stack.indexOf(panel) < 0:
            self.stack.addWidget(panel)

    def select(self, key):
        self.current_key = key if key in self.panels else None
        panel = self.panels.get(self.current_key, self.legacy)
        self.stack.setCurrentWidget(panel)
        self.selection_changed.emit(self.current_key)

    def remove(self, key):
        panel = self.panels.pop(key, None)
        if panel is not None and panel not in self.panels.values():
            self.stack.removeWidget(panel)
        if self.current_key == key:
            self.select(None)


def get_device_export_footer(host):
    footer = vars(host).get('_device_export_footer')
    if footer is None:
        footer = DeviceExportFooter(host)
        host._device_export_footer = footer
    return footer
