"""查询结果的实时曲线。采样和绘制分开，画面按固定节拍刷新。"""

from __future__ import annotations

import csv
import math
import time
from dataclasses import dataclass
from functools import lru_cache
from html import escape

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap, QTextDocument
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from app.theme import colors
from app.icons import (ActionButton, CONTROL_HEIGHT, LucideComboBox,
                       IconView, button_icon, lucide_icon)
from app.panels.waveform_navigator import MIN_TIME_SPAN, WaveformNavigator, pan_range

pg.setConfigOptions(antialias=False, foreground=colors()["plot_fg"], background=colors()["plot_bg"])

_CAPACITY = 180_000
_HISTORY_LIMIT = 500_000
_FRAME_MS = 16
_LIVE_SCROLL_GRACE_S = 0.25
_WINDOWS = (("10 秒", 10.0), ("30 秒", 30.0), ("1 分", 60.0), ("5 分", 300.0))
_CSV_FIELDS = (
    ("时间", "t", "s"),
    ("输出电压", "voltage_v", "V"),
    ("输出电流", "current_a", "A"),
    ("输出功率", "power_w", "W"),
    ("输入电压", "input_voltage_v", "V"),
    ("温度", "temperature_c", "℃"),
)
_CSV_EXTRA = ("模式", "输出开关")

CHANNELS = (
    ("voltage_v", "电压", "#3DDC97", ".2f", "V", True, (0, 35)),
    ("current_a", "电流", "#4C9AFF", ".2f", "A", True, (0, 12)),
    ("power_w", "功率", "#F5A524", ".2f", "W", False, (0, 350)),
    ("input_voltage_v", "输入", "#A78BFA", ".2f", "V", False, (0, 30)),
)

_DELTA_SYMBOLS = {
    "voltage_v": ("V", "out"),
    "current_a": ("I", "out"),
    "power_w": ("P", "out"),
    "input_voltage_v": ("V", "in"),
}

_STORED = tuple(item[0] for item in CHANNELS) + ("temperature_c",)


