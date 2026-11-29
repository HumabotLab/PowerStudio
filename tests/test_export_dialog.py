import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from app.curve_records import US
from app.panels.export_dialog import ExportDialog, format_time, parse_time


def test_export_time_does_not_wrap_at_one_day_and_rounds_to_milliseconds():
    stamp = 176_520_123_456
    assert format_time(stamp) == "49:02:00.123"
    assert parse_time(format_time(stamp)) == 176_520_123_000
    assert format_time(3_599_999_600) == "01:00:00.000"
    assert parse_time("90.000") == 90 * US
    assert parse_time("90.1") == 90_100_000
    assert parse_time("00:01:30.000001") is None
    assert parse_time("00:01:99.000") is None


def test_export_dialog_syncs_range_preview_and_validates_selection(tmp_path):
    app = QApplication.instance() or QApplication([])
    dialog = ExportDialog(None, (0, 480 * US), (90 * US, 270 * US), 4801,
                          [("voltage_v", "Vout", "#3DDC97"), ("current_a", "Iout", "#4C9AFF")],
                          ".csv")
    dialog.show()
    app.processEvents()
    try:
        assert dialog.all_data.isChecked()
        assert dialog.preview._range == (0, 480)
        assert not dialog.start.isEnabled()
        assert [label.text().partition("：")[:2] for label in dialog._summary_fields] == [
            ("导出区间", "："), ("时长", "："), ("采样率", "："), ("数据量", "："),
        ]
        dialog.custom.setChecked(True)
        assert dialog.start.lineEdit().text() == "00:01:30.000"
        assert dialog.preview._range == (90, 270)
        assert dialog._summary_fields[-1].text().startswith("预计数据量：")
        editor = dialog.start.lineEdit()
        editor.setText("00:02:00.000")
        editor.end(False)
        QTest.keyClicks(editor, "1")
        assert editor.text() == "00:02:00.000"
        dialog.start.stepBy(1)
        assert editor.text() == "00:02:00.001"
        assert dialog.preview._range == (120.001, 270)
        dialog.start.stepBy(-1)
        assert dialog.preview._range == (120, 270)
        preview = dialog.preview
        center = preview._selection(preview._rail()).center().toPoint()
        QTest.mousePress(preview, Qt.MouseButton.LeftButton, pos=center)
        QTest.mouseMove(preview, center + QPoint(24, 0))
        QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=center + QPoint(24, 0))
        assert dialog.start.value() > 120 * US
        assert dialog.start.value() % 1000 == dialog.end.value() % 1000 == 0
        assert abs(dialog.end.value() - dialog.start.value() - 150 * US) <= 1

        dialog.end.lineEdit().setText("00:01:00.000")
        assert not dialog.export_button.isEnabled()
        dialog.end.lineEdit().setText("00:05:00.000")
        assert dialog.export_button.isEnabled()
        dialog.checks["current_a"][0].setChecked(False)
        dialog.checks["voltage_v"][0].setChecked(False)
        assert not dialog.export_button.isEnabled()
        dialog.checks["voltage_v"][0].setChecked(True)
        dialog.path.setText(str(tmp_path / "subset.csv"))
        dialog.format.setCurrentIndex(dialog.format.findData(".pslog"))
        dialog.accept()
        assert dialog.choice.path == tmp_path / "subset.pslog"
        assert dialog.choice.channels == ("voltage_v",)
        assert dialog.choice.bounds_us == (dialog.start.value(), 300 * US)
    finally:
        dialog.close()
        dialog.deleteLater()
        app.processEvents()


def test_millisecond_range_can_cover_raw_edge_samples(tmp_path):
    app = QApplication.instance() or QApplication([])
    bounds = (1_000_700, 2_000_200)
    dialog = ExportDialog(None, bounds, bounds, 2, [("voltage_v", "Vout", "#3DDC97")], ".csv")
    try:
        dialog.custom.setChecked(True)
        dialog.path.setText(str(tmp_path / "edges.csv"))
        assert dialog.start.lineEdit().text() == "00:00:01.000"
        assert dialog.end.lineEdit().text() == "00:00:02.001"
        assert dialog._summary_fields[-1].text().startswith("数据量：2")
        dialog.end.stepBy(1)
        assert dialog.end.value() == 2_001_000
        dialog.accept()
        assert dialog.choice.bounds_us == bounds
    finally:
        dialog.close()
        dialog.deleteLater()
        app.processEvents()


def test_custom_export_title_bar_closes_dialog_and_keeps_escape_shortcut():
    app = QApplication.instance() or QApplication([])
    dialog = ExportDialog(None, (0, US), (0, US), 2, [("voltage_v", "Vout", "#3DDC97")], ".csv")
    try:
        for dismiss in (
            lambda: QTest.mouseClick(dialog.findChild(QPushButton, "exportClose"), Qt.MouseButton.LeftButton),
            lambda: QTest.keyClick(dialog, Qt.Key.Key_Escape),
        ):
            dialog.setResult(QDialog.DialogCode.Accepted)
            dialog.show()
            app.processEvents()
            dismiss()
            assert not dialog.isVisible()
            assert dialog.result() == QDialog.DialogCode.Rejected
            assert dialog.choice is None
    finally:
        dialog.close()
        dialog.deleteLater()
        app.processEvents()
