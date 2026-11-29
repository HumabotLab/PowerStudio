import os
import time
from pathlib import Path
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.main import _font
from app.icons import ActionButton, CONTROL_HEIGHT
from app.panels.connection_bar import ConnectionBar
from app.panels.control_panel import ControlPanel
from app.theme import palette, stylesheet, use


def _application():
    application = QApplication.instance() or QApplication([])
    if not QFontDatabase.families():
        for name in ("msyh.ttc", "segoeui.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / name))
    application.setFont(_font())
    use("dark")
    application.setPalette(palette())
    application.setStyleSheet(stylesheet())
    return application


def test_control_state_changes_preserve_widths_and_control_heights():
    application = _application()
    connection = ConnectionBar()
    panel = ControlPanel(connection.settings)
    panel.resize(380, 720)
    panel.show()
    widths = []
    for connected, output in ((False, None), (True, False), (True, True), (False, None)):
        panel.set_connected(connected)
        connection.set_connected(connected)
        assert connection.link_button.text() == ("断开" if connected else "连接")
        panel.set_output_on(output)
        application.processEvents()
        widgets = (panel.output_button, connection.link_button, connection.port, connection.baud)
        widths.append(tuple(widget.width() for widget in widgets))
        assert all(widget.height() == CONTROL_HEIGHT for widget in widgets)
        assert panel.set_fields[0].box.height() == CONTROL_HEIGHT
    assert len(set(widths)) == 1
    panel.close()


def test_all_five_pages_keep_compact_controls_when_sidebar_expands():
    application = _application()
    connection = ConnectionBar()
    panel = ControlPanel(connection.settings)
    panel.show()
    widgets_by_page = {
        "control": (panel.output_button, connection.settings, panel.set_box, panel.actual_output,
                    connection.port, connection.baud, panel.set_fields[0].box),
        "protect": (panel.protect_box, panel.actual_protect, panel.protect_fields[0].box),
        "list": (panel.list_box, panel.list_combo, panel.list_fields[0].box, panel.write_list),
        "sequence": (panel.sequence.toolbar, panel.sequence.sequence_picker, panel.sequence.table,
                     panel.sequence.loop_group, panel.sequence.loop_current, panel.sequence.loop_step),
        "settings": (panel.appearance_box, panel.theme_combo, panel.pin_combo, panel.confirm_field.box),
    }
    for page_id, widgets in widgets_by_page.items():
        panel.resize(360, 720)
        panel.set_page(page_id)
        application.processEvents()
        baseline = [(widget.x(), widget.width()) for widget in widgets]
        if page_id == "sequence":
            sequence = panel.sequence
            table = sequence.table
            page = panel.stack.currentWidget()
            bar = page.horizontalScrollBar()
            scroll_range = bar.maximum()
            columns = [table.columnWidth(index) for index in range(table.columnCount())]
            visible_width = table.visibleRegion().boundingRect().width()
            assert scroll_range > 0
            assert sequence.add_button.text() == "添加步骤"
            assert sequence.loop_current.width() >= 70
            heading = page.widget().layout().itemAt(0).widget()
            assert heading.objectName() == "pageHeading"
            assert sequence.run_button.parent() is sequence
            assert sequence.run_button.y() < sequence.toolbar.y()
        for width in (480, 700, 360):
            panel.resize(width, 720)
            application.processEvents()
            assert panel.width() == width
            assert [(widget.x(), widget.width()) for widget in widgets] == baseline
            if page_id == "sequence":
                assert [table.columnWidth(index) for index in range(table.columnCount())] == columns
                if width == 480:
                    assert 0 < bar.maximum() < scroll_range
                    assert table.visibleRegion().boundingRect().width() > visible_width
                if width == 700:
                    assert bar.maximum() == 0
                    assert not bar.isVisible()
                if width == 360:
                    assert bar.maximum() == scroll_range
                    assert table.visibleRegion().boundingRect().width() == visible_width
            if page_id == "settings":
                from PySide6.QtWidgets import QLabel
                note = panel.stack.currentWidget().findChild(QLabel, "hint")
                assert note.height() >= note.heightForWidth(note.width())
    panel.close()


def test_sequence_settings_and_table_geometry():
    from app.panels.sequence_panel import KIND_SET

    application = _application()
    panel = ControlPanel()
    panel.resize(600, 720)
    panel.set_page("sequence")
    panel.show()
    application.processEvents()
    try:
        sequence = panel.sequence
        table = sequence.table
        header = table.horizontalHeader()
        last_column = table.columnCount() - 1
        assert sequence.loop_group.geometry().bottom() < sequence.run_button.y()
        assert sequence.loop_current.width() == sequence.loop_step.width()
        assert sequence.run_button.width() == sequence.stop_button.width()
        assert sequence.run_button.text() == "运行选中"
        panel._actual_ovp.ensurePolished()
        value_color = QPalette.ColorRole.WindowText
        assert sequence.loop_current.palette().color(value_color) == panel._actual_ovp.palette().color(value_color)
        assert table.viewport().height() == 0
        assert header.sectionViewportPosition(last_column) + header.sectionSize(last_column) == header.viewport().width()

        sequence.add_step(KIND_SET)
        application.processEvents()
        assert table.viewport().height() == table.rowHeight(0)
        kind_cell = table.cellWidget(0, 2)
        icon, text = (kind_cell.layout().itemAt(index).widget() for index in range(2))
        midpoint = (icon.geometry().left() + text.geometry().right()) / 2
        assert abs(midpoint - kind_cell.rect().center().x()) <= 1

        sequence.clear_rows()
        application.processEvents()
        assert table.viewport().height() == 0
    finally:
        panel.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_status_data_changes_never_resize_summary_or_badges(theme):
    application = _application()
    use(theme)
    application.setPalette(palette())
    application.setStyleSheet(stylesheet())
    connection = ConnectionBar()
    connection.resize(1180, 76)
    connection.show()
    application.processEvents()
    mode_badge = connection.mode_pill.parentWidget()
    temperature_badge = connection.temperature.parentWidget()
    assert mode_badge.icon_view.name == "gauge"
    assert mode_badge.icon_view.tone == "muted"
    widgets = (connection.summary, connection.connection_badge, connection.link_pill, connection.port_name,
               connection.input_voltage, connection.temperature, connection.sample_rate,
               connection.mode_pill, mode_badge, connection.output_pill,
               connection.input_voltage.parentWidget(), connection.temperature.parentWidget(),
               connection.sample_rate.parentWidget(), connection.output_pill.parentWidget())
    baseline = [widget.geometry() for widget in widgets]
    connection.set_connected(True)
    for voltage, temperature, hertz in ((0, 0, 1), (19.72, 29.3, 10), (655.35, 6553.5, 999), (None, None, None)):
        connection.set_meters(voltage, temperature)
        connection.set_sample_rate(hertz)
        for output in (None, True, False):
            connection.set_output(output)
            connection.set_mode(output is True)
            application.processEvents()
            assert mode_badge.icon_view.tone == ("amber" if output is True else temperature_badge.icon_view.tone)
            assert [widget.geometry() for widget in widgets] == baseline
    connection.set_connected(False)
    application.processEvents()
    assert [widget.geometry() for widget in widgets] == baseline
    assert not hasattr(connection, "device_title")
    assert connection.link_pill.parentWidget() is connection.connection_badge
    assert connection.port_name.parentWidget() is connection.connection_badge
    assert connection.temperature.text().startswith("温度")
    assert connection.sample_rate.text().startswith("频率")
    assert connection.mode_pill.text().startswith("模式")
    connection.close()


@pytest.mark.parametrize("theme, background", [("dark", "#252526"), ("light", "#ffffff")])
def test_plot_context_menu_and_axis_submenus_use_app_theme(theme, background):
    from app.panels.plot_panel import PlotPanel
    application = _application()
    use(theme)
    application.setPalette(palette())
    application.setStyleSheet(stylesheet())
    panel = PlotPanel()
    panel.show()
    application.processEvents()
    menu = panel._master().getMenu(None)
    menu.ensurePolished()
    assert menu.palette().color(QPalette.ColorRole.Window).name() == background
    actions = menu.actions()
    for action in actions:
        popup = action.menu()
        if popup is not None:
            popup.ensurePolished()
            assert popup.palette().color(QPalette.ColorRole.Window).name() == background
    panel.close()


def test_button_press_animates_and_releases_without_extra_clicks():
    application = _application()
    button = ActionButton("Test")
    button.resize(100, CONTROL_HEIGHT)
    button.show()
    application.processEvents()
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    QTest.mousePress(button, Qt.MouseButton.LeftButton, pos=button.rect().center())
    assert button.isDown()
    deadline = time.monotonic() + 1
    while button._press_amount <= 0.99 and time.monotonic() < deadline:
        QTest.qWait(20)
    assert button._press_amount > 0.99
    assert not clicks
    QTest.mouseRelease(button, Qt.MouseButton.LeftButton, pos=button.rect().center())
    deadline = time.monotonic() + 1
    while button._press_amount >= 0.01 and time.monotonic() < deadline:
        QTest.qWait(20)
    assert button._press_amount < 0.01
    assert clicks == [True]
    button.close()
