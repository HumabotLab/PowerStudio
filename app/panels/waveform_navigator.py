"""底部波形总览和可拖动的时间选区。"""

from __future__ import annotations

import math

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QWidget

from app.icons import ActionButton, HelpIcon, button_icon, icon_color, lucide_icon
from app.theme import colors

MIN_TIME_SPAN = 0.2


def pan_range(start: float, width: float, bounds: tuple[float, float]) -> tuple[float, float]:
    first, last = bounds
    start = min(max(start, first), max(first, last - width))
    return start, start + width


class WaveformNavigator(QFrame):
    range_changed = Signal(float, float)
    return_requested = Signal()
    preview_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("waveformNavigator")
        self._toggle = ActionButton()
        self._toggle.setObjectName("navigatorToggle")
        self._toggle.setFixedWidth(38)
        self._toggle.setIconSize(QSize(26, 26))
        self._toggle.setCheckable(True)
        self._toggle.toggled.connect(self._set_expanded)
        self.track = WaveformTrack()
        self.track.range_changed.connect(self.range_changed)
        self.track.preview_resized.connect(self.schedule_preview)
        self._return = ActionButton("返回实时")
        self._return.setObjectName("navigatorReturn")
        self._return.clicked.connect(self.return_requested)
        self.help_icon = HelpIcon(
            "波形导航器",
            "拖动选区以平移主图\n拖动选区边缘以调整起止时间\n"
            "单击空白处跳转\n双击空白处显示全部记录",
        )

        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 10, 6)
        row.setSpacing(14)
        row.addWidget(self._toggle)
        row.addWidget(self.track, 1)
        row.addWidget(self.help_icon)
        row.addWidget(self._return)

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(200)
        self._preview_timer.timeout.connect(self.preview_requested)
        self._set_expanded(False)

    def _set_expanded(self, expanded: bool) -> None:
        self.track.expanded = expanded
        self.setFixedHeight(94 if expanded else 46)
        self._toggle.setFixedHeight(50 if expanded else 34)
        self._return.setFixedHeight(42 if expanded else 34)
        label = "折叠波形导航器" if expanded else "展开波形导航器"
        self._toggle.setToolTip(label)
        self._toggle.setAccessibleName(label)
        self.apply_theme()
        if expanded:
            self.preview_requested.emit()
        else:
            self._preview_timer.stop()

    def apply_theme(self) -> None:
        arrow = lucide_icon("chevron-down").pixmap(self._toggle.iconSize())
        if not self.track.expanded:
            arrow = arrow.transformed(QTransform().rotate(180))
        self._toggle.setIcon(QIcon(arrow))
        self._update_return_icon()
        self.track.update()

    def _update_return_icon(self) -> None:
        if not self._return.property("following"):
            button_icon(self._return, "activity", "green")
            return
        size = self._return.iconSize()
        dot = QPixmap(size * 2)
        dot.setDevicePixelRatio(2)
        dot.fill(Qt.GlobalColor.transparent)
        painter = QPainter(dot)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(icon_color("green")))
        painter.drawEllipse(QPointF(size.width() / 2, size.height() / 2), 4, 4)
        painter.end()
        icon = QIcon()
        icon.addPixmap(dot, QIcon.Mode.Disabled)
        self._return.setIcon(icon)

    def set_state(self, bounds: tuple[float, float] | None, can_return: bool, following: bool, offline=False) -> None:
        if self.track.set_bounds(bounds):
            self.schedule_preview()
        self._return.setEnabled(can_return)
        self._return.setText("跳至末尾" if offline else "实时跟随" if following else "返回实时")
        if self._return.property("following") != following:
            self._return.setProperty("following", following)
            self._update_return_icon()
            self._return.style().unpolish(self._return)
            self._return.style().polish(self._return)
            self._return.update()

    def reset_source(self) -> None:
        self.track.reset_source()
        self.schedule_preview()

    def set_view_range(self, start: float, end: float) -> None:
        self.track.set_view_range(start, end)

    def schedule_preview(self) -> None:
        if self.track.expanded and self.isVisible() and not self._preview_timer.isActive():
            self._preview_timer.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.schedule_preview()


