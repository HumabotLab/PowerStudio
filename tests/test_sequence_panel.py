import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QByteArray, QMimeData, Qt
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtTest import QTest

from app.panels.sequence_panel import KIND_ON, KIND_SET, KIND_WAIT, ROW_MIME, SequencePanel
from axpp.protocol import Command, engineering_to_raw


def test_sequence_header_selects_rows_and_respects_running_lock():
    application = QApplication.instance() or QApplication([])
    panel = SequencePanel()
    panel.resize(400, 900)
    panel.add_step(KIND_SET)
    panel.add_step(KIND_ON)
    panel.show()
    application.processEvents()
    header = panel.table.horizontalHeader()
    position = header.viewport().rect().topLeft()
    position.setX(header.sectionSize(0) // 2)
    position.setY(header.height() // 2)
    assert header.checked
    QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=position)
    assert not panel.selected_steps()
    assert not header.checked
    panel._rows[0]["check"].setChecked(True)
    assert header.partial
    QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=position)
    assert len(panel.selected_steps()) == 2
    assert header.checked and not header.partial
    panel.set_running(True)
    QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=position)
    assert len(panel.selected_steps()) == 2
    panel.set_running(False)
    panel.delete_checked()
    assert not header.checked and not header.partial
    panel.close()


def test_sequence_toolbar_copies_moves_and_switches_drafts():
    application = QApplication.instance() or QApplication([])
    panel = SequencePanel()
    try:
        panel.add_step(KIND_ON)
        panel.add_button.menu().actions()[-1].trigger()
        assert [data["kind"] for data in panel._rows] == [KIND_ON, KIND_WAIT]
        panel._rows[0]["check"].setChecked(False)
        panel.up_button.click()
        panel._rows[0]["copy"].click()
        assert [data["kind"] for data in panel._rows] == [KIND_WAIT, KIND_WAIT, KIND_ON]
        panel.loop_spin.setValue(3)
        panel.stop_on_output_loss.setChecked(True)
        panel.sequence_picker.setCurrentIndex(1)
        assert not panel.selected_steps() and panel.loop_count() == 1
        assert not panel.stop_on_output_loss.isChecked()
        panel.add_step(KIND_SET)
        panel.sequence_picker.setCurrentIndex(0)
        assert [data["kind"] for data in panel._rows] == [KIND_WAIT, KIND_WAIT, KIND_ON]
        assert panel.loop_count() == 3 and panel.stop_on_output_loss.isChecked()
    finally:
        panel.close()
        application.processEvents()


def test_sequence_groups_can_be_added_up_to_100():
    application = QApplication.instance() or QApplication([])
    panel = SequencePanel()
    picker = panel.sequence_picker
    try:
        assert (picker.count(), picker.currentText()) == (5, "序列 0")
        panel.add_step(KIND_SET)
        panel._rows[0]["voltage"].setValue(4.25)
        panel.loop_spin.setValue(7)
        panel.stop_output_on_completion.setChecked(True)
        for _ in range(95):
            panel.add_group_action.trigger()
        assert (picker.count(), picker.currentText()) == (100, "序列 99")
        assert not panel.add_group_action.isEnabled()
        panel._add_sequence()
        assert picker.count() == 100
        assert not panel.selected_steps() and panel.loop_count() == 1
        assert not panel.stop_output_on_completion.isChecked()
        picker.setCurrentIndex(0)
        assert panel.selected_steps()[0]["voltage"] == 4.25
        assert panel.loop_count() == 7 and panel.stop_output_on_completion.isChecked()
    finally:
        panel.close()
        application.processEvents()


def test_sequence_group_deletion_keeps_neighboring_groups_and_supports_empty_list(monkeypatch):
    application = QApplication.instance() or QApplication([])
    panel = SequencePanel()
    picker = panel.sequence_picker
    try:
        panel.add_step(KIND_SET)
        picker.setCurrentIndex(1)
        panel.add_step(KIND_ON)
        picker.setCurrentIndex(2)
        panel.add_step(KIND_WAIT)
        panel._rows[0]["check"].setChecked(False)
        panel.loop_spin.setValue(3)
        panel.stop_on_output_loss.setChecked(True)
        picker.setCurrentIndex(1)

        panel.set_running(True)
        assert not panel.add_group_action.isEnabled() and not panel.delete_group_action.isEnabled()
        picker.setCurrentIndex(2)
        assert picker.currentIndex() == 1
        panel.set_running(False)

        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Cancel)
        panel.delete_group_action.trigger()
        assert picker.count() == 5 and picker.currentText() == "序列 1"
        assert panel.selected_steps()[0]["kind"] == KIND_ON

        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
        panel.delete_group_action.trigger()
        assert (picker.count(), picker.currentText()) == (4, "序列 2")
        assert panel._rows[0]["kind"] == KIND_WAIT and not panel._rows[0]["check"].isChecked()
        assert panel.loop_count() == 3 and panel.stop_on_output_loss.isChecked()
        picker.setCurrentIndex(0)
        assert panel.selected_steps()[0]["kind"] == KIND_SET

        for _ in range(picker.count()):
            panel.delete_group_action.trigger()
        assert picker.count() == 0 and picker.currentIndex() == -1 and panel.table.rowCount() == 0
        assert not panel.add_button.isEnabled() and not panel.run_button.isEnabled()
        assert not panel.delete_group_action.isEnabled() and panel.add_group_action.isEnabled()
        panel.add_group_action.trigger()
        assert (picker.count(), picker.currentText()) == (1, "序列 0")
        assert panel.add_button.isEnabled() and panel.loop_count() == 1
    finally:
        panel.close()
        application.processEvents()


