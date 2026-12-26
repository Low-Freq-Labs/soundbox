"""One joined worker chain and one footer per USB playlist deletion."""
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Slot
from PySide6.QtWidgets import QMessageBox

from soundbox.device_operations import DeviceCommand, Phase, adapter_result
from soundbox.operation_control import OperationCancelled
from .cdj import CdjWorker, cdj_suspended, suspend_cdj_failure
from .devices import physical_device_key
from .device_export_footer import ExportPanel, footer_message


class PlaylistDelete(QObject):
    def __init__(self, host, request, controller):
        super().__init__(controller)
        self.host = host
        self.controller = controller
        self.coordinator = host._device_coordinator
        self.dev = request.device
        self.role = request.role
        self.identity = self.coordinator.mounts[self.dev]
        self.coordinator.bind_physical(self.dev, physical_device_key(self.dev, getattr(host, '_mount_snapshot', ())))
        self.key = (self.dev, request.role + '-delete', self.identity.mount_epoch)
        self.footer = controller.footer
        self.panel = self.footer.panels.get(self.key) or ExportPanel(host)
        label = f'{Path(self.dev).name} · USB'
        self.footer.register(self.key, label, self.panel)
        self.footer.begin(self.key)
        self.panel.cancel.setToolTip(f'Cancel {label} playlist deletion')
        self.panel.cancel.setAccessibleName(self.panel.cancel.toolTip())
        self.panel.cancel.clicked.connect(self.cancel)
        self.panel.progress.setAccessibleName(f'{label} playlist deletion')
        self.panel.progress.setValue(0)
        self.panel.progress.show()
        self.state = None
        self.plan = None
        self.snapshot = None
        self.closed = False

    def cancel(self):
        if self.state and not self.closed and not self.panel.finalizing:
            from soundbox.operation_control import CancellationReason, request_cancel
            request_cancel(self.state.cancellation, CancellationReason.USER_CANCEL)
            self.panel.cancel.setEnabled(False)
            self.status('Cancelling')

    def status(self, message):
        counter = self.panel.counter
        counter.setText(message)
        counter.setFixedWidth(max(counter.fontMetrics().horizontalAdvance(text)
                                  for text in (message, 'Preparing', 'Cancelling', 'Finalizing')) + 8)
        counter.show()
        self.panel.arrange()

    def start(self, operation, complete, label, intent):
        self.status(label)
        phase = Phase.EXECUTING if intent.startswith('commit') else Phase.PLANNING
        worker = CdjWorker(operation)
        command = DeviceCommand(self.identity, intent, domain='cdj')
        try:
            if self.state is None:
                self.state = self.coordinator.begin(command, worker, phase, independent=True)
            else:
                self.state.phase = Phase.READY
                self.coordinator.handoff(self.state.worker, command, worker, phase)
        except Exception as error:
            worker.deleteLater()
            self.finish(error)
            return
        worker.device_command = self.state.command
        worker.stop = self.state.cancellation
        worker.detail_progress.connect(self.progress)

        def joined(captured):
            try:
                complete(captured.result, captured.stop.is_set())
            except Exception as error:
                self.finish(error)

        self.controller.tasks.start(worker, joined)
        self.host._update_device_action_state()

    @Slot(str, object, object, str)
    def progress(self, stage, done, total, _path):
        if self.closed:
            return
        bar = self.panel.progress
        # Count the file checks, publication and retirement as separate stages.
        ranges = {'CDJ checking removals': (0, 300), 'CDJ checking': (300, 300),
                  'CDJ publishing': (600, 300), 'CDJ cleanup': (900, 90)}
        if stage in ranges and total > 0:
            start, span = ranges[stage]
            bar.setValue(max(bar.value(), start + span * min(done, total) // total))
        if stage == 'CDJ finalizing':
            self.panel.cancel.hide()
            self.status('Finalizing')
            self.panel.finalizing = True

    def publish(self, plan, cancelled, current, read):
        from soundbox import cdj_transaction
        if isinstance(plan, Exception):
            self.finish(plan)
            return
        self.plan = plan
        if cancelled or not current():
            self.finish(OperationCancelled('USB playlist delete cancelled'))
            return
        if not plan.requires_commit:
            self.finish(unchanged=True)
            return
        self.state.phase = Phase.READY

        def commit(cancel, progress):
            if cancel() or not current():
                raise OperationCancelled('USB changed before playlist deletion')
            result = cdj_transaction.commit(plan, should_cancel=cancel, on_progress=progress)
            try:
                self.snapshot = read()
            except Exception as error:
                from soundbox.operation_control import CommittedOperationError
                raise CommittedOperationError(f'Playlist deleted. Refresh needed to load the USB. {error}') from error
            return result

        def admit():
            if self.closed:
                return
            if self.state.cancellation.is_set() or not current() or not self.coordinator.current(self.state.command):
                self.finish(OperationCancelled('USB playlist delete cancelled'))
            elif not self.coordinator.copy_allowed(self.state.command, excluding=self.state):
                self.controller.waiting_deletes.add(self)
                self.status('Waiting')
                QTimer.singleShot(100, self, admit)
            else:
                self.controller.waiting_deletes.discard(self)
                self.start(commit, lambda result, _: self.finish(result), 'Deleting', 'commit-cdj-delete')
        admit()

    def finish(self, result=None, *, unchanged=False):
        if self.closed:
            return
        self.closed = True
        self.controller.waiting_deletes.discard(self)
        self.deleteLater()
        self.panel.cancel.clicked.disconnect(self.cancel)
        if self.plan is not None:
            self.plan.close()
        if self.state:
            self.coordinator.publish(self.state.worker, adapter_result(self.state.command, result))
            self.coordinator.finished(self.state.worker)
        host = self.host
        suspend_cdj_failure(host, self.identity, result)
        attached = self.coordinator.mounts.get(self.dev) == self.identity
        cancelled = isinstance(result, OperationCancelled)
        failed = isinstance(result, Exception) and not cancelled
        if failed:
            message = footer_message(str(result), 'Playlist deletion failed') or 'Playlist deletion failed'
        elif cancelled:
            message = 'Playlist delete cancelled'
        else:
            message = 'No USB playlist changes needed' if unchanged else 'Playlist delete complete ✓'
            self.panel.progress.setValue(1000)
        self.panel.counter.hide()
        if cancelled or failed:
            self.panel.progress.hide()
        self.panel.caption.setText(message)
        self.footer.finish(self.key, failed=failed, completed=not failed)
        if not attached:
            self.footer.remove(self.key)
        if host._shutting_down or self.controller.closed:
            return
        if attached and self.snapshot is not None:
            host._usb_view_cache[self.dev] = self.snapshot
            if (host._current_device_path == self.dev
                    and (host._current_device_role or 'generic_usb') == self.role):
                host._present_usb_device(self.dev)
        if attached and getattr(result, 'committed', False) and not cdj_suspended(host, self.dev):
            host._usb_view_requests.add(self.dev)
        host._update_device_action_state()
        host._sync_cue_editing()
        connections = vars(host).get('_device_connections')
        if connections:
            connections.schedule()
        self.controller.kick()
        if failed and attached:
            QMessageBox.warning(host, f'{Path(self.dev).name} · USB', message)
