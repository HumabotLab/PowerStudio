import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.panels.control_panel import ControlPanel
from app.widgets.fields import EngineeringField, ShutdownField
from axpp.protocol import Command, SHUTDOWN_LIMITS, engineering_to_raw


def test_step_buttons_stage_changes_and_obey_protection_ceiling():
    QApplication.instance() or QApplication([])
    panel = ControlPanel()
    panel.set_connected(True)
    requests = []
    panel.write_set_clicked.connect(lambda: requests.append(True))
    field = panel.set_fields[0]
    field.plus_button.click()
    assert field.value() == 0.01
    assert field._committed == 0
    assert panel.dirty_setpoints() == [(Command.VSET, 0.01, "设定电压")]
    assert panel.write_set.isEnabled()
    assert not requests
    field.minus_button.click()
    field.minus_button.click()
    assert field.value() == 0
    assert not panel.write_set.isEnabled()

    panel.protect_fields[0].set_value(5, commit=True)
    field.set_value(5, commit=True)
    field.plus_button.click()
    assert field.value() == 5
    assert not field.is_dirty()
    field.minus_button.click()
    assert engineering_to_raw(Command.VSET, field.value()) == 499
    assert not requests


def test_step_buttons_preserve_protocol_steps_and_invalid_input_recovery():
    QApplication.instance() or QApplication([])
    power = EngineeringField("过功率保护", Command.OPP, 10, 310, 0, 10, "W", 10)
    power.minus_button.click()
    assert power.value() == 10
    power.plus_button.click()
    assert power.value() == 20
    assert engineering_to_raw(Command.OPP, power.value()) == 1
    power.edit.setText("-")
    power.plus_button.click()
    assert power.value() == 20
    power.edit.setText("nan")
    power.plus_button.click()
    assert power.value() == 20

    shutdown = ShutdownField()
    shutdown.minus_button.click()
    assert shutdown.value() == (0, 0)
    shutdown.plus_button.click()
    assert shutdown.value() == (1, 0)
    assert shutdown.is_dirty()
    assert shutdown._committed == (0, 0)
    shutdown.set_value((SHUTDOWN_LIMITS[0], 0), commit=True)
    shutdown.plus_button.click()
    assert shutdown.value() == (SHUTDOWN_LIMITS[0], 0)
    shutdown.edit.setText("inf")
    shutdown.minus_button.click()
    assert shutdown.value() == (SHUTDOWN_LIMITS[0] - 1, 0)
