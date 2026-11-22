import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QByteArray, QMimeData, Qt
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

from app.panels.sequence_panel import KIND_ON, KIND_SET, ROW_MIME, SequencePanel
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
    assert first["timing"].decimals() == 1
    assert first["timing"].singleStep() == 0.1
    assert first["timing"].suffix() == ""

    first["voltage"].setValue(12.34)
    first["current"].setValue(1.25)
    first["timing"].setValue(0.1)
    third["voltage"].setValue(5)
    third["current"].setValue(0.5)
    third["timing"].setValue(2.5)

    panel.loop_spin.setValue(0)
    assert panel.loop_spin.text() == "∞"
    assert panel.loop_count() == 0
    assert panel.loop_current.text() == "0"
    panel.set_loop_progress(3)
    assert panel.loop_current.text() == "3"

    panel.move_step(0, 3)
    assert [row["kind"] for row in panel._rows] == [KIND_ON, KIND_SET, KIND_SET]
    assert abs(panel._rows[2]["voltage"].value() - 12.34) < 1e-6
    assert abs(panel._rows[2]["timing"].value() - 0.1) < 1e-6
    assert panel.table.item(0, 1).text() == "1"
    assert panel.table.item(2, 1).text() == "3"

    steps = panel.selected_steps()
    assert steps[0]["kind"] == KIND_ON
    assert "voltage" not in steps[0]
    assert steps[0]["seconds"] == 1.0
    assert steps[2]["voltage"] == 12.34
    assert steps[2]["current"] == 1.25
    assert steps[2]["seconds"] == 0.1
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
    QApplication.sendEvent(viewport, QDragMoveEvent(pos, action, mime, buttons, modifiers))
    QApplication.sendEvent(viewport, QDropEvent(pos, action, mime, buttons, modifiers))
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
