"""Render the dashboard and overflow placeholders without connecting a device."""

import math
import os
from pathlib import Path
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtGui import QFontDatabase
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QMenuBar
from loguru import logger

from app.main import _font
from app.mainwindow import MainWindow
from app.panels.plot_panel import Sample, cursor_drag_pointer
from axpp.device import DeviceService
from axpp.protocol import Status


def main() -> None:
    logger.remove()
    application = QApplication([])
    if not QFontDatabase.families():
        for filename in ("msyh.ttc", "msyhbd.ttc", "consola.ttf", "consolab.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / filename))
    application.setFont(_font())
    application.setStyle("Fusion")
    window = MainWindow({}, DeviceService())
    destination = Path(__file__).resolve().parents[1] / "build" / "ui-preview"
    destination.mkdir(parents=True, exist_ok=True)
    try:
        window.connection.set_connected(True)
        window.connection.set_meters(19.72, 29.3)
        window.connection.set_sample_rate(10)
        window.connection.set_mode(False)
        window.connection.set_output(True)
        window.control.set_connected(True)
        window.control.set_output_on(True)
        window.feedback.update_status(Status(4.99, 0, 0, 19.72, 29.3, False, True))
        for index in range(301):
            t = index / 10
            window.plot.add_sample(Sample(t, 5 + 0.008 * math.sin(t / 3), 0, 0, 19.72, 29.3, False, True))
        window.plot._cursor_xs = [3, 12]
        window.plot._redraw()
        window.plot._refresh_cursor_lines()
        for theme in ("dark", "light"):
            window._choose_theme(theme)
            for width, height in ((1440, 900), (1800, 1000), (1180, 760)):
                window.resize(width, height)
                window.show()
                for _ in range(10):
                    application.processEvents()
                window.grab().save(str(destination / f"dashboard-{width}-{theme}.png"))
            for check in window.plot.checks.values():
                check.setChecked(True)
            window.plot.layout_box.setCurrentIndex(1)
            window.resize(1800, 1400)
            for _ in range(10):
                application.processEvents()
            window.grab().save(str(destination / f"dashboard-stack-{theme}.png"))
            window.plot.canvas.grab().save(str(destination / f"plot-stack-cursors-{theme}.png"))
            cursor_drag_pointer().pixmap().save(str(destination / "cursor-drag-pointer.png"))
            window.control.set_page("settings")
            window.splitter.setSizes([650, 1150])
            application.processEvents()
            window.control.grab().save(str(destination / f"settings-fixed-{theme}.png"))
            window.control.set_page("control")
            window.splitter.setSizes([400, 1400])
            window.plot.more_button.click()
            application.processEvents()
            window.plot.more_menu.grab().save(str(destination / f"more-menu-{theme}.png"))
            window.plot.more_menu.hide()
            view = window.plot._master()
            position = window.plot.canvas.mapFromScene(view.sceneBoundingRect().center())
            QTest.mouseClick(window.plot.canvas.viewport(), Qt.MouseButton.RightButton, pos=position)
            application.processEvents()
            context = application.activePopupWidget()
            if isinstance(context, QMenu):
                context.grab().save(str(destination / f"context-menu-{theme}.png"))
                actions = context.actions()
                for action in actions:
                    submenu = action.menu()
                    if submenu is not None and action.text() == "测量游标":
                        submenu.popup(context.mapToGlobal(QPoint(context.width(), 0)))
                        application.processEvents()
                        submenu.grab().save(str(destination / f"context-cursors-{theme}.png"))
                        submenu.hide()
                        break
                context.hide()
            bar = window.findChild(QMenuBar, "menuBar")
            for name, action in zip(("file", "device", "curve", "sequence", "view", "help"), bar.actions()):
                menu = action.menu()
                menu.popup(bar.mapToGlobal(bar.actionGeometry(action).bottomLeft()))
                application.processEvents()
                menu.grab().save(str(destination / f"menu-{name}-{theme}.png"))
                menu.hide()
            window.plot.layout_box.setCurrentIndex(0)
            for key, check in window.plot.checks.items():
                check.setChecked(key in ("voltage_v", "current_a"))
        print(destination)
    finally:
        window.close()
        application.processEvents()
        window.deleteLater()
        application.sendPostedEvents(None, QEvent.Type.DeferredDelete)


if __name__ == "__main__":
    main()
