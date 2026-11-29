import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.panels.feedback_panel import FeedbackPanel
from axpp.protocol import Status


@pytest.fixture
def feedback():
    application = QApplication.instance() or QApplication([])
    panel = FeedbackPanel()
    panel.resize(960, 120)
    panel.show()
    application.processEvents()
    yield application, panel
    panel.close()
    panel.deleteLater()
    application.processEvents()


def _status(voltage, current, power, input_voltage=19.72):
    return Status(voltage, current, power, input_voltage, 29.3, False, True)


def _extrema(readout):
    return readout.extrema.maximum.text(), readout.extrema.minimum.text()


def test_extrema_start_with_first_sample_and_track_each_channel(feedback):
    _application, panel = feedback
    assert _extrema(panel.voltage) == ("—", "—")
    assert _extrema(panel.input_voltage) == ("—", "—")
    panel.update_status(_status(5, 1, 5))
    assert _extrema(panel.voltage) == ("5.00", "5.00")
    panel.update_status(_status(4, 2, 8, input_voltage=18.23))
    panel.update_status(_status(6, 0.5, 3, input_voltage=20.456))
    assert _extrema(panel.voltage) == ("6.00", "4.00")
    assert _extrema(panel.current) == ("2.00", "0.50")
    assert _extrema(panel.power) == ("8.00", "3.00")
    assert _extrema(panel.input_voltage) == ("20.46", "18.23")
    assert panel.voltage.value.text() == "6.00"
    assert panel.input_voltage.value.text() == "20.46"


def test_layout_keeps_input_voltage_to_the_right_of_power_at_both_widths(feedback):
    application, panel = feedback
    wide = panel.width()
    for width in (wide, panel.minimumWidth(), wide):
        panel.resize(width, panel.height())
        application.processEvents()
        assert panel.input_voltage.x() > panel.power.x()
        assert panel.input_voltage.y() == panel.power.y()
        assert panel.input_voltage.geometry().right() == width - 1
        assert (panel.voltage.y() == panel.power.y()) == (width == wide)


def test_double_click_resets_only_selected_channel_and_continues_tracking(feedback):
    application, panel = feedback
    panel.update_status(_status(10, 2, 20))
    panel.update_status(_status(5, 1, 5))
    application.processEvents()
    region = panel.voltage.extrema
    assert "双击" in region.toolTip()
    QTest.mouseClick(region, Qt.MouseButton.LeftButton)
    assert _extrema(panel.voltage) == ("10.00", "5.00")
    QTest.mouseDClick(region, Qt.MouseButton.RightButton)
    assert _extrema(panel.voltage) == ("10.00", "5.00")
    QTest.mouseDClick(region, Qt.MouseButton.LeftButton)
    assert _extrema(panel.voltage) == ("5.00", "5.00")
    assert _extrema(panel.current) == ("2.00", "1.00")
    assert _extrema(panel.power) == ("20.00", "5.00")
    assert panel.voltage.value.text() == "5.00"
    panel.update_status(_status(7, 1.5, 10.5))
    assert _extrema(panel.voltage) == ("7.00", "5.00")


def test_stale_data_preserves_extrema_and_clear_starts_a_new_history(feedback):
    _application, panel = feedback
    panel.update_status(_status(5, 1, 5))
    panel.update_status(_status(100, 100, 100, input_voltage=80), stale=True)
    panel.set_stale(False)
    panel.set_stale(True)
    assert _extrema(panel.voltage) == ("5.00", "5.00")
    assert _extrema(panel.input_voltage) == ("19.72", "19.72")
    panel.clear()
    for readout in (panel.voltage, panel.current, panel.power, panel.input_voltage):
        assert readout.value.text() == "—"
        assert _extrema(readout) == ("—", "—")
        readout.reset_extrema()
        assert _extrema(readout) == ("—", "—")
    panel.update_status(_status(3, 0.2, 0.6))
    assert _extrema(panel.voltage) == ("3.00", "3.00")
    assert _extrema(panel.current) == ("0.20", "0.20")
    assert _extrema(panel.power) == ("0.60", "0.60")
    assert _extrema(panel.input_voltage) == ("19.72", "19.72")


def test_reset_waits_for_a_valid_reading_when_current_sample_is_missing(feedback):
    _application, panel = feedback
    panel.update_status(_status(5, 1, 5))
    panel.update_status(_status(float("nan"), 2, 8))
    panel.set_stale(True)
    assert panel.voltage.value.text() == "—"
    assert _extrema(panel.voltage) == ("5.00", "5.00")
    panel.voltage.reset_extrema()
    assert _extrema(panel.voltage) == ("—", "—")
    assert _extrema(panel.current) == ("2.00", "1.00")
    panel.update_status(_status(7, 1, 7))
    assert _extrema(panel.voltage) == ("7.00", "7.00")
