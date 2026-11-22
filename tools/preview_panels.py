"""Render the four device pages offscreen for visual review (no device I/O)."""

import os
from pathlib import Path
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFontDatabase

from app.main import _font
from app.panels.connection_bar import ConnectionBar
from app.panels.control_panel import ControlPanel
from app.panels.sequence_panel import KIND_SET
from app.panels.plot_panel import PlotPanel, Sample
from app.theme import palette, stylesheet, use


def main() -> None:
    application = QApplication.instance() or QApplication([])
    application.setStyle("Fusion")
    # The Windows offscreen backend does not enumerate system fonts itself.
    if not QFontDatabase.families():
        for filename in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / filename))
    application.setFont(_font())
    connection = ConnectionBar()
    panel = ControlPanel(connection.settings)
    panel.setObjectName("sidePanel")
    panel.resize(400, 1020)
    panel.set_connected(True)
    panel.set_output_on(True)
    connection.set_connected(True)
    for index, (voltage, current) in enumerate(((12, 1), (24, 2), (30, 3), (5, 0.5))):
        panel.sequence.add_step(KIND_SET)
        data = panel.sequence._rows[-1]
        data["voltage"].setValue(voltage)
        data["current"].setValue(current)
        data["check"].setChecked(index == 0)
    destination = Path(__file__).resolve().parents[1] / "build" / "ui-preview"
    destination.mkdir(parents=True, exist_ok=True)
    for theme in ("dark", "light"):
        use(theme)
        application.setPalette(palette())
        application.setStyleSheet(stylesheet())
        panel.sequence.apply_theme()
        for page in ("control", "protect", "list", "sequence"):
            panel.set_page(page)
            panel.show()
            application.processEvents()
            panel.grab().save(str(destination / f"{page}-{theme}.png"))
        plot = PlotPanel()
        plot._timer.stop()
        for check in plot.checks.values():
            check.setChecked(True)
        for index in range(301):
            plot.add_sample(Sample(index / 10, 5 + index / 1000, 1 + index / 2000,
                                   5 + index / 500, 19.72, 29.3, False, True))
        plot._redraw()
        plot.show()
        for width in (980, 700, 1440):
            plot.resize(width, 600)
            for _ in range(8):
                application.processEvents()
            plot.grab().save(str(destination / f"plot-{width}-{theme}.png"))
        plot.layout_box.setCurrentIndex(1)
        plot.resize(980, 900)
        for _ in range(8):
            application.processEvents()
        plot.grab().save(str(destination / f"plot-stack-{theme}.png"))
        plot.close()
    panel.close()
    print(destination)


if __name__ == "__main__":
    main()