def test_sequence_row_selection_moves_one_step_with_all_rows_checked():
    application = QApplication.instance() or QApplication([])
    panel = SequencePanel()
    for kind in (KIND_SET, KIND_ON, KIND_WAIT):
        panel.add_step(kind)
    panel.show()
    application.processEvents()
    try:
        table = panel.table
        assert not panel.up_button.isEnabled() and not panel.down_button.isEnabled()
        index = table.model().index(1, 2)
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualRect(index).center())
        assert panel._selected_row == 1
        assert table.cellWidget(1, 3).property("selectedRow")
        panel.up_button.click()
        assert [step["kind"] for step in panel.selected_steps()] == [KIND_ON, KIND_SET, KIND_WAIT]
        assert panel._selected_row == 0 and not panel.up_button.isEnabled()
        panel.down_button.click()
        assert [step["kind"] for step in panel.selected_steps()] == [KIND_SET, KIND_ON, KIND_WAIT]
        assert panel._selected_row == 1
        QTest.mouseClick(panel._rows[2]["timing"].lineEdit(), Qt.MouseButton.LeftButton)
        assert panel._selected_row == 2 and not panel.down_button.isEnabled()
        panel.set_running(True)
        assert panel._selected_row is None
        assert not panel.up_button.isEnabled() and not panel.down_button.isEnabled()
    finally:
        panel.close()
        application.processEvents()


def test_sequence_loop_precision_and_reorder():
    QApplication.instance() or QApplication([])
    panel = SequencePanel()
    panel.add_step(KIND_SET)
    panel.add_step(KIND_ON)
    panel.add_step(KIND_SET)

    first = panel._rows[0]
    third = panel._rows[2]
    assert first["voltage"].decimals() == 2
    assert first["voltage"].singleStep() == 0.01
    assert first["voltage"].maximum() == 30.00
    assert first["current"].maximum() == 10.10
    assert first["current"].singleStep() == 0.01
    assert first["timing"].decimals() == 2
    assert first["timing"].singleStep() == 0.01
    assert first["timing"].suffix() == ""
    actions = panel.table.cellWidget(0, 6).layout()
    assert [actions.itemAt(index).widget().accessibleName() for index in range(actions.count())] == [
        "复制此步骤", "删除此步骤",
    ]

    first["voltage"].setValue(12.34)
    first["current"].setValue(1.25)
    first["timing"].setValue(0.16)
    first["timing"].stepUp()
    assert first["timing"].text() == "0.17"
    third["voltage"].setValue(5)
    third["current"].setValue(0.5)
    third["timing"].setValue(2.53)

    panel.loop_spin.setValue(0)
    assert panel.loop_spin.text() == "∞"
    assert panel.loop_count() == 0
    assert panel.loop_current.text() == "0"
    panel.set_loop_progress(3)
    assert panel.loop_current.text() == "3"

    panel.move_step(0, 3)
    assert [row["kind"] for row in panel._rows] == [KIND_ON, KIND_SET, KIND_SET]
    assert abs(panel._rows[2]["voltage"].value() - 12.34) < 1e-6
    assert panel._rows[2]["timing"].value() == 0.17
    assert panel.table.item(0, 1).text() == "1"
    assert panel.table.item(2, 1).text() == "3"

    steps = panel.selected_steps()
    assert steps[0]["kind"] == KIND_ON
    assert "voltage" not in steps[0]
    assert steps[0]["seconds"] == 1.0
    assert steps[1]["seconds"] == 2.53
    assert steps[2]["voltage"] == 12.34
    assert steps[2]["current"] == 1.25
    assert steps[2]["seconds"] == 0.17
    assert engineering_to_raw(Command.VSET, steps[2]["voltage"]) == 1234
    assert engineering_to_raw(Command.ISET, steps[2]["current"]) == 125

    panel.show()
    QApplication.instance().processEvents()
    mime = QMimeData()
    mime.setData(ROW_MIME, QByteArray(b"2"))
    pos = panel.table.visualRect(panel.table.model().index(0, 0)).center()
    buttons = Qt.MouseButton.LeftButton
    modifiers = Qt.KeyboardModifier.NoModifier
    action = Qt.DropAction.MoveAction
    viewport = panel.table.viewport()
    QApplication.sendEvent(viewport, QDragEnterEvent(pos, action, mime, buttons, modifiers))
    next_row = panel.table.visualRect(panel.table.model().index(1, 0))
    QApplication.sendEvent(viewport, QDragMoveEvent(next_row.topLeft(), action, mime, buttons, modifiers))
    line = panel.table._insertion_line
    assert line.isVisible() and line.y() == next_row.top() - 1
    QApplication.sendEvent(viewport, QDragLeaveEvent())
    assert not line.isVisible()
    QApplication.sendEvent(viewport, QDragEnterEvent(pos, action, mime, buttons, modifiers))
    QApplication.sendEvent(viewport, QDragMoveEvent(pos, action, mime, buttons, modifiers))
    QApplication.sendEvent(viewport, QDropEvent(pos, action, mime, buttons, modifiers))
    assert not line.isVisible()
    assert [row["kind"] for row in panel._rows] == [KIND_SET, KIND_ON, KIND_SET]
    assert abs(panel._rows[0]["voltage"].value() - 12.34) < 1e-6

    notes = []
    panel.limited.connect(notes.append)
    panel.set_limits(5, 1)
    assert panel._rows[2]["voltage"].maximum() == 5
    assert abs(panel._rows[2]["voltage"].value() - 5) < 1e-6
    assert panel._rows[2]["current"].maximum() == 1
    assert "电压设定不能高于保护电压" in notes
    assert "电流设定不能高于保护电流" in notes

    panel.set_running(True)
    panel.move_step(2, 0)
    assert [row["kind"] for row in panel._rows] == [KIND_SET, KIND_ON, KIND_SET]
    panel.set_running(False)
