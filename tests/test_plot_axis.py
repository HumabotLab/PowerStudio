import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.panels.plot_panel import QuantityAxis, _format_quantity, _quantity_scale, _quantity_tick_strings


def test_quantity_scale_switches_below_one():
    assert _quantity_scale(0, 12, "V") == (False, 1.0, "")
    assert _quantity_scale(0, 0.02, "V") == (True, 1000.0, "m")
    assert _quantity_scale(0, 0.2, "A") == (True, 1000.0, "m")
    assert _quantity_scale(-0.004, 0.001, "W") == (True, 1000.0, "m")
    assert _quantity_scale(0, 3, "W") == (False, 1.0, "")
    assert _quantity_scale(0, 0.5, "°C") == (False, 1.0, "")


def test_quantity_ticks_drop_long_decimals():
    assert _quantity_tick_strings([0.0, 0.01, 0.02], 1000.0, 0.0025) == ["0.00", "10.00", "20.00"]
    assert _quantity_tick_strings([12.0, 12.5], 1.0, 0.5) == ["12.00", "12.50"]
    assert _format_quantity(0.012, "V") == "12.00 mV"
    assert _format_quantity(1.5, "A") == "1.50 A"
    assert _format_quantity(0.008, "W") == "8.00 mW"


def test_axis_label_follows_visible_range():
    QApplication.instance() or QApplication([])
    axis = QuantityAxis("left")
    axis.enableAutoSIPrefix(False)
    axis.setLabel("电压", units="V")
    axis.setRange(0, 0.025)
    assert axis.labelUnitPrefix == "m"
    assert axis.autoSIPrefixScale == 1000.0
    assert "(mV)" in axis.labelString()
    assert axis.tickStrings([0, 0.01, 0.02], axis.autoSIPrefixScale, 0.0025) == ["0.00", "10.00", "20.00"]
    axis.setRange(0, 12)
    assert axis.labelUnitPrefix == ""
    assert "(V)" in axis.labelString()
    assert "(mV)" not in axis.labelString()
