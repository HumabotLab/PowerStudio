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


def _status(voltage, current, power):
    return Status(voltage, current, power, 19.72, 29.3, False, True)


def _extrema(readout):
    return readout.extrema.maximum.text(), readout.extrema.minimum.text()


def test_extrema_start_with_first_sample_and_track_each_channel(feedback):
    _application, panel = feedback
    assert _extrema(panel.voltage) == ("—", "—")
    panel.update_status(_status(5, 1, 5))
    assert _extrema(panel.voltage) == ("5.00", "5.00")
    panel.update_status(_status(4, 2, 8))
    panel.update_status(_status(6, 0.5, 3))
    assert _extrema(panel.voltage) == ("6.00", "4.00")
    assert _extrema(panel.current) == ("2.00", "0.50")
    assert _extrema(panel.power) == ("8.00", "3.00")
    assert panel.voltage.value.text() == "6.00"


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
    panel.update_status(_status(100, 100, 100), stale=True)
    panel.set_stale(False)
    panel.set_stale(True)
    assert _extrema(panel.voltage) == ("5.00", "5.00")
    panel.clear()
    for readout in (panel.voltage, panel.current, panel.power):
        assert readout.value.text() == "—"
        assert _extrema(readout) == ("—", "—")
        readout.reset_extrema()
        assert _extrema(readout) == ("—", "—")
    panel.update_status(_status(3, 0.2, 0.6))
    assert _extrema(panel.voltage) == ("3.00", "3.00")
    assert _extrema(panel.current) == ("0.20", "0.20")
    assert _extrema(panel.power) == ("0.60", "0.60")
