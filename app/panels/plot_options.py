"""Plot appearance settings."""

from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QDoubleSpinBox, QGridLayout,
    QLabel, QPushButton, QVBoxLayout,
)


def _color_button(button, color):
    swatch = QPixmap(14, 14)
    swatch.fill(QColor(color))
    button.setIcon(QIcon(swatch))
    button.setText(color.upper())


def choose_appearance(parent, channels, styles, grid_visible):
    dialog = QDialog(parent)
    dialog.setObjectName("plotOptions")
    dialog.setWindowTitle("曲线外观")
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 16, 16, 14)
    layout.setSpacing(12)
    table = QGridLayout()
    layout.addLayout(table)
    for column, title in enumerate(("通道", "颜色", "线宽（px）")):
        table.addWidget(QLabel(title), 0, column)

    def choose_color(button):
        color = QColorDialog.getColor(QColor(button.text()), dialog, "选择曲线颜色",
                                      QColorDialog.ColorDialogOption.DontUseNativeDialog)
        if color.isValid():
            _color_button(button, color.name())

    controls = {}
    for row, (key, title, _color, *_rest) in enumerate(channels, 1):
        color, width = styles[key]
        button = QPushButton()
        button.setAccessibleName(f"{title}曲线颜色")
        _color_button(button, color)
        button.clicked.connect(lambda _checked=False, target=button: choose_color(target))
        thickness = QDoubleSpinBox()
        thickness.setRange(.5, 4)
        thickness.setDecimals(1)
        thickness.setSingleStep(.1)
        thickness.setValue(width)
        thickness.setAccessibleName(f"{title}曲线线宽")
        controls[key] = button, thickness
        table.addWidget(QLabel(title), row, 0)
        table.addWidget(button, row, 1)
        table.addWidget(thickness, row, 2)

    grid = QCheckBox("显示网格")
    grid.setChecked(grid_visible)
    layout.addWidget(grid)

    def reset():
        grid.setChecked(True)
        for key, _title, default, *_rest in channels:
            button, thickness = controls[key]
            _color_button(button, default)
            thickness.setValue(1)

    standard = QDialogButtonBox.StandardButton
    buttons = QDialogButtonBox(standard.Ok | standard.Cancel | standard.RestoreDefaults)
    buttons.button(standard.Ok).setObjectName("plotOptionsApply")
    buttons.button(standard.Ok).setText("确定")
    buttons.button(standard.Cancel).setText("取消")
    reset_button = buttons.button(standard.RestoreDefaults)
    reset_button.setText("恢复默认")
    reset_button.clicked.connect(reset)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return {"channels": {key: (button.text(), thickness.value())
                         for key, (button, thickness) in controls.items()},
            "grid": grid.isChecked()}
