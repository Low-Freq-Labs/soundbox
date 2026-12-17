"""Trackpad input lights the actual visible thumb, including overlay browsers."""
import unittest
import gc
import weakref

from PySide6.QtCore import QCoreApplication,QEvent,QObject,QPoint,QPointF,Qt
from PySide6.QtGui import QWheelEvent,QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QComboBox,QListWidget,QScrollArea,QTableWidget,QTableWidgetItem,QTextEdit,QVBoxLayout,QWidget

from desktop import theme
from desktop.browser_scrollbar import BrowserScrollBar
from desktop.theme_controller import install, _SCROLL_FEEDBACK_IDLE_MS
from desktop.prep_grid import _grid_icon


class ScrollFeedback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([]);cls.controller=install(cls.app)

    def wait_for_idle_feedback(self):
        QTest.qWait(_SCROLL_FEEDBACK_IDLE_MS + 40)
        # qWait can return after a slow GUI callback with an already-due timer
        # still queued. Dispatch that event turn before observing its effect.
        self.app.processEvents()

    def test_trackpad_momentum_keeps_overlay_thumb_in_live_theme_color_then_returns_to_idle(self):
        table=QTableWidget(100,1);table.setItem(0,0,QTableWidgetItem('Track'))
        edge=BrowserScrollBar(table,table.horizontalHeader());table.resize(400,240);table.show();self.app.processEvents()
        previous=(theme.PURPLE,theme.ON_ACCENT)
        try:
            for color in ('#7b2fbe','#16a68f','#ffffff'):
                theme.set_accent(color);self.controller.update()
                event=QWheelEvent(QPointF(30,60),QPointF(30,60),QPoint(0,-8),QPoint(0,-120),Qt.NoButton,Qt.NoModifier,Qt.ScrollUpdate,False)
                self.app.sendEvent(table.viewport(),event);self.app.processEvents()
                self.assertTrue(edge.bar.property('wheelScrolling'))
                image=edge.bar.grab().toImage()
                self.assertTrue(any(image.pixelColor(x,y)==QColor(color) for y in range(image.height()) for x in range(image.width())))
                QTest.qWait(160);self.app.sendEvent(table.viewport(),event);QTest.qWait(180)
                self.assertTrue(edge.bar.property('wheelScrolling'))
                end=QWheelEvent(QPointF(30,60),QPointF(30,60),QPoint(),QPoint(),Qt.NoButton,Qt.NoModifier,Qt.ScrollEnd,False)
                self.app.sendEvent(table.viewport(),end)
                self.assertTrue(edge.bar.property('wheelScrolling'))
                self.assertTrue(edge.bar._soundbox_scroll_feedback.isActive())
                self.wait_for_idle_feedback()
                self.assertFalse(edge.bar.property('wheelScrolling'))
                self.assertFalse(edge.bar._soundbox_scroll_feedback.isActive())
                # A conventional mouse has no phase/end event. Its feedback
                # bridges adjacent ticks and still clears after idle.
                wheel=QWheelEvent(QPointF(30,60),QPointF(30,60),QPoint(),QPoint(0,-120),Qt.NoButton,Qt.NoModifier,Qt.NoScrollPhase,False)
                self.app.sendEvent(table.viewport(),wheel)
                self.assertTrue(edge.bar.property('wheelScrolling'))
                self.wait_for_idle_feedback();self.assertFalse(edge.bar.property('wheelScrolling'))
        finally:
            table.close();table.deleteLater();theme.set_accent(*previous);self.controller.update();self.app.processEvents()

    def test_rapid_reversals_keep_one_highlight_until_idle_and_do_not_change_geometry(self):
        table=QTableWidget(100,1)
        edge=BrowserScrollBar(table,table.horizontalHeader())
        table.resize(400,240);table.show();self.app.processEvents()
        changes=[];geometry=[]
        class Probe(QObject):
            def eventFilter(self,obj,event):
                if event.type()==QEvent.DynamicPropertyChange and bytes(event.propertyName())==b'wheelScrolling':
                    changes.append(bool(obj.property('wheelScrolling')))
                if event.type() in (QEvent.Hide,QEvent.Show,QEvent.Resize):
                    geometry.append(event.type())
                return False
        probe=Probe(edge.bar);edge.bar.installEventFilter(probe)
        def wheel(phase,delta):
            event=QWheelEvent(QPointF(30,60),QPointF(30,60),QPoint(0,delta),QPoint(0,delta*15),
                              Qt.NoButton,Qt.NoModifier,phase,False)
            self.app.sendEvent(table.viewport(),event)
            self.app.processEvents()
        try:
            for index in range(12):
                wheel(Qt.ScrollBegin,0)
                wheel(Qt.ScrollUpdate,8 if index%2 else -8)
                wheel(Qt.ScrollEnd,0)
                QTest.qWait((8,16,25,33,67)[index%5])
                self.assertTrue(edge.bar.property('wheelScrolling'))
            self.assertEqual(changes,[True])
            self.wait_for_idle_feedback()
            self.assertEqual(changes,[True,False])
            self.assertEqual(geometry,[])
        finally:
            table.close();table.deleteLater();self.app.processEvents()

    def test_phaseless_wheel_ticks_bridge_gaps_and_end_alone_does_not_light_an_axis(self):
        table=QTableWidget(100,1)
        edge=BrowserScrollBar(table,table.horizontalHeader())
        table.resize(400,240);table.show();self.app.processEvents()
        try:
            self.controller._scroll_feedback(edge.bar,phase=Qt.ScrollEnd)
            self.assertFalse(edge.bar.property('wheelScrolling'))
            self.assertFalse(hasattr(edge.bar,'_soundbox_scroll_feedback'))
            for _ in range(3):
                self.controller._scroll_feedback(edge.bar)
                QTest.qWait(50)
                self.assertTrue(edge.bar.property('wheelScrolling'))
            self.wait_for_idle_feedback()
            self.assertFalse(edge.bar.property('wheelScrolling'))
        finally:
            table.close();table.deleteLater();self.app.processEvents()

    def test_bar_start_marker_uses_the_same_fixed_red_as_quantize(self):
        image=_grid_icon('downbeat').pixmap(72,48).toImage()
        self.assertTrue(any(image.pixelColor(x,y)==QColor(theme.GRID_RED) for y in range(image.height()) for x in range(image.width())))
        self.assertIn('color: '+theme.GRID_RED,theme.STATIC_QSS)

    def test_smart_tag_list_scroll_hosts_and_text_dialogs_share_browser_thumb_and_idle_feedback(self):
        from desktop.tag_creation import NewSmartPlaylistDialog
        from soundbox.library import LibraryTag
        dialog = NewSmartPlaylistDialog([LibraryTag(str(i), f'Tag {i}', source_uuid=f'uuid-{i}')
                                        for i in range(80)], [])
        area = QScrollArea();host = QWidget();host.setMinimumSize(250, 2000);area.setWidget(host)
        text = QTextEdit();text.setPlainText('\n'.join(f'Line {i}' for i in range(100)))
        listing = QListWidget();listing.addItems([f'Item {i}' for i in range(100)])
        windows = (dialog, area, text, listing)
        previous = theme.PURPLE, theme.ON_ACCENT
        def contains(image, color):
            return any(image.pixelColor(x,y)==QColor(color)
                       for y in range(image.height()) for x in range(image.width()))
        try:
            theme.set_accent('#16a68f');self.controller.update()
            for window, view in zip(windows, (dialog.tags, area, text, listing)):
                if window is not dialog:window.resize(350, 250)
                window.show();self.app.processEvents();self.app.processEvents()
                with self.subTest(view=type(view).__name__):
                    edge = view._edge_scrollbar
                    self.assertIsInstance(edge, BrowserScrollBar)
                    self.assertIs(edge.bar, view._soundbox_overlay_scrollbar)
                    self.assertEqual(view.verticalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)
                    self.assertGreater(edge.bar.maximum(), 0)
                    self.assertTrue(edge.bar.isVisible())
                    QTest.mouseMove(view.viewport(), QPoint(8, 8));self.app.processEvents()
                    self.assertTrue(contains(edge.bar.grab().toImage(), theme.BORDER))
                    QTest.mouseMove(edge.bar, QPoint(edge.bar.width() // 2, 8));self.app.processEvents()
                    self.assertTrue(contains(edge.bar.grab().toImage(), theme.PURPLE))
                    QTest.mouseMove(view.viewport(), QPoint(8, 8));self.app.processEvents()
                    self.assertTrue(contains(edge.bar.grab().toImage(), theme.BORDER))
                    event = QWheelEvent(QPointF(30,60),QPointF(30,60),QPoint(0,-8),QPoint(0,-120),
                                        Qt.NoButton,Qt.NoModifier,Qt.ScrollUpdate,False)
                    self.app.sendEvent(view.viewport(), event)
                    self.assertTrue(edge.bar.property('wheelScrolling'))
                    self.assertTrue(contains(edge.bar.grab().toImage(), theme.PURPLE))
                    self.assertEqual(edge.bar.value(), edge.native.value())
                    end = QWheelEvent(QPointF(30,60),QPointF(30,60),QPoint(),QPoint(),
                                      Qt.NoButton,Qt.NoModifier,Qt.ScrollEnd,False)
                    self.app.sendEvent(view.viewport(), end);self.wait_for_idle_feedback()
                    self.assertFalse(edge.bar.property('wheelScrolling'))
                    self.assertTrue(contains(edge.bar.grab().toImage(), theme.BORDER))
                window.hide()
        finally:
            for window in windows:window.close();window.deleteLater()
            theme.set_accent(*previous);self.controller.update();self.app.processEvents()

    def test_anonymous_cpp_popup_view_survives_python_host_collection_before_qt_deletion(self):
        from desktop.choices import ComboBox
        # Do not retrieve combo.view(): an explicit Python view reference can
        # mask the anonymous C++ popup wrapper's original collection problem.
        for _ in range(8):
            host = QWidget()
            layout = QVBoxLayout(host)
            plain = QComboBox(host)
            custom = ComboBox(host)
            for combo in (plain, custom):
                combo.addItems([f'Device {index}' for index in range(80)])
                layout.addWidget(combo)
            table = QTableWidget(100, 2, host)
            listing = QListWidget(host)
            listing.addItems([str(index) for index in range(80)])
            layout.addWidget(table)
            layout.addWidget(listing)
            host.resize(500, 400)
            host.show()
            self.app.processEvents()
            try:
                for combo in (plain, custom):
                    combo.showPopup()
                    self.app.processEvents()
                    combo.hidePopup()
                    self.app.processEvents()
            finally:
                host.hide()
                host.close()
                host.deleteLater()
                del table, listing, plain, custom, layout, host, combo
                gc.collect()
                self.app.processEvents()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                self.app.processEvents()
                gc.collect()

    def test_cpp_combo_popup_retains_complete_scrollbar_owner_until_actual_view_destruction(self):
        from desktop.choices import ComboBox
        for cycle in range(3):
            with self.subTest(cycle=cycle):
                host = QWidget()
                layout = QVBoxLayout(host)
                combo = QComboBox(host)
                combo.addItems([f'Device {index}' for index in range(100)])
                custom = ComboBox(host)
                custom.addItems(['Collection', 'Playlist'])
                table = QTableWidget(100, 1, host)
                layout.addWidget(combo)
                layout.addWidget(custom)
                layout.addWidget(table)
                host.resize(400, 240)
                host.show()
                self.assertTrue(QTest.qWaitForWindowExposed(host))
                self.app.processEvents()
                owner_ref = timer_ref = view_ref = None
                try:
                    for reopening in range(3):
                        combo.setCurrentIndex(0)
                        combo.showPopup()
                        self.app.processEvents()
                        self.app.processEvents()
                        view = combo.view()
                        self.assertTrue(QTest.qWaitForWindowExposed(view.window()))
                        self.app.processEvents()
                        edge = view._edge_scrollbar
                        if owner_ref is None:
                            owner_ref = weakref.ref(edge)
                            timer_ref = weakref.ref(edge.timer)
                            view_ref = weakref.ref(view)
                        self.assertIs(owner_ref(), edge)
                        self.assertIs(timer_ref(), edge.timer)
                        self.assertGreater(edge.native.maximum(), edge.native.minimum())
                        self.assertTrue(edge.bar.isVisible())
                        geometry = edge.bar.geometry()
                        self.assertEqual(geometry.right(), view.viewport().geometry().right())
                        event = QWheelEvent(QPointF(30, 60), QPointF(30, 60),
                            QPoint(), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                            Qt.NoScrollPhase, False)
                        self.app.sendEvent(view.viewport(), event)
                        self.app.processEvents()
                        self.assertGreater(edge.native.value(), edge.native.minimum())
                        self.assertEqual(edge.native.value(), edge.bar.value())
                        # Cocoa's combo scroll arrows may resize the viewport
                        # when wheel input begins; the thumb follows that exact
                        # viewport rather than reserving its own layout strip.
                        self.assertEqual(edge.bar.geometry().right(), view.viewport().geometry().right())
                        self.assertEqual(edge.bar.geometry().top(), view.viewport().geometry().top())
                        self.assertEqual(edge.bar.geometry().height(), view.viewport().geometry().height())
                        QTest.keyClick(view, Qt.Key_End)
                        self.assertEqual(view.currentIndex().row(), 99)
                        combo.hidePopup()
                        self.wait_for_idle_feedback()
                        self.assertFalse(edge.bar.property('wheelScrolling'))
                        del edge, view
                        gc.collect()
                        self.assertIsNotNone(owner_ref())
                        self.assertIsNotNone(timer_ref())
                        self.assertIsNotNone(view_ref())
                    custom.showPopup()
                    self.app.processEvents()
                    self.assertTrue(custom.view().property('soundboxThemePainted'))
                    self.assertFalse(hasattr(custom.view(), '_edge_scrollbar'))
                    custom.hidePopup()
                finally:
                    host.close()
                    host.deleteLater()
                    del combo, custom, table, layout, host
                    # Python owners may disappear before Qt processes its
                    # deferred widget deletion. The installed C++ filter must
                    # remain a complete Python owner through this gap.
                    gc.collect()
                    retained_before_destroy = (owner_ref() is not None,
                                               timer_ref() is not None,
                                               view_ref() is not None)
                    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                    self.app.processEvents()
                    gc.collect()
                self.assertEqual(retained_before_destroy, (True, True, True))
                self.assertIsNone(owner_ref())
                self.assertIsNone(timer_ref())
                self.assertIsNone(view_ref())

    def test_hidden_popup_reopens_idle_when_its_trackpad_end_was_not_delivered(self):
        view = QListWidget();view.addItems([str(i) for i in range(100)])
        view.resize(300, 200);view.show();self.app.processEvents()
        try:
            edge = view._edge_scrollbar
            self.controller._scroll_feedback(edge.bar, phase=Qt.ScrollUpdate)
            self.assertTrue(edge.bar.property('wheelScrolling'))
            view.hide();self.app.processEvents()
            self.assertFalse(edge.bar.property('wheelScrolling'))
            view.show();self.app.processEvents()
            self.assertIs(view._edge_scrollbar, edge)
            self.assertFalse(edge.bar.property('wheelScrolling'))
        finally:
            view.close();view.deleteLater();self.app.processEvents()