class ChannelCheck(QCheckBox):
    """曲线开关：方框和勾的颜色与通道名称一致。"""

    def __init__(self, title: str, color: str) -> None:
        super().__init__(title)
        self._color = QColor(color)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self) -> QSize:
        text = self.fontMetrics().horizontalAdvance(self.text())
        return QSize(18 + 6 + text + 2, CONTROL_HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        color = self._color
        side = 16
        top = max(0, (self.height() - side) // 2)
        box = QRect(1, top, side, side)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(color, 1.4))
        painter.setBrush(color if self.isChecked() else Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(box, 3, 3)
        if self.isChecked():
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(
                QPen(QColor("#FFFFFF"), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            )
            painter.drawLine(box.left() + 3, box.top() + 6, box.left() + 5, box.top() + 9)
            painter.drawLine(box.left() + 5, box.top() + 9, box.right() - 2, box.top() + 3)
        painter.setPen(color)
        painter.setFont(self.font())
        text_rect = QRect(side + 8, 0, max(0, self.width() - side - 8), self.height())
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), self.text())
        painter.end()


class SampleRateBox(LucideComboBox):
    """The five supported polling-rate presets."""

    valueChanged = Signal(int)
    RATES = (10, 20, 30, 40, 50)

    def __init__(self) -> None:
        super().__init__()
        for rate in self.RATES:
            self.addItem(f"{rate} Hz", rate)
        self.setAccessibleName("Sampling rate")
        self.currentIndexChanged.connect(lambda _index: self.valueChanged.emit(self.value()))

    def value(self) -> int:
        return int(self.currentData())

    def setValue(self, value: int) -> None:
        index = self.findData(int(value))
        if index < 0:
            raise ValueError("Sampling rate must be 10, 20, 30, 40 or 50 Hz")
        self.setCurrentIndex(index)


class PlotToolbar(QWidget):
    """Three compact frames with centered display choices and sticky actions."""

    GROUP_HEIGHT = CONTROL_HEIGHT
    PADDING = 8
    GAP = 6
    OVERFLOW_SIZE = CONTROL_HEIGHT + 12

    def __init__(self, groups: tuple[QWidget, ...], overflow_button: QPushButton) -> None:
        super().__init__()
        self.groups = groups
        self.frames = tuple(QFrame(self) for _group in groups)
        for frame, group in zip(self.frames, groups):
            frame.setObjectName("plotToolGroup")
            frame.setProperty("modernPanel", True)
            group.setParent(frame)
        self.scroll = QScrollArea(self.frames[1])
        self.scroll.setObjectName("toolbarScroll")
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.row = QWidget()
        self.scroll.setWidget(self.row)
        self.groups[1].setParent(self.row)
        self.overflow = QFrame(self)
        self.overflow.setObjectName("plotToolOverflow")
        self.overflow.setProperty("modernPanel", True)
        overflow_row = QHBoxLayout(self.overflow)
        overflow_row.setContentsMargins(5, 5, 5, 5)
        overflow_row.addWidget(overflow_button)
        self.setFixedHeight(self.OVERFLOW_SIZE)

    def sizeHint(self) -> QSize:
        width = sum(group.sizeHint().width() + self.PADDING * 2 for group in self.groups)
        return QSize(width + self.GAP * 3 + self.OVERFLOW_SIZE, self.height())

    def minimumSizeHint(self) -> QSize:
        width = sum(self.groups[index].sizeHint().width() + self.PADDING * 2 for index in (0, 2))
        return QSize(width + 96 + self.PADDING * 2 + self.GAP * 3 + self.OVERFLOW_SIZE, self.OVERFLOW_SIZE)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.arrange()

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.LayoutRequest and hasattr(self, "groups"):
            self.arrange()
        return super().event(event)

    def arrange(self) -> None:
        content_width = max(1, self.width() - self.OVERFLOW_SIZE - self.GAP)
        widths = [group.sizeHint().width() + self.PADDING * 2 for group in self.groups]
        middle_width = min(widths[1], max(1, content_width - widths[0] - widths[2] - self.GAP * 2))
        right_x = content_width - widths[2]
        middle_x = max(widths[0] + self.GAP,
                       min((self.width() - middle_width) // 2, right_x - self.GAP - middle_width))
        available = max(1, middle_width - self.PADDING * 2)
        natural = self.groups[1].sizeHint().width()
        row_width = max(available, natural)
        self.row.setFixedSize(row_width, self.GROUP_HEIGHT)
        self.groups[0].setGeometry(self.PADDING, 6, widths[0] - self.PADDING * 2, self.GROUP_HEIGHT)
        self.groups[1].setGeometry(0, 0, natural, self.GROUP_HEIGHT)
        self.groups[2].setGeometry(self.PADDING, 6, widths[2] - self.PADDING * 2, self.GROUP_HEIGHT)
        extra = 8 if natural > available else 0
        height = self.OVERFLOW_SIZE + extra
        self.frames[0].setGeometry(0, 0, widths[0], height)
        self.frames[1].setGeometry(middle_x, 0, middle_width, height)
        self.frames[2].setGeometry(right_x, 0, widths[2], height)
        self.scroll.setGeometry(self.PADDING, 6, available, self.GROUP_HEIGHT + extra)
        self.overflow.setGeometry(content_width + self.GAP, 0, self.OVERFLOW_SIZE, self.OVERFLOW_SIZE)
        if self.height() != height:
            self.setFixedHeight(height)
            self.updateGeometry()


@dataclass
class Sample:
    t: float
    voltage_v: float
    current_a: float
    power_w: float
    input_voltage_v: float
    temperature_c: float
    constant_current: bool
    output_on: bool


def _major_step(span: float) -> float:
    """可视范围均分 10 个大格，不再往下拆小格。"""
    if span <= 0 or not math.isfinite(span):
        return 1.0
    return span / 10.0


def _quantity_scale(low: float, high: float, unit: str) -> tuple[bool, float, str]:
    """小于 1 的电压、电流、功率用 mV、mA、mW。数据本身仍是 V、A、W。"""
    if unit not in {"V", "A", "W"}:
        return False, 1.0, ""
    peak = max(abs(float(low)), abs(float(high)))
    if math.isfinite(peak) and peak < 1.0:
        return True, 1000.0, "m"
    return False, 1.0, ""


def _quantity_tick_strings(values, scale: float, spacing: float) -> list[str]:
    return [_two_decimals(float(value) * float(scale)) for value in values]


def _two_decimals(value: float) -> str:
    # 避免微小负数被格式化为 -0.00。
    return f"{0.0 if round(value, 2) == 0 else value:.2f}"


def _format_quantity(value: float, unit: str) -> str:
    _milli, factor, prefix = _quantity_scale(0.0, value, unit)
    shown = float(value) * factor
    return f"{_two_decimals(shown)} {prefix}{unit}"


class MajorAxis(pg.AxisItem):
    """只保留主刻度。网格跟着刻度走，所以不会出现小网格。"""

    def tickSpacing(self, minVal, maxVal, size):
        return [(_major_step(abs(maxVal - minVal)), 0.0)]


class QuantityAxis(MajorAxis):
    """纵轴在 V/mV、A/mA、W/mW 之间切换，刻度跟着变短。"""

    def __init__(self, orientation, *args, **kwargs) -> None:
        self._milli = False
        super().__init__(orientation, *args, **kwargs)

    def setLabel(self, text=None, units=None, unitPrefix=None, **args):
        super().setLabel(text, units, unitPrefix, **args)
        if getattr(self, "range", None) is not None:
            self._apply_display_unit(self.range[0], self.range[1])

    def setRange(self, mn, mx):
        super().setRange(mn, mx)
        self._apply_display_unit(mn, mx)

    def _apply_display_unit(self, low, high) -> None:
        milli, factor, prefix = _quantity_scale(low, high, self.labelUnits)
        if milli == self._milli and factor == self.autoSIPrefixScale and prefix == self.labelUnitPrefix:
            return
        self._milli = milli
        self.autoSIPrefixScale = factor
        self.labelUnitPrefix = prefix
        self.picture = None
        self._updateLabel()

    def tickStrings(self, values, scale, spacing):
        return _quantity_tick_strings(values, scale, spacing)

    def tickSpacing(self, minVal, maxVal, size):
        font = self.style["tickFont"] or QFont()
        capacity = max(1, int(size / (QFontMetrics(font).height() + 8)))
        divisions = max(count for count in (1, 2, 5, 10) if count <= capacity)
        # 两位小数无法区分的刻度不再重复显示。
        step = max(abs(maxVal - minVal) / divisions, 0.01 / self.autoSIPrefixScale)
        return [(step, 0.0)]

    def title_width(self) -> float:
        return self.label.boundingRect().width() if self.label is not None and self.label.isVisible() else 0

    def required_width(self) -> float:
        ticks = max(24.0, self.textWidth) + self.style["tickTextOffset"][0] + max(0, self.style["tickLength"]) + 8
        return math.ceil(max(ticks, self.title_width() + 12))

    def _updateWidth(self):
        if self.orientation not in ("left", "right") or self.label is None:
            return super()._updateWidth()
        # Each right axis owns enough space for its horizontal title and ticks.
        width = self.fixedWidth if self.fixedWidth is not None else self.required_width()
        self.setMaximumWidth(width)
        self.setMinimumWidth(width)
        self.resizeEvent()
        self.picture = None

    def resizeEvent(self, ev=None):
        super().resizeEvent(ev)
        if self.orientation in ("left", "right") and self.label is not None and self.label.isVisible():
            self.label.setRotation(0)
            bounds = self.label.boundingRect()
            axis_x = self.size().width() if self.orientation == "left" else 0
            x = axis_x - bounds.width() / 2
            # Keep titles above the cursor badges as well as the topmost tick.
            self.label.setPos(x, -bounds.height() - 36)

    def boundingRect(self):
        bounds = super().boundingRect()
        if self.label is not None and self.label.isVisible():
            bounds = bounds.united(self.label.mapRectToParent(self.label.boundingRect()))
        return bounds


class TimeAxis(MajorAxis):
    """按刻度间距显示秒、分或小时，数据本身仍是秒。"""

    def tickStrings(self, values, scale, spacing):
        labels = []
        for value in values:
            if spacing >= 3600:
                labels.append(f"{value / 3600:.2f}")
            elif spacing >= 60:
                labels.append(f"{value / 60:.1f}")
            elif spacing >= 1:
                labels.append(f"{value:.1f}")
            else:
                labels.append(f"{value:.2f}")
        return labels

    def tickValues(self, minVal, maxVal, size):
        levels = super().tickValues(minVal, maxVal, size)
        if not levels or minVal > 1e-6:
            return levels
        spacing, values = levels[0]
        if any(abs(value) <= 1e-6 for value in values):
            return levels
        if minVal <= 0.0 <= maxVal:
            levels[0] = (spacing, [0.0, *values])
        return levels

    def boundingRect(self):
        # 刻度贴在左端时，文字有一半在轴外，默认会被丢掉。留出这段宽度，0 才能画出来。
        return super().boundingRect().adjusted(-48, 0, 28, 0)


class PlotPanel(QFrame):
    sample_hz_changed = Signal(int)
    data_state_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("plotHost")
        self._count = 0
        self._head = 0
        self._t = np.empty(_CAPACITY, np.float64)
        self._series = {key: np.empty(_CAPACITY, np.float32) for key in _STORED}
        self._cc = np.empty(_CAPACITY, np.uint8)
        self._on = np.empty(_CAPACITY, np.uint8)
        self._hist_t = np.empty(0, np.float64)
        self._hist = {key: np.empty(0, np.float32) for key in _STORED}
        self._hist_cc = np.empty(0, np.uint8)
        self._hist_on = np.empty(0, np.uint8)
        self._view = "live"
        self._layout_mode = "overlay"
        self._dirty = False
        self._navigation_dirty = False
        self._hold = False
        self._paused_until: float | None = None
        self._follow_x = True
        self._live_time_origin = 0.0
        self._y_mode = "fit"
        self._fitting = False
        self._window_s = 30.0
        self._scene: tuple | None = None
        self._plots: list[pg.PlotItem] = []
        self._views: list[pg.ViewBox] = []
        self._extras: list[tuple[pg.AxisItem, pg.ViewBox]] = []
        self._y_limits: dict[str, tuple[float, float, float]] = {}
        self._syncing_cursor = False
        self._cursor_xs: list[float] = []
        self._c1: list[CursorGuide] = []
        self._c2: list[CursorGuide] = []
        self._cursor_marks: dict[tuple[int, str], pg.ScatterPlotItem] = {}
        self._cursor_tags: dict[tuple[int, str], ValueTag] = {}
        self._cursor_badges: list[tuple[pg.ViewBox, CursorBadge, int]] = []
        self._cursor_spans: list[pg.LinearRegionItem] = []
        self._cursor_deltas: list[tuple[pg.ViewBox, DeltaSpan]] = []
        self._value_deltas: dict[str, ValueDeltaSpan] = {}
        self._selected_cursor: int | None = None
        self._cursors_visible = True
        self._grid_visible = True

        self.checks: dict[str, QCheckBox] = {}
        self.channel_tools = _tool_group()
        channel_row = QHBoxLayout(self.channel_tools)
        channel_row.setContentsMargins(0, 0, 0, 0)
        channel_row.setSpacing(6)
        for key, title, color, _fmt, _unit, checked, _span in CHANNELS:
            box = ChannelCheck(title, color)
            box.setFixedHeight(CONTROL_HEIGHT)
            box.setChecked(checked)
            box.toggled.connect(self._on_channel_toggled)
            self.checks[key] = box
            channel_row.addWidget(box)
        self.sample_hz = SampleRateBox()
        self.sample_hz.setObjectName("plotChoice")
        self.sample_hz.setAccessibleName("采样率")
        self.sample_label = QLabel("采样率")
        self.sample_label.setFixedHeight(CONTROL_HEIGHT)
        self.view_tools = _tool_group()
        view_row = QHBoxLayout(self.view_tools)
        view_row.setContentsMargins(0, 0, 0, 0)
        view_row.setSpacing(6)
        view_row.addWidget(self.sample_label)
        view_row.addWidget(self.sample_hz)
        self.layout_box = LucideComboBox()
        self.layout_box.addItem("混合", "overlay")
        self.layout_box.addItem("分开", "stack")
        self.layout_box.setObjectName("plotChoice")
        view_row.addWidget(_tool_label("布局", "layout-grid"))
        view_row.addWidget(self.layout_box)
        self.window_box = LucideComboBox()
        for label, _seconds in _WINDOWS:
            self.window_box.addItem(label)
        self.window_box.setCurrentIndex(1)
        self.window_box.setObjectName("plotChoice")
        view_row.addWidget(_tool_label("窗口", "clock"))
        view_row.addWidget(self.window_box)
        self.plot_tools = _tool_group()
        action_row = QHBoxLayout(self.plot_tools)
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(6)
        self.y_button = _tool("纵轴手动", "sliders-horizontal")
        action_row.addWidget(self.y_button)
        self.hold_button = _tool("暂停", "pause")
        self.fit_button = _tool("默认", "refresh-cw")
        self.return_button = _tool("返回实时", "activity")
        self.return_button.hide()
        self.clear_button = _tool("清除", "brush")
        for button in (
            self.hold_button,
            self.fit_button,
            self.return_button,
            self.clear_button,
        ):
            action_row.addWidget(button)
        self.more_button = _tool("", "ellipsis-vertical")
        self.more_button.setObjectName("overflowButton")
        self.more_button.setToolTip("更多操作")
        self.more_button.setAccessibleName("更多操作")
        self.more_menu = QMenu(self.more_button)
        self.more_menu.setObjectName("plotMoreMenu")
        for text, icon in (
            ("导出数据（CSV、Excel）", "download"),
            ("保存曲线截图（PNG）", "image"),
            ("曲线设置（线宽、颜色、网格）", "activity"),
            ("游标设置（显示、隐藏、重置测量游标）", "scan"),
            ("高级显示设置（坐标轴范围、数值精度等）", "settings"),
        ):
            action = self.more_menu.addAction(lucide_icon(icon), text)
            action.setEnabled(False)
        self.more_button.clicked.connect(self._show_more_menu)
        self._toolbar = PlotToolbar((self.channel_tools, self.view_tools, self.plot_tools), self.more_button)
        self._toolbar_controls = (
            self.sample_hz, self.layout_box, self.window_box, self.y_button, self.hold_button,
            self.fit_button, self.return_button, self.clear_button, self.more_button,
        )

        self.canvas = pg.GraphicsLayoutWidget()
        self.canvas.setBackground(colors()["plot_bg"])
        self.canvas.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.canvas.installEventFilter(self)
        viewport = self.canvas.viewport()
        viewport.setToolTip(
            "主曲线绘图区\n滚轮缩放时间轴\nShift + 滚轮横向平移\n按住鼠标左键拖动以横向平移"
        )
        viewport.installEventFilter(self)
        self.curves = {}
        for key, title, color, _fmt, _unit, _checked, _span in CHANNELS:
            # Qt draws antialiased single-pixel lines much faster on dense traces.
            curve = pg.PlotDataItem(
                pen=pg.mkPen(color, width=1), name=title, antialias=True, autoDownsampleFactor=1.0,
            )
            curve.setClipToView(True)
            curve.setDownsampling(auto=True, method="peak")
            self.curves[key] = curve
        self.measure = QLabel("")
        self.measure.setObjectName("hint")
        self.measure.hide()
        self.navigator = WaveformNavigator()
        self.navigator.range_changed.connect(self._navigate_x)
        self.navigator.return_requested.connect(self._resume_live)
        self.navigator.preview_requested.connect(self._update_navigator_preview)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self._toolbar)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.navigator)
        layout.addWidget(self.measure)

        self.sample_hz.valueChanged.connect(self._on_sample_rate)
        self.layout_box.currentIndexChanged.connect(self._on_layout)
        self.window_box.currentIndexChanged.connect(self._on_window)
        self.y_button.clicked.connect(self._toggle_y)
        self.hold_button.clicked.connect(self._toggle_hold)
        self.fit_button.clicked.connect(self._click_fit)
        self.return_button.clicked.connect(self.show_live)
        self.clear_button.clicked.connect(self._click_clear)
        self.canvas.scene().sigMouseClicked.connect(self._on_plot_click)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(_FRAME_MS)
        self._timer.timeout.connect(self._on_frame)
        self._timer.start()
        self._cursor_measure_timer = QTimer(self)
        self._cursor_measure_timer.setSingleShot(True)
        self._cursor_measure_timer.setInterval(16)
        self._cursor_measure_timer.timeout.connect(self._update_cursor_marks)
        self._sync_plot_actions()
        self._redraw()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._align_toolbar()

    def _align_toolbar(self) -> None:
        """Keep actions visible and scroll selectors when horizontal space is limited."""
        for control in self._toolbar_controls:
            width = CONTROL_HEIGHT if control is self.more_button else control.sizeHint().width()
            if control.width() != width:
                control.setFixedWidth(width)
        self._toolbar.arrange()

    def apply_theme(self) -> None:
        palette = colors()
        pg.setConfigOptions(foreground=palette["plot_fg"], background=palette["plot_bg"])
        self.canvas.setBackground(palette["plot_bg"])
        for plot in self._plots:
            for name in ("left", "bottom", "right"):
                axis = plot.getAxis(name)
                axis.setTextPen(pg.mkPen(palette["axis_text"]))
                axis.setPen(pg.mkPen(palette["axis"]))
        self._scene = None
        self._dirty = True
        self.sample_hz.update()
        self.navigator.apply_theme()

    def _on_sample_rate(self, hz: int) -> None:
        self.sample_hz_changed.emit(hz)

    def _show_more_menu(self) -> None:
        self.more_menu.popup(self.more_button.mapToGlobal(self.more_button.rect().bottomLeft()) + QPoint(0, 4))

    def add_sample(self, sample: Sample) -> None:
        was_empty = self._count == 0
        if was_empty:
            self._live_time_origin = time.monotonic() - sample.t
        index = self._head
        self._t[index] = sample.t
        for key in self._series:
            self._series[key][index] = getattr(sample, key)
        self._cc[index] = 1 if sample.constant_current else 0
        self._on[index] = 1 if sample.output_on else 0
        self._head = (index + 1) % _CAPACITY
        self._count = min(_CAPACITY, self._count + 1)
        if self._view == "live":
            self._dirty = True
            if was_empty:
                self.data_state_changed.emit()

    def clear(self) -> None:
        self._delete_all_cursors()
        if self._view == "history":
            self._clear_history()
            self.show_live()
            return
        self._count = 0
        self._head = 0
        if self._hold:
            self._paused_until = -math.inf
        self._y_limits.clear()
        self._follow_x = True
        self._redraw()
        self.data_state_changed.emit()

    def _resume_live(self) -> None:
        self._hold = False
        self._paused_until = None
        self._sync_plot_actions()
        self.show_live()

    def fit(self) -> None:
        self._fitting = True
        self._y_mode = "fit"
        self._sync_plot_actions()
        self._y_limits.clear()
        if self._view == "history" and len(self._hist_t):
            self._follow_x = False
            self._set_x_range(float(self._hist_t[0]), float(self._hist_t[-1]))
        else:
            self._follow_x = True
        self._redraw()
        self._fitting = False

    def show_live(self) -> None:
        if self._view != "live":
            self.navigator.reset_source()
        self._view = "live"
        self._follow_x = not self._hold
        self.return_button.hide()
        self._align_toolbar()
        self._y_limits.clear()
        self._redraw()
        self.data_state_changed.emit()

    def export_csv(self) -> None:
        count = self._active_count()
        if count == 0:
            return
        path, _selected = QFileDialog.getSaveFileName(self, "保存", "PowerStudio.csv", "CSV (*.csv)")
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        times, series, _cc, _on, order = self._active_rows()
        with open(path, "w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow([_csv_title(title, unit) for title, _key, unit in _CSV_FIELDS] + list(_CSV_EXTRA))
            for index in order:
                writer.writerow(
                    [
                        f"{times[index]:.3f}",
                        f"{series['voltage_v'][index]:.3f}",
                        f"{series['current_a'][index]:.3f}",
                        f"{series['power_w'][index]:.2f}",
                        f"{series['input_voltage_v'][index]:.2f}",
                        f"{series['temperature_c'][index]:.1f}",
                        "恒流" if _cc[index] else "恒压",
                        "开" if _on[index] else "关",
                    ]
                )

    def load_csv(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(self, "打开", "", "CSV (*.csv)")
        if not path:
            return
        try:
            loaded = _read_csv(path)
        except (OSError, ValueError, csv.Error) as exc:
            QMessageBox.warning(self, "打开", f"无法读取曲线文件：{exc}")
            return
        if loaded is None:
            QMessageBox.warning(self, "打开", "文件里没有可用的时间、电压或电流列。")
            return
        self._hist_t, self._hist, self._hist_cc, self._hist_on = loaded
        self.navigator.reset_source()
        self._view = "history"
        self._follow_x = False
        self._y_limits.clear()
        self.return_button.show()
        self._align_toolbar()
        self._set_x_range(float(self._hist_t[0]), float(self._hist_t[-1]))
        self._redraw()
        self.data_state_changed.emit()

    def _on_layout(self) -> None:
        self._layout_mode = str(self.layout_box.currentData())
        self._scene = None
        self._redraw()

    def _on_window(self) -> None:
        self._window_s = _WINDOWS[self.window_box.currentIndex()][1]
        self._dirty = True

    def _on_frame(self) -> None:
        if self._navigation_dirty or (self._dirty and not self._hold):
            self._redraw()
        elif self.isVisible() and self._scene and self._scene[1] and self._count and self._follows_live():
            self._advance_live_range()

    def _follows_live(self) -> bool:
        return self._view == "live" and self._follow_x and not self._hold

    def _advance_live_range(self) -> tuple[float, float]:
        latest = self._latest_t()
        elapsed = time.monotonic() - self._live_time_origin
        # Advance between samples, then stop scrolling if feedback stalls.
        end = max(self._window_s, latest, min(elapsed, latest + _LIVE_SCROLL_GRACE_S))
        start = end - self._window_s
        if self._master().viewRange()[0] != [start, end]:
            self._set_x_range(start, end)
        return start, end

    def _toggle_hold(self) -> None:
        self._flash(self.hold_button)
        self._hold = not self._hold
        self._paused_until = (self._latest_live_t() if self._count else -math.inf) if self._hold else None
        self._sync_plot_actions()
        if not self._hold:
            if self._view == "live":
                self._follow_x = True
            self._dirty = True
        self._sync_navigator()

    def _sync_plot_actions(self) -> None:
        """Toggle button labels describe the next action, not the current state."""
        self.hold_button.setText("开始" if self._hold else "暂停")
        button_icon(self.hold_button, "play" if self._hold else "pause")
        self.hold_button.setToolTip("当前已暂停，点击开始绘图" if self._hold else "当前正在绘图，点击暂停绘图")
        automatic = self._y_mode == "fit"
        self.y_button.setText("纵轴手动" if automatic else "纵轴自动")
        self.y_button.setToolTip("当前纵轴自动缩放，点击切换为手动" if automatic else "当前纵轴手动缩放，点击切换为自动")

    def _click_fit(self) -> None:
        self._flash(self.fit_button)
        self.fit()

    def _click_clear(self) -> None:
        self._flash(self.clear_button)
        self.clear()

    def _flash(self, button: QPushButton) -> None:
        button.setProperty("flash", True)
        _repolish(button)
        QTimer.singleShot(180, lambda target=button: self._unflash(target))

    def _unflash(self, button: QPushButton) -> None:
        button.setProperty("flash", False)
        _repolish(button)

    def _toggle_y(self) -> None:
        self._flash(self.y_button)
        if self._y_mode == "fit":
            self._y_mode = "manual"
        else:
            self._y_mode = "fit"
            self._y_limits.clear()
            self._dirty = True
        self._sync_plot_actions()

    def _on_channel_toggled(self) -> None:
        self._scene = None
        self._redraw()

    def _redraw(self) -> None:
        self._dirty = False
        self._navigation_dirty = False
        visible = tuple(key for key, *_rest in CHANNELS if self.checks[key].isChecked())
        signature = (self._layout_mode, visible)
        if signature != self._scene:
            prior_range = self._master().viewRange()[0] if self._plots else (0, self._window_s)
            self._scene = signature
            self._build_scene(list(visible))
            self._set_x_range(*prior_range)
            self.navigator.schedule_preview()
        bounds = self._sync_navigator()
        if bounds is None or not visible:
            for curve in self.curves.values():
                curve.setData([], [])
            if bounds is None:
                self._set_x_range(0, self._window_s)
            self._apply_y(visible, None)
            self._apply_grid()
            self._update_cursor_marks()
            self._update_measure()
            return
        if self._follows_live():
            x0, x1 = self._advance_live_range()
        else:
            x0, x1 = self._master().viewRange()[0]
            x0 = max(0.0, x0)
        span = self._display_span(max(0.0, x0 - 0.05), x1 + 0.05)
        times = None if span is None else span[0]
        for key, curve in self.curves.items():
            if key not in visible or span is None:
                curve.setData([], [])
                curve.hide()
                continue
            curve.show()
            curve.setData(times, span[1][key], connect="finite")
        self._apply_time_unit(x1 - x0)
        self._apply_y(visible, span)
        self._align_stack_axes()
        self._apply_grid()
        self._update_cursor_marks()
        self._update_measure()

    def _build_scene(self, visible: list[str]) -> None:
        self._cursor_measure_timer.stop()
        self._discard_scene_extras()
        for curve in self.curves.values():
            host = curve.getViewBox()
            if host is not None:
                host.removeItem(curve)
        self.canvas.clear()
        self._plots = []
        self._views = []
        self._extras = []
        self._c1 = []
        self._c2 = []
        self._cursor_marks = {}
        self._cursor_tags = {}
        self._cursor_badges = []
        self._cursor_spans = []
        self._cursor_deltas = []
        self._value_deltas = {}
        if self._layout_mode == "stack":
            keys = visible or ["voltage_v"]
            for row, key in enumerate(keys):
                plot = self._make_plot(show_time=row == len(keys) - 1)
                meta = _meta(key)
                left = plot.getAxis("left")
                left.enableAutoSIPrefix(False)
                left.setLabel(meta[1], units=meta[4], color=meta[2])
                left.setPen(pg.mkPen(meta[2]))
                _pin_grid(left)
                plot.hideAxis("right")
                self.canvas.addItem(plot, row, 0)
                self._plots.append(plot)
                self._views.append(plot.vb)
                if key in visible:
                    self._move_curve(key, plot.vb)
                if row:
                    plot.setXLink(self._plots[0])
            self._align_stack_axes()
            QTimer.singleShot(0, self._align_stack_axes)
        else:
            plot = self._make_plot(show_time=True)
            self.canvas.addItem(plot, 0, 0)
            self._plots.append(plot)
            self._place_overlay(plot, visible)
        self._install_cursors()
        self._install_cursor_marks()
        if self._plots:
            self._master().sigResized.connect(self._sync_views)
            self._master().sigXRangeChanged.connect(self._sync_navigator_range)
            self._sync_views()

    def _place_overlay(self, plot: pg.PlotItem, visible: list[str]) -> None:
        if not visible:
            plot.setLabel("left", "")
            plot.hideAxis("right")
            self._views = [plot.vb]
            return
        self._move_curve(visible[0], plot.vb)
        self._views = [plot.vb]
        meta = _meta(visible[0])
        left = plot.getAxis("left")
        left.enableAutoSIPrefix(False)
        left.setLabel(meta[1], units=meta[4], color=meta[2])
        left.setPen(pg.mkPen(meta[2]))
        _pin_grid(left)
        if len(visible) == 1:
            plot.hideAxis("right")
            return
        plot.showAxis("right")
        right_view = pg.ViewBox()
        plot.scene().addItem(right_view)
        plot.getAxis("right").linkToView(right_view)
        right_view.setXLink(plot)
        right_view.setMouseEnabled(x=True, y=False)
        right_view.enableAutoRange(x=False, y=False)
        right_view.setLimits(xMin=0)
        self._hook_context_menu(right_view)
        self._move_curve(visible[1], right_view)
        self._views.append(right_view)
        second = _meta(visible[1])
        right = plot.getAxis("right")
        right.enableAutoSIPrefix(False)
        right.setGrid(False)
        right.setLabel(second[1], units=second[4], color=second[2])
        right.setPen(pg.mkPen(second[2]))
        _fit_right_axis(right)
        for column, key in enumerate(visible[2:], start=3):
            axis = QuantityAxis("right")
            view = pg.ViewBox()
            meta = _meta(key)
            axis.enableAutoSIPrefix(False)
            axis.setGrid(False)
            axis.setTextPen(pg.mkPen(colors()["axis_text"]))
            axis.setLabel(meta[1], units=meta[4], color=meta[2])
            axis.setPen(pg.mkPen(meta[2]))
            _fit_right_axis(axis)
            plot.layout.addItem(axis, 2, column)
            plot.scene().addItem(view)
            axis.linkToView(view)
            view.setXLink(plot)
            view.setMouseEnabled(x=True, y=False)
            view.enableAutoRange(x=False, y=False)
            view.setLimits(xMin=0)
            self._hook_context_menu(view)
            self._extras.append((axis, view))
            self._views.append(view)
            self._move_curve(key, view)
        QTimer.singleShot(0, self._fit_right_axes)

    def _discard_scene_extras(self) -> None:
        """勾选通道会重建画面。先拆掉直接挂在场景上的光标饰物和叠加视图，避免旧交点留下来。"""
        scene = self.canvas.scene()
        if scene is None:
            return
        extras = [badge for _host, badge, _kind in self._cursor_badges]
        extras.extend([*self._c1, *self._c2])
        extras.extend(delta for _host, delta in self._cursor_deltas)
        extras.extend(self._value_deltas.values())
        extras.extend(view for view in self._views[1:])
        extras.extend(view for _axis, view in self._extras)
        for item in extras:
            if item.scene() is scene:
                scene.removeItem(item)

    def _align_stack_axes(self) -> None:
        """左轴标题长短不同，绘图区起点会错开。收成同一宽度后竖线对齐。"""
        if self._layout_mode != "stack" or len(self._plots) < 2:
            return
        widths = [_left_axis_width(plot.getAxis("left")) for plot in self._plots]
        width = max(widths) if widths else 0
        if width <= 0:
            return
        for plot in self._plots:
            axis = plot.getAxis("left")
            if axis.fixedWidth != width:
                axis.setWidth(width)

    def _make_plot(self, show_time: bool) -> pg.PlotItem:
        plot = pg.PlotItem(
            axisItems={
                "left": QuantityAxis(orientation="left"),
                "bottom": TimeAxis(orientation="bottom"),
                "right": QuantityAxis(orientation="right"),
            }
        )
        plot.hideButtons()
        # 每个子图都为完整的五边形和端点刻度预留空间。
        plot.layout.setContentsMargins(0, 62, 12, 10)
        plot.setMenuEnabled(False, None)
        plot.showGrid(x=True, y=True, alpha=1)
        plot.setMouseEnabled(x=True, y=False)
        plot.vb.setMouseMode(pg.ViewBox.PanMode)
        plot.vb.enableAutoRange(x=False, y=False)
        plot.vb.setDefaultPadding(0)
        plot.vb.setLimits(xMin=0)
        for name in ("left", "bottom", "right"):
            axis = plot.getAxis(name)
            axis.setPen(pg.mkPen(colors()["axis"]))
            axis.setTextPen(pg.mkPen(colors()["axis_text"]))
        _pin_grid(plot.getAxis("left"))
        _pin_grid(plot.getAxis("bottom"))
        bottom = plot.getAxis("bottom")
        bottom.enableAutoSIPrefix(False)
        # 横轴端点文字向下留出半个纵轴刻度的字高，保护左右下角。
        bottom.setStyle(tickTextOffset=max(10, QFontMetrics(self.font()).height() // 2 + 4))
        if show_time:
            bottom.setLabel("时间", units="s")
        else:
            plot.hideAxis("bottom")
        self._hook_context_menu(plot.vb)
        return plot

    def _install_cursors(self) -> None:
        if not self._plots:
            return
        for kind, group in enumerate((self._c1, self._c2)):
            line = CursorGuide(self._plots[0].vb)
            self.canvas.scene().addItem(line)
            line.sigPositionChanged.connect(lambda _line, cursor=kind: self._sync_cursor(cursor, _line))
            line.selected.connect(lambda cursor=kind: self._select_cursor(cursor))
            line.drag_finished.connect(self._finish_cursor_drag)
            group.append(line)
        self._install_cursor_chrome()
        self._refresh_cursor_lines()

    def _refresh_cursor_lines(self) -> None:
        self._syncing_cursor = True
        for index, group in enumerate((self._c1, self._c2)):
            visible = index < len(self._cursor_xs)
            for line in group:
                line.setVisible(visible)
                if visible:
                    line.setValue(self._cursor_xs[index])
        self._syncing_cursor = False
        self._update_cursor_marks()

    def _install_cursor_marks(self) -> None:
        """每个光标和每条可见曲线的交点放一个小圆点。"""
        self._cursor_marks = {}
        self._cursor_tags = {}
        visible = [key for key, *_rest in CHANNELS if self.checks[key].isChecked()]
        for kind in (0, 1):
            for key in visible:
                view = self.curves[key].getViewBox()
                if view is None:
                    continue
                color = _meta(key)[2]
                mark = pg.ScatterPlotItem(
                    size=8,
                    symbol="o",
                    pxMode=True,
                    pen=pg.mkPen("#F4F4F4", width=1.2),
                    brush=pg.mkBrush(color),
                    hoverable=False,
                )
                mark.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                mark.setZValue(20)
                view.addItem(mark, ignoreBounds=True)
                tag = ValueTag()
                view.addItem(tag, ignoreBounds=True)
                self._cursor_marks[(kind, key)] = mark
                self._cursor_tags[(kind, key)] = tag
        self._update_cursor_marks()

    def _update_cursor_marks(self) -> None:
        if not self._cursors_visible:
            for item in [*self._c1, *self._c2, *self._cursor_marks.values(),
                         *self._cursor_tags.values(), *self._cursor_spans, *self._value_deltas.values(),
                         *(badge for _host, badge, _kind in self._cursor_badges),
                         *(delta for _host, delta in self._cursor_deltas)]:
                item.hide()
            return
        occupied = []
        for (kind, key), mark in self._cursor_marks.items():
            tag = self._cursor_tags.get((kind, key))
            if kind >= len(self._cursor_xs):
                mark.setData([], [])
                if tag is not None:
                    tag.hide()
                continue
            point = self._curve_at(key, self._cursor_xs[kind])
            if point is None:
                mark.setData([], [])
                if tag is not None:
                    tag.hide()
                continue
            mark.setData([point[0]], [point[1]])
            mark.show()
            if tag is not None:
                tag.setPos(point[0], point[1])
                tag.set_reading(f"C{kind + 1}  {_format_quantity(point[1], _meta(key)[4])}", _meta(key)[2])
                view = self.curves[key].getViewBox()
                anchor = _view_scene(view, *point)
                bounds = view.sceneBoundingRect().adjusted(4, 4, -4, -48)
                placed = _place_label(anchor, tag.boundingRect().size(), bounds, occupied)
                tag.set_offset(placed.topLeft() - anchor)
                tag.setVisible(view.sceneBoundingRect().contains(anchor))
                if tag.isVisible():
                    occupied.append(placed)
        self._update_cursor_chrome()

    def _install_cursor_chrome(self) -> None:
        """顶端五边形标号，以及两根光标之间的浅色区间。"""
        self._cursor_badges = []
        self._cursor_spans = []
        self._cursor_deltas = []
        if self._layout_mode == "overlay":
            hosts = [self._views[-1]] if self._views else []
        else:
            hosts = [plot.vb for plot in self._plots]
        for host in hosts:
            span = pg.LinearRegionItem(
                values=(0, 1),
                movable=False,
                brush=pg.mkBrush(186, 206, 230, 16),
                pen=pg.mkPen(None),
            )
            span.setZValue(-20)
            span.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            for edge in span.lines:
                edge.setVisible(False)
            host.addItem(span, ignoreBounds=True)
            self._cursor_spans.append(span)
            scene = host.scene()
            if host is hosts[-1]:
                delta = DeltaSpan()
                if scene is not None:
                    scene.addItem(delta)
                self._cursor_deltas.append((host, delta))
            host.sigRangeChanged.connect(lambda *_args: self._update_cursor_marks())
            host.sigResized.connect(lambda *_args: self._update_cursor_marks())
            if host is not hosts[0]:
                continue
            for kind in (0, 1):
                badge = CursorBadge(f"C{kind + 1}", _CURSOR_RED, host)
                badge.selected.connect(lambda cursor=kind: self._select_cursor(cursor))
                badge.dragged.connect(lambda value, cursor=kind: self._move_cursor_to(cursor, value))
                badge.drag_finished.connect(self._finish_cursor_drag)
                if scene is not None:
                    scene.addItem(badge)
                self._cursor_badges.append((host, badge, kind))
        for key, _title, color, *_rest in self._visible_channels():
            delta = ValueDeltaSpan(color, *_DELTA_SYMBOLS[key])
            self.canvas.scene().addItem(delta)
            self._value_deltas[key] = delta

    def _position_cursors(self) -> None:
        if self._plots:
            first = self._plots[0].vb
            top = first.sceneBoundingRect().top()
            bottom = self._plots[-1].vb.sceneBoundingRect().bottom()
            for kind, group in enumerate((self._c1, self._c2)):
                for line in group:
                    visible = self._cursors_visible and kind < len(self._cursor_xs)
                    if visible:
                        x = _view_scene(first, self._cursor_xs[kind], first.viewRange()[1][1]).x()
                        line.set_scene_span(x, top, bottom)
                        bounds = first.sceneBoundingRect()
                        visible = bounds.left() - 1 <= x <= bounds.right()
                    line.setVisible(visible)
        for host, badge, kind in self._cursor_badges:
            if not self._cursors_visible or kind >= len(self._cursor_xs):
                badge.hide()
                continue
            point = _view_scene(host, self._cursor_xs[kind], host.viewRange()[1][1])
            rect = host.sceneBoundingRect()
            badge.setPos(point)
            badge.setVisible(rect.left() - 1 <= point.x() <= rect.right())

    def _update_cursor_chrome(self) -> None:
        self._position_cursors()
        show_span = len(self._cursor_xs) >= 2
        if show_span:
            low, high = sorted((self._cursor_xs[0], self._cursor_xs[1]))
            show_span = high > low
        for span in self._cursor_spans:
            if not show_span:
                span.hide()
                continue
            span.setRegion((low, high))
            span.show()
        for host, delta in self._cursor_deltas:
            if not show_span:
                delta.hide()
                continue
            left = _view_scene(host, low, host.viewRange()[1][0])
            right = _view_scene(host, high, host.viewRange()[1][0])
            rect = host.sceneBoundingRect()
            if left.x() < rect.left() - 1 or right.x() > rect.right():
                delta.hide()
                continue
            delta.setPos(left.x(), left.y() - 6)
            delta.set_measure(abs(right.x() - left.x()), f"Δt={abs(high - low):.2f} s", rect)
            delta.show()
        occupied = [
            tag.boundingRect().translated(tag.mapToScene(QPointF()))
            for tag in self._cursor_tags.values() if tag.isVisible()
        ]
        for index, (key, delta) in enumerate(self._value_deltas.items()):
            delta.hide()
            if len(self._cursor_xs) < 2:
                continue
            first = self._curve_at(key, self._cursor_xs[0])
            second = self._curve_at(key, self._cursor_xs[1])
            if first is None or second is None:
                continue
            host = self.curves[key].getViewBox()
            rect = host.sceneBoundingRect()
            p1, p2 = _view_scene(host, *first), _view_scene(host, *second)
            if not rect.contains(p1) or not rect.contains(p2):
                continue
            # 不同通道各用一条竖向测量线，虚线端点连接实际参与计算的交点。
            fraction = (index + 1) / (len(self._value_deltas) + 1) if self._layout_mode == "overlay" else 0.5
            x = p1.x() + (p2.x() - p1.x()) * fraction
            unit = _meta(key)[4]
            delta.set_measure(p1, p2, x, _format_quantity(second[1] - first[1], unit),
                              rect.adjusted(4, 4, -4, -48), occupied)
            occupied.append(delta.label_scene_rect())
            delta.show()

    def _curve_at(self, key: str, target: float) -> tuple[float, float] | None:
        count = self._active_count()
        if count == 0:
            return None
        if key not in (self._hist if self._view == "history" else self._series):
            return None
        if self._view == "history":
            return _interp_at(self._hist_t, self._hist[key], target)
        if self._count < _CAPACITY:
            return _interp_at(self._t[:count], self._series[key][:count], target)
        # Search the logical ring directly instead of copying every channel on each mouse move.
        first, last = self._head, (self._head - 1) % _CAPACITY
        if target < self._t[first] or target > self._t[last]:
            return None
        low, high = 0, count
        while low < high:
            middle = (low + high) // 2
            if self._t[(self._head + middle) % _CAPACITY] <= target:
                low = middle + 1
            else:
                high = middle
        left = (self._head + max(0, low - 1)) % _CAPACITY
        right = (self._head + min(count - 1, low)) % _CAPACITY
        return _interp_at(np.array([self._t[left], self._t[right]]),
                          np.array([self._series[key][left], self._series[key][right]]), target)

    def _sync_cursor(self, kind: int, line: CursorGuide) -> None:
        if self._syncing_cursor:
            return
        if kind >= len(self._cursor_xs):
            return
        value = float(line.value())
        self._move_cursor_to(kind, value)

    def _move_cursor_to(self, kind: int, value: float) -> None:
        if kind >= len(self._cursor_xs):
            return
        self._cursor_xs[kind] = value
        self._select_cursor(kind)
        self._syncing_cursor = True
        for line in self._c1 if kind == 0 else self._c2:
            line.setValue(value)
        self._syncing_cursor = False
        self._position_cursors()
        if not self._cursor_measure_timer.isActive():
            self._cursor_measure_timer.start()

    def _finish_cursor_drag(self) -> None:
        self._cursor_measure_timer.stop()
        self._update_cursor_marks()

    def _update_measure(self) -> None:
        self.measure.clear()
        self.measure.hide()

    def _visible_channels(self) -> list[tuple]:
        return [item for item in CHANNELS if self.checks[item[0]].isChecked()]

    def _on_plot_click(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        view = self._view_at(event.scenePos())
        if view is None:
            return
        near = self._cursor_index_at(event.scenePos())
        if near is not None:
            self._select_cursor(near)
            return
        if not event.double():
            return
        sample = self._nearest(view.mapSceneToView(event.scenePos()).x())
        if sample is None:
            return
        moment = sample["t"]
        if len(self._cursor_xs) < 2:
            self._cursor_xs.append(moment)
            chosen = len(self._cursor_xs) - 1
        else:
            chosen = min((0, 1), key=lambda index: abs(self._cursor_xs[index] - moment))
            self._cursor_xs[chosen] = moment
        self._select_cursor(chosen)
        self._refresh_cursor_lines()
        self._update_measure()

    def _hook_context_menu(self, view: pg.ViewBox) -> None:
        """Expose power-supply chart operations instead of generic plotting internals."""
        if getattr(view, "_delete_menu_hooked", False):
            return
        if not view.menuEnabled():
            view.setMenuEnabled(True)
        view._delete_menu_hooked = True
        view.wheelEvent = lambda event, axis=None: self._wheel(view, event)
        view.sigRangeChangedManually.connect(self._on_user_x)

        def raise_menu(ev, view=view):
            previous = getattr(self, "_context_menu", None)
            if previous is not None:
                previous.hide()
                previous.deleteLater()
            menu = QMenu(self.canvas)
            menu.setObjectName("appMenu")
            self.populate_plot_menu(menu)
            self._context_menu = menu
            menu.popup(ev.screenPos().toPoint())

        view.raiseContextMenu = raise_menu

    def populate_plot_menu(self, menu: QMenu, shortcuts: bool = False) -> None:
        menu.clear()
        def add(parent, text, callback, icon=None, checked=None, enabled=True):
            action = parent.addAction(lucide_icon(icon), text) if icon else parent.addAction(text)
            action.setEnabled(enabled)
            if checked is not None:
                action.setCheckable(True)
                action.setChecked(checked)
            action.triggered.connect(lambda value=False: callback(value))
            return action
        reset = add(menu, "重置视图", lambda _value: self.fit_button.click(), "refresh-cw")
        if shortcuts:
            reset.setShortcut("F7")
        pause = add(menu, "暂停绘图", lambda _value: self.hold_button.click(), "pause", checked=self._hold)
        if shortcuts:
            pause.setShortcut("F6")
        add(menu, "纵轴自动缩放", lambda _value: self.y_button.click(), "sliders-horizontal", checked=self._y_mode == "fit")
        layout = menu.addMenu("曲线布局")
        for index in range(self.layout_box.count()):
            add(layout, self.layout_box.itemText(index), lambda _value, i=index: self.layout_box.setCurrentIndex(i),
                checked=self.layout_box.currentIndex() == index)
        channels = menu.addMenu("显示曲线")
        for key, title, *_rest in CHANNELS:
            add(channels, title, lambda value, k=key: self.checks[k].setChecked(value), checked=self.checks[key].isChecked())
        add(menu, "显示网格", self.set_grid_visible, checked=self._grid_visible)
        rate = menu.addMenu("采样率")
        for value in SampleRateBox.RATES:
            add(rate, f"{value} Hz", lambda _checked, v=value: self.sample_hz.setValue(v), checked=self.sample_hz.value() == value)
        duration = menu.addMenu("时间窗口")
        for index in range(self.window_box.count()):
            add(duration, self.window_box.itemText(index), lambda _checked, i=index: self.window_box.setCurrentIndex(i),
                checked=self.window_box.currentIndex() == index)
        menu.addSeparator()
        cursors = menu.addMenu("测量游标")
        add(cursors, "显示测量游标", self.set_cursors_visible, checked=self._cursors_visible)
        add(cursors, "定位 C1 / C2", lambda _checked: self.reset_cursors(), "scan", enabled=self._active_count() > 0)
        add(cursors, "复制测量结果", lambda _checked: self.copy_cursor_readings(), enabled=bool(self._cursor_xs))
        for index in range(len(self._cursor_xs)):
            add(cursors, f"删除 C{index + 1}", lambda _checked, i=index: self._delete_cursor(i), "trash")
        add(cursors, "删除全部游标", lambda _checked: self._delete_all_cursors(), "trash", enabled=bool(self._cursor_xs))
        menu.addSeparator()
        add(menu, "导出 CSV 数据…", lambda _checked: self.export_csv(), "download", enabled=self._active_count() > 0)
        add(menu, "返回实时数据", lambda _checked: self.show_live(), "activity", enabled=self._view == "history")
        add(menu, "清除曲线数据", lambda _checked: self.clear_button.click(), "brush", enabled=self._active_count() > 0)

    def set_grid_visible(self, visible: bool) -> None:
        self._grid_visible = bool(visible)
        self._apply_grid()

    def set_cursors_visible(self, visible: bool) -> None:
        self._cursors_visible = bool(visible)
        self._update_cursor_marks()

    def reset_cursors(self) -> None:
        count = self._active_count()
        if not count:
            return
        if self._view == "history":
            first, last = float(self._hist_t[0]), float(self._hist_t[-1])
        else:
            first = float(self._t[0 if count < _CAPACITY else self._head])
            last = self._latest_t()
        low, high = self._master().viewRange()[0]
        low, high = max(low, first), min(high, last)
        if high < low:
            low, high = first, last
            self._set_x_range(first, last)
        self._cursor_xs = [low] if high == low else [low + (high - low) / 3, low + 2 * (high - low) / 3]
        self._cursors_visible = True
        self._refresh_cursor_lines()

    def copy_cursor_readings(self) -> None:
        rows = []
        for index, moment in enumerate(self._cursor_xs):
            values = [f"C{index + 1}", f"时间 {moment:.3f} s"]
            for key, title, _color, _fmt, unit, *_rest in self._visible_channels():
                point = self._curve_at(key, moment)
                if point is not None:
                    values.append(f"{title} {_format_quantity(point[1], unit)}")
            rows.append("\t".join(values))
        if len(self._cursor_xs) == 2:
            rows.append(f"Δt={abs(self._cursor_xs[1] - self._cursor_xs[0]):.3f} s")
        if rows:
            QApplication.clipboard().setText("\n".join(rows))

    def _delete_cursor(self, index: int) -> None:
        if index < 0 or index >= len(self._cursor_xs):
            return
        del self._cursor_xs[index]
        if self._selected_cursor == index:
            self._selected_cursor = None
        elif self._selected_cursor is not None and self._selected_cursor > index:
            self._selected_cursor -= 1
        self._refresh_cursor_lines()
        self._update_measure()

    def _delete_all_cursors(self) -> None:
        self._cursor_xs.clear()
        self._selected_cursor = None
        self._refresh_cursor_lines()
        self._update_measure()

    def _select_cursor(self, index: int) -> None:
        if index < 0 or index >= len(self._cursor_xs):
            return
        self._selected_cursor = index
        self.canvas.setFocus(Qt.FocusReason.MouseFocusReason)

    def _cursor_index_at(self, scene_pos) -> int | None:
        for index in range(len(self._cursor_xs)):
            group = self._c1 if index == 0 else self._c2
            if not group:
                continue
            line_x = group[0].mapToScene(group[0].boundingRect().center()).x()
            if abs(scene_pos.x() - line_x) <= 8:
                return index
        return None

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.ToolTip and watched is self.canvas.viewport():
            if not any(item.toolTip() for item in self.canvas.items(event.pos())):
                QToolTip.showText(event.globalPos(), watched.toolTip(), watched, watched.rect())
                return True
        if watched is self.canvas and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self._selected_cursor is not None:
                self._delete_cursor(self._selected_cursor)
                return True
        return super().eventFilter(watched, event)

    def _fit_right_axes(self) -> None:
        for plot in self._plots:
            _fit_right_axis(plot.getAxis("right"))
        for axis, _view in self._extras:
            _fit_right_axis(axis)

    def _view_at(self, scene_pos) -> pg.ViewBox | None:
        for plot in self._plots:
            if plot.vb.sceneBoundingRect().contains(scene_pos):
                return plot.vb
        return None

    def _near_cursor(self, scene_pos) -> bool:
        for index in range(len(self._cursor_xs)):
            group = self._c1 if index == 0 else self._c2
            if not group:
                continue
            line_x = group[0].mapToScene(group[0].boundingRect().center()).x()
            if abs(scene_pos.x() - line_x) <= 8:
                return True
        return False

    def _nearest(self, target: float) -> dict[str, float] | None:
        count = self._active_count()
        if count == 0:
            return None
        times, series, _cc, _on, order = self._active_rows()
        if self._view == "history" or self._count < _CAPACITY:
            values = times[:count]
        else:
            values = times[order]
        spot = int(np.searchsorted(values, target))
        candidates = [pos for pos in (spot - 1, spot) if 0 <= pos < len(values)]
        if not candidates:
            return None
        spot = min(candidates, key=lambda pos: abs(float(values[pos]) - target))
        if abs(float(values[spot]) - target) > max(0.1, 2.0 / max(1, self.sample_hz.value())):
            return None
        index = spot if self._view == "history" or self._count < _CAPACITY else int(order[spot])
        found = {"t": float(times[index])}
        for key in series:
            found[key] = float(series[key][index])
        return found

    def _wheel(self, view: pg.ViewBox, event) -> None:
        steps = event.delta() / 120.0
        if steps == 0:
            event.accept()
            return
        left, right = self._master().viewRange()[0]
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            bounds = self._navigation_bounds()
            if bounds is not None:
                width = right - left
                self._navigate_x(*pan_range(left - steps * width * 0.2, width, bounds))
            event.accept()
            return
        factor = 0.85 ** steps
        anchor = view.mapSceneToView(event.scenePos()).x()
        span = max(MIN_TIME_SPAN, min(24 * 3600, (right - left) * factor))
        rel = (anchor - left) / max(right - left, 1e-12)
        new_left = max(0.0, anchor - rel * span)
        self._navigate_x(new_left, new_left + span)
        event.accept()

    def _on_user_x(self, *_args) -> None:
        if self._fitting:
            return
        self._follow_x = False
        self._navigation_dirty = True
        self._sync_navigator()

    def _navigate_x(self, start: float, end: float) -> None:
        self._on_user_x()
        self._set_x_range(start, end)

    def _navigation_bounds(self) -> tuple[float, float] | None:
        if not self._active_count():
            return None
        if self._view == "history":
            first, last = float(self._hist_t[0]), float(self._hist_t[-1])
        else:
            first = float(self._t[0 if self._count < _CAPACITY else self._head])
            last = self._latest_live_t()
            if self._paused_until is not None:
                last = min(last, self._paused_until)
        if last < first or not (math.isfinite(first) and math.isfinite(last)):
            return None
        first = max(0.0, first)
        return first, max(first + MIN_TIME_SPAN, last)

    def _sync_navigator(self) -> tuple[float, float] | None:
        bounds = self._navigation_bounds()
        following = bounds is not None and self._follows_live()
        can_return = self._view == "history" or (bounds is not None and not following)
        self.navigator.set_state(bounds, can_return, following)
        self._sync_navigator_range()
        return bounds

    def _sync_navigator_range(self, *_args) -> None:
        self.navigator.set_view_range(*self._master().viewRange()[0])

    def _update_navigator_preview(self) -> None:
        bounds = self._navigation_bounds()
        track = self.navigator.track
        span = self._display_span(*bounds) if bounds is not None else None
        if span is None:
            track.set_preview(np.empty(0), [])
            return
        times, series = span
        track.set_preview(times, [(color, series[key]) for key, _title, color, *_rest in self._visible_channels()])

    def _set_x_range(self, start: float, end: float) -> None:
        if not self._plots:
            return
        start = max(0.0, start)
        self._plots[0].setXRange(start, max(end, start + MIN_TIME_SPAN), padding=0)

    def _master(self) -> pg.ViewBox:
        return self._plots[0].vb

    def _apply_time_unit(self, span: float) -> None:
        unit = "h" if span >= 3600 else "min" if span >= 60 else "s"
        for plot in self._plots:
            axis = plot.getAxis("bottom")
            if axis.isVisible():
                axis.setLabel("时间", units=unit)

    def _apply_grid(self) -> None:
        """横线和竖线都用同一支浅色刻度笔，不跟着曲线颜色变。"""
        if not self._plots:
            return
        for plot in self._plots:
            left = plot.getAxis("left")
            bottom = plot.getAxis("bottom")
            _pin_grid(left)
            _pin_grid(bottom)
            grid = 96 if self._grid_visible else False
            if left.grid != grid:
                left.setGrid(grid)
            if bottom.grid != grid:
                bottom.setGrid(grid)
            right = plot.getAxis("right")
            if right.grid is not False:
                right.setGrid(False)

    def _apply_y(self, visible: tuple[str, ...] | list[str], span) -> None:
        if self._y_mode == "manual" or not self._views:
            return
        now = time.monotonic()
        for key, view in zip(visible, self._views):
            chosen = None if span is None else span[1].get(key)
            if chosen is None or len(chosen) == 0:
                low, high = _meta(key)[6]
                view.setYRange(low, high, padding=0)
                continue
            low = float(np.min(chosen))
            high = float(np.max(chosen))
            pad = max(0.01, (high - low) * 0.08)
            if high == low:
                pad = max(abs(high) * 0.05, 0.01)
            want_lo, want_hi = low - pad, high + pad
            shown = self._y_limits.get(key)
            if shown is None:
                lo, hi, stamp = want_lo, want_hi, now
            else:
                lo, hi, stamp = shown
                if want_lo < lo:
                    lo = want_lo
                if want_hi > hi:
                    hi = want_hi
                if now - stamp >= 1.0:
                    lo += (want_lo - lo) * 0.35
                    hi += (want_hi - hi) * 0.35
                    stamp = now
            self._y_limits[key] = (lo, hi, stamp)
            current = view.viewRange()[1]
            if abs(current[0] - lo) > pad * 0.2 or abs(current[1] - hi) > pad * 0.2:
                view.setYRange(lo, hi, padding=0)

    def _move_curve(self, key: str, view: pg.ViewBox) -> None:
        curve = self.curves[key]
        current = curve.getViewBox()
        if current is view:
            return
        curve.setClipToView(False)
        if current is not None:
            current.removeItem(curve)
        view.addItem(curve)
        curve.setClipToView(True)

    def _sync_views(self) -> None:
        self._align_toolbar()
        if not self._plots or self._layout_mode != "overlay":
            return
        rect = self._plots[0].vb.sceneBoundingRect()
        for view in self._views[1:]:
            view.setGeometry(rect)
            view.linkedViewChanged(self._plots[0].vb, view.XAxis)

    def _latest_t(self) -> float:
        if self._view == "history":
            return 0.0 if len(self._hist_t) == 0 else float(self._hist_t[-1])
        return self._latest_live_t()

    def _latest_live_t(self) -> float:
        if self._count == 0:
            return 0.0
        return float(self._t[(self._head - 1) % _CAPACITY])

    def _active_count(self) -> int:
        return len(self._hist_t) if self._view == "history" else self._count

    def _active_rows(self):
        if self._view == "history":
            order = np.arange(len(self._hist_t))
            return self._hist_t, self._hist, self._hist_cc, self._hist_on, order
        return self._t, self._series, self._cc, self._on, self._order()

    def _order(self) -> np.ndarray:
        if self._count < _CAPACITY:
            return np.arange(self._count)
        return np.concatenate((np.arange(self._head, _CAPACITY), np.arange(self._head)))

    def _display_span(self, x0: float, x1: float) -> tuple[np.ndarray, dict[str, np.ndarray]] | None:
        if self._view == "history" or self._paused_until is None:
            return self._span(x0, x1)
        span = self._span(x0, min(x1, self._paused_until))
        if span is None:
            return None
        times, series = span
        end = np.searchsorted(times, self._paused_until, side="right")
        return (times[:end], {key: values[:end] for key, values in series.items()}) if end else None

    def _span(self, x0: float, x1: float) -> tuple[np.ndarray, dict[str, np.ndarray]] | None:
        if self._view == "history":
            if len(self._hist_t) == 0:
                return None
            left = max(0, int(np.searchsorted(self._hist_t, x0, side="left")) - 1)
            right = min(len(self._hist_t), int(np.searchsorted(self._hist_t, x1, side="right")) + 1)
            if left >= right:
                return None
            return self._hist_t[left:right], {key: values[left:right] for key, values in self._hist.items()}
        if self._count == 0:
            return None
        pieces_t = []
        pieces_y = {key: [] for key in self._series}
        segments = [(0, self._count)] if self._count < _CAPACITY else ((self._head, _CAPACITY), (0, self._head))
        for start, stop in segments:
            times = self._t[start:stop]
            if len(times) == 0:
                continue
            left = max(0, int(np.searchsorted(times, x0, side="left")) - 1)
            right = min(len(times), int(np.searchsorted(times, x1, side="right")) + 1)
            if left >= right:
                continue
            pieces_t.append(times[left:right])
            for key in self._series:
                pieces_y[key].append(self._series[key][start + left : start + right])
        if not pieces_t:
            return None
        times = pieces_t[0] if len(pieces_t) == 1 else np.concatenate(pieces_t)
        values = {
            key: (chunks[0] if len(chunks) == 1 else np.concatenate(chunks))
            for key, chunks in pieces_y.items()
            if chunks
        }
        return times, values

    def _clear_history(self) -> None:
        self._hist_t = np.empty(0, np.float64)
        self._hist = {key: np.empty(0, np.float32) for key in _STORED}
        self._hist_cc = np.empty(0, np.uint8)
        self._hist_on = np.empty(0, np.uint8)


def _pin_grid(axis) -> None:
    """网格刻度固定用浅色，避免横线跟着曲线的坐标轴颜色走。"""
    color = colors()["axis"]
    current = axis._tickPen
    if current is not None and current.color().name().lower() == color.lower():
        return
    axis.setTickPen(pg.mkPen(color))


def _interp_at(times, values, target: float) -> tuple[float, float] | None:
    """在曲线上取光标时刻的交点。横坐标用光标自己的时间，这样圆点落在竖线上。"""
    count = len(times)
    if count == 0:
        return None
    first = float(times[0])
    last = float(times[-1])
    if target < first or target > last:
        return None
    spot = int(np.searchsorted(times, target, side="right"))
    if spot <= 0:
        y = float(values[0])
        return (target, y) if math.isfinite(y) else None
    if spot >= count:
        y = float(values[-1])
        return (target, y) if math.isfinite(y) else None
    y0 = float(values[spot - 1])
    y1 = float(values[spot])
    if not math.isfinite(y0) or not math.isfinite(y1):
        return None
    t0 = float(times[spot - 1])
    t1 = float(times[spot])
    if t1 == t0:
        return target, y1
    frac = (target - t0) / (t1 - t0)
    return target, y0 + frac * (y1 - y0)


def _left_axis_width(axis: pg.AxisItem) -> float:
    if not axis.isVisible():
        return 0
    if isinstance(axis, QuantityAxis):
        return axis.required_width()
    width = axis.textWidth
    if axis.style["showValues"]:
        width += axis.style["tickTextOffset"][0]
    width += max(0, axis.style["tickLength"])
    if axis.label.isVisible():
        width += axis.label.boundingRect().height() * 0.8
    return width


_CURSOR_RED = "#E5484D"
_DELTA_TEXT = "#C47B00"


@lru_cache(maxsize=1)
def cursor_drag_pointer() -> QCursor:
    """A horizontal move pointer with the hotspot between two vertical bars."""
    pixmap = QPixmap(64, 64)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    for points in (((3, 16), (11, 16)), ((7, 12), (3, 16), (7, 20)),
                   ((21, 16), (29, 16)), ((25, 12), (29, 16), (25, 20)),
                   ((14, 8), (14, 24)), ((18, 8), (18, 24))):
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
    for color, width in (("#181818", 2.8), ("#F4F7FB", 1.1)):
        painter.setPen(QPen(QColor(color), width, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(path)
    painter.end()
    return QCursor(pixmap, 16, 16)


def _view_scene(host: pg.ViewBox, x: float, y: float) -> QPointF:
    return host.mapViewToScene(QPointF(x, y))


def _fit_right_axis(axis: pg.AxisItem) -> None:
    """右侧多轴时，把标题收在自己这根轴旁边，不要贴到更外面的轴上。"""
    if axis is None or not axis.isVisible() or axis.label is None:
        return
    axis._updateWidth()
    axis.resizeEvent()


def _place_label(anchor: QPointF, size: QSize, bounds: QRectF, occupied: list[QRectF]) -> QRectF:
    """在交点两侧选择不相交的位置，并把文字框收在绘图区内。"""
    width, height = size.width(), size.height()
    candidates = []
    for row in range(12):
        for dy in (-height - 5 - row * (height + 4), 5 + row * (height + 4)):
            for dx in (12, -width - 12):
                x = max(bounds.left(), min(anchor.x() + dx, bounds.right() - width))
                y = max(bounds.top(), min(anchor.y() + dy, bounds.bottom() - height))
                rect = QRectF(x, y, width, height)
                overlaps = sum(rect.intersected(other.adjusted(-3, -3, 3, 3)).width()
                               * rect.intersected(other.adjusted(-3, -3, 3, 3)).height()
                               for other in occupied if rect.intersects(other.adjusted(-3, -3, 3, 3)))
                if overlaps == 0:
                    return rect
                candidates.append((overlaps, rect))
    return min(candidates, key=lambda entry: entry[0])[1]


class DeltaSpan(pg.GraphicsObject):
    """两根光标之间的 Δt 和指向两侧的双向箭头。"""

    def __init__(self) -> None:
        super().__init__()
        self._text = ""
        self._width = 48.0
        self._font = QFont()
        self._font.setPixelSize(13)
        self._font.setBold(True)
        self._label_rect = QRectF(0, -38, 48, 18)
        self.setFlag(self.GraphicsItemFlag.ItemIgnoresTransformations, True)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setZValue(32)
        self.hide()

    def set_measure(self, width: float, text: str, bounds: QRectF | None = None) -> None:
        self.prepareGeometryChange()
        self._width = max(0.0, width)
        self._text = text
        text_width = max(48, QFontMetrics(self._font).horizontalAdvance(text) + 8)
        x = (self._width - text_width) / 2
        if bounds is not None:
            x = max(bounds.left() - self.pos().x(), min(x, bounds.right() - self.pos().x() - text_width))
        self._label_rect = QRectF(x, -38, text_width, 20)
        self.update()

    def boundingRect(self) -> QRectF:
        return QRectF(-8, -14, self._width + 16, 18).united(self._label_rect).adjusted(-2, -2, 2, 2)

    def paint(self, painter, *args) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setFont(self._font)
        painter.setPen(QColor(_DELTA_TEXT))
        painter.drawText(self._label_rect, int(Qt.AlignmentFlag.AlignCenter), self._text)
        y = -8.0
        painter.setPen(QPen(QColor(_DELTA_TEXT), 1.4))
        painter.drawLine(QPointF(0, y), QPointF(self._width, y))
        length = min(7, self._width / 3)
        for origin, direction in ((0.0, 1.0), (self._width, -1.0)):
            painter.drawLine(QPointF(origin, y), QPointF(origin + length * direction, y - 4))
            painter.drawLine(QPointF(origin, y), QPointF(origin + length * direction, y + 4))


class ValueDeltaSpan(pg.GraphicsObject):
    """用竖直双向箭头和水平引线标出两个真实交点的纵向差值。"""

    def __init__(self, color: str, symbol: str, subscript: str) -> None:
        super().__init__()
        self._color = QColor(color)
        self._symbol = symbol
        self._subscript = subscript
        self._font = QFont()
        self._font.setPixelSize(12)
        self._font.setBold(True)
        self._text = ""
        self._label_document = QTextDocument()
        self._label_document.setDocumentMargin(0)
        self._label_document.setDefaultFont(self._font)
        self._first = QPointF()
        self._second = QPointF()
        self._label_rect = QRectF()
        self._rect = QRectF()
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setZValue(34)
        self.hide()

    def set_measure(self, first: QPointF, second: QPointF, x: float, value: str,
                    bounds: QRectF, occupied: list[QRectF]) -> None:
        self.prepareGeometryChange()
        self.setPos(x, min(first.y(), second.y()))
        self._first = first - self.pos()
        self._second = second - self.pos()
        text = f"Δ{self._symbol}{self._subscript} = {value}"
        if text != self._text:
            self._text = text
            self._label_document.setHtml(
                f'<span style="color: {self._color.name()}">'
                f'Δ<i>{escape(self._symbol)}</i><sub>{escape(self._subscript)}</sub>'
                f' = {escape(value)}</span>'
            )
            self._label_document.adjustSize()
        text_size = self._label_document.size()
        size = QSize(math.ceil(text_size.width()) + 16, max(22, math.ceil(text_size.height()) + 4))
        middle = QPointF(x, (first.y() + second.y()) / 2)
        label = _place_label(middle, size, bounds, occupied)
        self._label_rect = label.translated(-self.pos())
        self._rect = QRectF(self._first, self._second).normalized().united(
            QRectF(0, -8, 1, abs(first.y() - second.y()) + 16)
        ).united(self._label_rect).adjusted(-3, -3, 3, 3)
        self.update()

    def label_scene_rect(self) -> QRectF:
        return self._label_rect.translated(self.pos())

    def boundingRect(self) -> QRectF:
        return self._rect

    def paint(self, painter, *args) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(self._color, 1, Qt.PenStyle.DashLine))
        for point in (self._first, self._second):
            painter.drawLine(point, QPointF(0, point.y()))
        top, bottom = sorted((self._first.y(), self._second.y()))
        painter.setPen(QPen(self._color, 1.4))
        painter.drawLine(QPointF(0, top), QPointF(0, bottom))
        length = min(7, (bottom - top) / 2)
        if length < 0.5:
            # 零差值仍指向同一高度，不伪造交点之间的距离。
            length = -6
        for y, direction in ((top, 1), (bottom, -1)):
            painter.drawLine(QPointF(0, y), QPointF(-4, y + direction * length))
            painter.drawLine(QPointF(0, y), QPointF(4, y + direction * length))
        painter.setBrush(QColor(colors()["plot_bg"]))
        painter.drawRoundedRect(self._label_rect, 4, 4)
        painter.save()
        text_size = self._label_document.size()
        painter.translate(self._label_rect.left() + (self._label_rect.width() - text_size.width()) / 2,
                          self._label_rect.top() + (self._label_rect.height() - text_size.height()) / 2)
        self._label_document.drawContents(painter)
        painter.restore()


class CursorGuide(pg.GraphicsObject):
    """One draggable red scene line, including the gaps between stacked plots."""

    sigPositionChanged = Signal(object)
    selected = Signal()
    drag_finished = Signal()

    def __init__(self, host: pg.ViewBox) -> None:
        super().__init__()
        self._host = host
        self._value = 0.0
        self._height = 0.0
        self._drag_offset = 0.0
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setAcceptHoverEvents(True)
        self.setCursor(cursor_drag_pointer())
        self.setZValue(25)
        self.hide()

    def value(self) -> float:
        return self._value

    def setValue(self, value: float) -> None:
        value = float(value)
        if self._value != value:
            self._value = value
            self.sigPositionChanged.emit(self)

    def set_scene_span(self, x: float, top: float, bottom: float) -> None:
        height = max(0.0, bottom - top)
        if height != self._height:
            self.prepareGeometryChange()
            self._height = height
        self.setPos(x, top)
        self.update()

    def boundingRect(self) -> QRectF:
        return QRectF(-8, -1, 16, self._height + 2)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        self._drag_offset = self.pos().x() - event.scenePos().x()
        self.selected.emit()
        event.accept()

    def _drag_to(self, point: QPointF) -> None:
        value = self._host.mapSceneToView(QPointF(point.x() + self._drag_offset, point.y())).x()
        low, high = self._host.viewRange()[0]
        self.setValue(max(0.0, low, min(value, high)))

    def mouseMoveEvent(self, event) -> None:
        self._drag_to(event.scenePos())
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_to(event.scenePos())
        self.drag_finished.emit()
        event.accept()

    def paint(self, painter, *args) -> None:
        painter.setPen(QPen(QColor(_CURSOR_RED), 1.2))
        painter.drawLine(QPointF(0, 0), QPointF(0, self._height))


class CursorBadge(pg.GraphicsObject):
    """光标顶端的五边形标号。尖角落在竖线顶点。"""

    selected = Signal()
    dragged = Signal(float)
    drag_finished = Signal()

    def __init__(self, text: str, color: str, host: pg.ViewBox) -> None:
        super().__init__()
        self._text = text
        self._color = QColor(color)
        self._host = host
        self._drag_offset = 0.0
        self.setFlag(self.GraphicsItemFlag.ItemIgnoresTransformations, True)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setCursor(cursor_drag_pointer())
        self.setToolTip(f"拖动 {text} 移动光标")
        self.setZValue(40)
        self.hide()

    def boundingRect(self) -> QRectF:
        return QRectF(-20, -34, 40, 36)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        self._drag_offset = self.pos().x() - event.scenePos().x()
        self.selected.emit()
        event.accept()

    def _drag_to(self, point: QPointF) -> None:
        position = self._host.mapSceneToView(QPointF(point.x() + self._drag_offset, point.y())).x()
        low, high = self._host.viewRange()[0]
        self.dragged.emit(max(0.0, low, min(position, high)))

    def mouseMoveEvent(self, event) -> None:
        self._drag_to(event.scenePos())
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_to(event.scenePos())
        self.drag_finished.emit()
        event.accept()

    def paint(self, painter, *args) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        path.moveTo(-16, -32)
        path.lineTo(16, -32)
        path.lineTo(16, -12)
        path.lineTo(0, 1)
        path.lineTo(-16, -12)
        path.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawPath(path)
        font = QFont()
        font.setPixelSize(12)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(QRectF(-16, -29, 32, 18), int(Qt.AlignmentFlag.AlignCenter), self._text)


class ValueTag(pg.GraphicsObject):
    """交点旁的圆角数值框，显示两位小数及单位。"""

    def __init__(self) -> None:
        super().__init__()
        self._text = ""
        self._color = QColor("#1AAE7A")
        self._font = QFont()
        self._font.setPixelSize(12)
        self._font.setBold(True)
        self._rect = QRectF(12, -24, 48, 20)
        self.setFlag(self.GraphicsItemFlag.ItemIgnoresTransformations, True)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setZValue(36)
        self.hide()

    def set_reading(self, text: str, color: str) -> None:
        self.prepareGeometryChange()
        self._text = text
        self._color = QColor(color)
        width = QFontMetrics(self._font).horizontalAdvance(text) + 16
        self._rect = QRectF(12, -24, max(48, width), 20)
        self.update()

    def set_offset(self, offset: QPointF) -> None:
        self.prepareGeometryChange()
        self._rect.moveTopLeft(offset + QPointF(2, 2))
        self.update()

    def boundingRect(self) -> QRectF:
        return self._rect.adjusted(-2, -2, 2, 2)

    def paint(self, painter, *args) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(self._color, 1.4))
        painter.setBrush(QColor(16, 22, 32, 220))
        painter.drawRoundedRect(self._rect, 5, 5)
        painter.setFont(self._font)
        painter.setPen(QColor("#F4F7FB"))
        painter.drawText(self._rect, int(Qt.AlignmentFlag.AlignCenter), self._text)


def _tool_group() -> QFrame:
    frame = QFrame()
    frame.setObjectName("plotToolSection")
    frame.setProperty("modernPanel", True)
    return frame


def _tool_label(text: str, icon: str) -> QWidget:
    host = QWidget()
    row = QHBoxLayout(host)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)
    row.addWidget(IconView(icon, 16, "text"))
    row.addWidget(QLabel(text))
    return host


def _tool(text: str, icon: str) -> QPushButton:
    button = ActionButton(text)
    button.setObjectName("tool")
    button_icon(button, icon)
    return button


def _meta(key: str) -> tuple:
    for item in CHANNELS:
        if item[0] == key:
            return item
    raise KeyError(key)


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def _csv_title(title: str, unit: str) -> str:
    return f"{title}（{unit}）"


def _csv_field_map(fieldnames) -> dict[str, str]:
    """列名对上数据键。带单位的「输出电压（V）」和旧文件里的「输出电压」都能认。"""
    mapped = {}
    for name in fieldnames:
        label = name.strip()
        bare = label.split("（", 1)[0] if label.endswith("）") and "（" in label else label
        mapped[bare] = name
    return mapped


def _read_csv(path: str):
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            return None
        fields = _csv_field_map(reader.fieldnames)
        if "时间" not in fields:
            return None
        columns = {key: [] for _title, key, _unit in _CSV_FIELDS if key != "t"}
        times = []
        modes = []
        outputs = []
        for row in reader:
            if len(times) >= _HISTORY_LIMIT:
                break
            try:
                moment = float(row[fields["时间"]])
            except (TypeError, ValueError):
                continue
            if not math.isfinite(moment):
                continue
            times.append(moment)
            for title, key, _unit in _CSV_FIELDS:
                if key == "t" or title not in fields:
                    continue
                try:
                    columns[key].append(float(row[fields[title]]))
                except (TypeError, ValueError):
                    columns[key].append(np.nan)
            mode = row.get(fields.get("模式", ""), "")
            output = row.get(fields.get("输出开关", ""), "")
            modes.append(1 if mode == "恒流" else 0)
            outputs.append(1 if output == "开" else 0)
    if len(times) < 2 or len(columns.get("voltage_v", [])) != len(times) or len(columns.get("current_a", [])) != len(times):
        return None
    order = np.argsort(np.asarray(times, np.float64))
    hist_t = np.asarray(times, np.float64)[order]
    hist = {}
    for key in _STORED:
        values = columns.get(key, [np.nan] * len(times))
        if len(values) != len(times):
            values = [np.nan] * len(times)
        hist[key] = np.asarray(values, np.float32)[order]
    return hist_t, hist, np.asarray(modes, np.uint8)[order], np.asarray(outputs, np.uint8)[order]