class WaveformTrack(QWidget):
    range_changed = Signal(float, float)
    preview_resized = Signal()

    def __init__(self, minimum_span: float = MIN_TIME_SPAN) -> None:
        super().__init__()
        self._minimum_span = minimum_span
        self.expanded = False
        self._bounds: tuple[float, float] | None = None
        self._range = (0.0, 30.0)
        self._paths = []
        self._drag = None
        self._jump: float | None = None
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.timeout.connect(self._jump_to_time)
        self.setMouseTracking(True)
        self.setAccessibleName("波形导航器")

    def set_bounds(self, bounds: tuple[float, float] | None) -> bool:
        if self._bounds == bounds:
            return False
        self._bounds = bounds
        if bounds is None:
            self.reset_source()
        self.update()
        return True

    def reset_source(self) -> None:
        self._drag = None
        self._jump = None
        self._click_timer.stop()
        self._paths.clear()
        self.update()

    def set_view_range(self, start: float, end: float) -> None:
        if self._range != (start, end):
            self._range = start, end
            self.update()

    def set_curves(self, channels: list[tuple[str, np.ndarray, np.ndarray]]) -> None:
        self._paths = []
        if self._bounds is not None:
            for color, times, raw in channels:
                finite = np.isfinite(raw)
                if not finite.any():
                    continue
                low, high = float(raw[finite].min()), float(raw[finite].max())
                values = np.where(finite, raw, np.nan)
                if high > low:
                    y = 0.5 - 0.72 * ((values.astype(float) - low) / (high - low) - 0.5)
                else:
                    y = np.where(np.isfinite(values), 0.5, np.nan)
                self._paths.append((color, pg.functions.arrayToQPath(times, y, connect="finite")))
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.expanded and event.oldSize().width() != event.size().width():
            self.preview_resized.emit()

    def _rail(self) -> QRectF:
        return QRectF(8, 5 if self.expanded else (self.height() - 14) / 2,
                      max(1, self.width() - 16), max(14, self.height() - 27) if self.expanded else 14)

    def _selection(self, rail: QRectF) -> QRectF:
        first, last = self._bounds
        left, right = (min(last, max(first, moment)) for moment in self._range)
        center = rail.left() + ((left + right) / 2 - first) / (last - first) * rail.width()
        width = min(rail.width(), max(18.0, (right - left) / (last - first) * rail.width()))
        x = min(rail.right() - width, max(rail.left(), center - width / 2))
        return QRectF(x, rail.top(), width, rail.height())

    def paintEvent(self, event) -> None:
        palette = colors()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rail = self._rail()
        painter.setPen(QPen(QColor(palette["axis"]), 1) if self.expanded else Qt.PenStyle.NoPen)
        painter.setBrush(QColor(palette["plot_bg"] if self.expanded else palette["navigator_track"]))
        radius = 4 if self.expanded else rail.height() / 2
        painter.drawRoundedRect(rail, radius, radius)
        if self._bounds is None:
            return
        if self.expanded:
            self._paint_curves(painter, rail)
        selected = self._selection(rail)
        if not self.expanded:
            painter.setBrush(QColor(palette["navigator_selection"]))
            painter.drawRoundedRect(selected, radius, radius)
            return
        self._paint_expanded_selection(painter, selected, palette)
        self._paint_time_labels(painter, rail, QColor(palette["plot_fg"]))

    def _paint_expanded_selection(self, painter: QPainter, selected: QRectF, palette: dict) -> None:
        accent = QColor(icon_color("accent"))
        fill = QColor(accent)
        fill.setAlpha(56)
        painter.setPen(QPen(accent, 1))
        painter.setBrush(fill)
        painter.drawRoundedRect(selected, 4, 4)
        painter.setPen(QPen(QColor(palette["plot_fg"]), 1.5))
        painter.setBrush(QColor(palette["plot_bg"]))
        for x in (selected.left(), selected.right()):
            painter.drawRoundedRect(QRectF(x - 3, selected.center().y() - 10, 6, 20), 2, 2)

    def _paint_curves(self, painter: QPainter, rail: QRectF, stroke: float = 1) -> None:
        first, last = self._bounds
        painter.save()
        painter.setClipRect(rail.adjusted(1, 1, -1, -1), Qt.ClipOperation.IntersectClip)
        painter.translate(rail.left(), rail.top())
        painter.scale(rail.width() / (last - first), rail.height())
        painter.translate(-first, 0)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for color, path in self._paths:
            pen = QPen(QColor(color), stroke)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawPath(path)
        painter.restore()

    def _paint_time_labels(self, painter: QPainter, rail: QRectF, color: QColor,
                           tick_color: QColor | None = None) -> None:
        first, last = self._bounds
        divisions = max(1, min(5, int(rail.width() / 115)))
        scale, unit = (3600, "h") if last >= 86400 else (60, "min") if last >= 3600 else (1, "s")
        precision = max(0, min(4, math.ceil(-math.log10((last - first) / divisions / scale))))
        for index in range(divisions + 1):
            fraction = index / divisions
            tick_x = rail.left() + rail.width() * fraction
            if tick_color is not None:
                painter.setPen(tick_color)
                painter.drawLine(QPointF(tick_x, rail.bottom()), QPointF(tick_x, rail.bottom() + 6))
            label = f"{(first + (last - first) * fraction) / scale:.{precision}f} {unit}"
            width = painter.fontMetrics().horizontalAdvance(label)
            x = min(rail.right() - width, max(rail.left(), tick_x - width / 2))
            painter.setPen(color)
            painter.drawText(QPointF(x, rail.bottom() + (20 if tick_color is not None else 17)), label)

    def _hit(self, point: QPointF) -> str | None:
        rail = self._rail()
        if self._bounds is None or not rail.adjusted(-5, -5, 5, 5).contains(point):
            return None
        selected = self._selection(rail)
        if abs(point.x() - selected.left()) <= 6:
            return "left"
        if abs(point.x() - selected.right()) <= 6:
            return "right"
        return "body" if selected.left() < point.x() < selected.right() else "jump"

    def mousePressEvent(self, event) -> None:
        point = event.position()
        hit = self._hit(point)
        if event.button() != Qt.MouseButton.LeftButton or hit is None:
            event.ignore()
            return
        self._click_timer.stop()
        self._jump = None
        first, last = self._bounds
        rail = self._rail()
        seconds_per_pixel = (last - first) / rail.width()
        if hit == "jump":
            self._jump = first + (point.x() - rail.left()) * seconds_per_pixel
        else:
            left, right = self._range
            self._drag = hit, point.x(), seconds_per_pixel, left, right
            if hit == "body":
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag is None or self._bounds is None:
            self._update_cursor(event.position())
            return
        hit, start, scale, left, right = self._drag
        offset = (event.position().x() - start) * scale
        if not offset and self._range == (left, right):
            return
        first, last = self._bounds
        if hit == "body":
            low, high = pan_range(left + offset, right - left, self._bounds)
        elif hit == "left":
            high = max(first + self._minimum_span, right)
            low = max(first, min(max(first, left) + offset, last, high - self._minimum_span))
        else:
            low = min(left, last - self._minimum_span)
            high = min(last, max(min(last, right) + offset, first, low + self._minimum_span))
        self.range_changed.emit(low, high)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        self._drag = None
        if self._jump is not None:
            self._click_timer.start(QApplication.doubleClickInterval())
        self._update_cursor(event.position())
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        if (event.button() == Qt.MouseButton.LeftButton and self._bounds is not None
                and (self._jump is not None or self._hit(event.position()) == "jump")):
            self._click_timer.stop()
            self._jump = None
            self._drag = None
            self.range_changed.emit(*self._bounds)
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def _jump_to_time(self) -> None:
        if self._jump is not None and self._bounds is not None:
            width = self._range[1] - self._range[0]
            self.range_changed.emit(*pan_range(self._jump - width / 2, width, self._bounds))
        self._jump = None

    def _update_cursor(self, point: QPointF) -> None:
        hit = self._hit(point)
        if hit in ("left", "right"):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        elif hit == "body":
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif hit == "jump":
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()
