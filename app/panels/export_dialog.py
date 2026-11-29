"""Shared CSV/PSLOG range selection with a draggable waveform preview."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, QStandardPaths, Qt
from PySide6.QtGui import QColor, QPainter, QValidator
from PySide6.QtWidgets import (
    QAbstractSpinBox, QDialog, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QRadioButton, QSizeGrip, QStackedLayout, QStyle, QStyleOption, QStyleOptionButton, QStyleOptionSpinBox,
    QVBoxLayout, QWidget,
)

from app.curve_records import US
from app.file_outputs import dated_name
from app.icons import FilledCheckBox, IconView, LucideComboBox, button_icon, lucide_icon, paint_icon
from app.panels.waveform_navigator import WaveformTrack
from app.theme import colors

_MILLISECOND_US = US // 1000
_TIME = re.compile(r"(?:(\d+):([0-5]\d):)?(\d+)(?:\.(\d{1,3}))?")
_FORMATS = {".csv": "CSV 表格", ".pslog": "PowerStudio 记录"}


def export_label(text, name):
    label = QLabel(text)
    label.setObjectName(name)
    return label


def export_divider(vertical=False):
    line = QFrame()
    line.setObjectName("exportDivider")
    if vertical:
        line.setFixedWidth(1)
    else:
        line.setFixedHeight(1)
    return line


class ExportTitleBar(QFrame):
    def mousePressEvent(self, event):
        handle = self.window().windowHandle()
        if event.button() == Qt.MouseButton.LeftButton and handle is not None and handle.startSystemMove():
            event.accept()
        else:
            super().mousePressEvent(event)


def _indicator_rect(widget, element):
    option = QStyleOptionButton()
    widget.initStyleOption(option)
    return QRectF(widget.style().subElementRect(element, option, widget))


class ExportRadioButton(QRadioButton):
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isChecked():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(Qt.GlobalColor.white)
            rect = _indicator_rect(self, QStyle.SubElement.SE_RadioButtonIndicator)
            painter.drawEllipse(rect.center(), 3, 3)
            painter.end()


class ExportWaveformTrack(WaveformTrack):
    def __init__(self):
        super().__init__(minimum_span=0)
        self.expanded = True
        self.setMinimumHeight(66)
        self.setAccessibleName("时间轴范围预览")

    def _rail(self):
        return QRectF(8, 1, max(1, self.width() - 16), max(14, self.height() - 24))

    def paintEvent(self, event):
        if self._bounds is None:
            return
        palette = colors()
        axis = QColor(palette["export_axis"])
        rail = self._rail()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._paint_curves(painter, rail.adjusted(0, 5, 0, -5), 1.35)
        painter.setPen(axis)
        painter.drawLine(rail.bottomLeft(), rail.bottomRight())
        self._paint_time_labels(painter, rail, QColor(palette["plot_fg"]), axis)
        self._paint_expanded_selection(painter, self._selection(rail), palette)
        painter.end()


def format_time(stamp: int) -> str:
    milliseconds = (stamp + _MILLISECOND_US // 2) // _MILLISECOND_US
    seconds, fraction = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{fraction:03d}"


def parse_time(value: str) -> int | None:
    match = _TIME.fullmatch(value.strip())
    if match is None:
        return None
    hours, minutes, seconds, fraction = match.groups()
    if hours is not None and (len(seconds) != 2 or int(seconds) > 59):
        return None
    try:
        stamp = ((int(hours or 0) * 60 + int(minutes or 0)) * 60 + int(seconds)) * US
    except ValueError:
        return None
    return stamp + int((fraction or "").ljust(3, "0")) * _MILLISECOND_US


class TimeInput(QAbstractSpinBox):
    def __init__(self, bounds, name):
        super().__init__()
        self.setFixedHeight(25)
        self._bounds = bounds
        self.setAccessibleName(name)
        self.lineEdit().setPlaceholderText("时:分:秒.毫秒")
        self.editingFinished.connect(self._normalize_text)

    def value(self):
        return parse_time(self.lineEdit().text())

    def set_value(self, stamp):
        self.lineEdit().setText(format_time(stamp))

    def _normalize_text(self):
        stamp = self.value()
        if stamp is not None:
            self.set_value(stamp)

    def validate(self, text, pos):
        if len(text.strip().partition(".")[2]) > 3:
            return QValidator.State.Invalid, text, pos
        state = QValidator.State.Acceptable if parse_time(text) is not None else QValidator.State.Intermediate
        return state, text, pos

    def stepBy(self, steps):
        low, high = self._bounds
        stamp = self.value()
        self.set_value(max(low, min(high, (low if stamp is None else stamp) + steps * _MILLISECOND_US)))

    def stepEnabled(self):
        low, high = self._bounds
        stamp = self.value()
        flags = self.StepEnabledFlag.StepNone
        if stamp is None or stamp < high:
            flags |= self.StepEnabledFlag.StepUpEnabled
        if stamp is None or stamp > low:
            flags |= self.StepEnabledFlag.StepDownEnabled
        return flags

    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionSpinBox()
        self.initStyleOption(option)
        painter = QPainter(self)
        style = self.style()
        flags = self.stepEnabled()
        for subcontrol, direction, rotation in (
            (QStyle.SubControl.SC_SpinBoxUp, self.StepEnabledFlag.StepUpEnabled, 180),
            (QStyle.SubControl.SC_SpinBoxDown, self.StepEnabledFlag.StepDownEnabled, 0),
        ):
            rect = style.subControlRect(QStyle.ComplexControl.CC_SpinBox, option, subcontrol, self)
            if not rect.isEmpty():
                painter.save()
                painter.translate(QRectF(rect).center())
                painter.rotate(rotation)
                size = min(14, rect.width(), rect.height()) / 2
                paint_icon(painter, "chevron-down", QRectF(-size, -size, size * 2, size * 2),
                           "text" if self.isEnabled() and direction & flags else "muted")
                painter.restore()
        painter.end()


@dataclass(frozen=True)
class ExportChoice:
    path: Path
    bounds_us: tuple[int, int] | None
    channels: tuple[str, ...]


class ExportDialog(QDialog):
    def __init__(self, parent, bounds_us, viewport_us, count, channels, suffix, count_in_range=None):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("exportDialog")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("导出数据")
        self.setWindowIcon(lucide_icon("download"))
        self.resize(820, 530)
        self._bounds = bounds_us
        first, last = bounds_us
        # Include the edge samples even when their timestamps fall between milliseconds.
        self._custom_bounds = (first - first % _MILLISECOND_US, last + (-last) % _MILLISECOND_US)
        self._count = count
        self._count_in_range = count_in_range
        self._syncing = False
        self._curves = {}
        self.choice: ExportChoice | None = None

        dialog_layout = QVBoxLayout(self)
        dialog_layout.setContentsMargins(1, 1, 1, 1)
        dialog_layout.setSpacing(0)
        dialog_layout.addWidget(self._build_header())
        body = QWidget()
        dialog_layout.addWidget(body, 1)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(14, 14, 14, 16)
        layout.setSpacing(11)
        layout.addLayout(self._build_path(suffix))

        middle = QHBoxLayout()
        middle.setSpacing(18)
        middle.addLayout(self._build_range(viewport_us, suffix), 2)
        middle.addWidget(export_divider(vertical=True))
        middle.addLayout(self._build_channels(channels), 1)
        layout.addLayout(middle)
        layout.addLayout(self._build_preview(), 1)
        layout.addWidget(self._build_summary())
        dialog_layout.addWidget(self._build_footer())

        self.custom.toggled.connect(self._update_selection)
        self.path.textChanged.connect(self._update_selection)
        self.format.currentIndexChanged.connect(self._format_changed)
        self._update_selection()

    def paintEvent(self, event):
        # A translucent top-level window needs to paint its styled background explicitly.
        option = QStyleOption()
        option.initFrom(self)
        painter = QPainter(self)
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, option, painter, self)
        painter.end()

    def _build_header(self):
        title_bar = ExportTitleBar()
        title_bar.setObjectName("exportHeader")
        title_bar.setFixedHeight(36)
        title = QHBoxLayout(title_bar)
        title.setContentsMargins(13, 0, 7, 0)
        title.setSpacing(8)
        title.addWidget(IconView("download", 21, "text"))
        title.addWidget(export_label(self.windowTitle(), "exportTitle"), 1)
        close = QPushButton()
        close.setObjectName("exportClose")
        close.setFixedSize(28, 28)
        close.setAutoDefault(False)
        close.setAccessibleName("关闭")
        button_icon(close, "x", size=19)
        close.clicked.connect(self.reject)
        title.addWidget(close)
        return title_bar

    def _build_path(self, suffix):
        row = QHBoxLayout()
        row.setSpacing(9)
        path_label = export_label("保存路径", "exportFieldLabel")
        row.addWidget(path_label)
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        directory = Path(folder) if folder and Path(folder).is_dir() else Path.home()
        self.path = QLineEdit(str(directory / dated_name(suffix)))
        self.path.setObjectName("exportPath")
        self.path.setAccessibleName("保存路径")
        self.path.setFixedHeight(30)
        folder_action = self.path.addAction(lucide_icon("folder-open"), QLineEdit.ActionPosition.LeadingPosition)
        folder_action.setToolTip("浏览保存路径")
        folder_action.triggered.connect(self._choose_path)
        path_label.setBuddy(self.path)
        row.addWidget(self.path, 1)
        browse = QPushButton()
        browse.setObjectName("exportBrowse")
        browse.setFixedSize(48, 30)
        browse.setAutoDefault(False)
        browse.setAccessibleName("浏览保存路径")
        browse.setToolTip("浏览保存路径")
        button_icon(browse, "folder", size=18)
        browse.clicked.connect(self._choose_path)
        row.addWidget(browse)
        return row

    def _build_range(self, viewport_us, suffix):
        form = QGridLayout()
        form.setHorizontalSpacing(9)
        form.setVerticalSpacing(12)
        form.setColumnStretch(1, 1)
        format_label = export_label("文件格式", "exportFieldLabel")
        form.addWidget(format_label, 0, 0)
        self.format = LucideComboBox()
        self.format.setObjectName("exportFormat")
        self.format.setFixedHeight(30)
        self.format.setIconSize(QSize(17, 17))
        self.format.setAccessibleName("文件格式")
        format_label.setBuddy(self.format)
        file_icon = lucide_icon("file")
        self.format.addItem(file_icon, "CSV（原始采样）", ".csv")
        self.format.addItem(file_icon, "PSLOG（PowerStudio 记录文件）", ".pslog")
        self.format.setCurrentIndex(self.format.findData(suffix))
        form.addWidget(self.format, 0, 1)
        time_label = export_label("时间范围", "exportFieldLabel")
        time_label.setFixedHeight(24)
        form.addWidget(time_label, 1, 0, Qt.AlignmentFlag.AlignTop)

        period = QFrame()
        period.setObjectName("exportCard")
        time_form = QGridLayout(period)
        time_form.setContentsMargins(12, 8, 12, 10)
        time_form.setHorizontalSpacing(10)
        time_form.setVerticalSpacing(4)
        time_form.setColumnMinimumWidth(0, 20)
        time_form.setColumnStretch(3, 1)
        form.addWidget(period, 1, 1)
        self.all_data = ExportRadioButton("全部数据")
        self.all_data.setChecked(True)
        self.custom = ExportRadioButton("自定义时间段")
        first, last = self._bounds
        self.custom.setEnabled(first < last)
        time_form.addWidget(self.all_data, 0, 0, 1, 4)
        extent = f"{first / US:.3f} s  –  {last / US:.3f} s  （时长 {(last - first) / US:.3f} s）"
        time_form.addWidget(export_label(extent, "exportMuted"), 1, 1, 1, 3)
        time_form.addWidget(export_divider(), 2, 0, 1, 4)
        time_form.addWidget(self.custom, 3, 0, 1, 4)
        self.start = TimeInput(self._custom_bounds, "起始时间")
        self.end = TimeInput(self._custom_bounds, "结束时间")
        self._set_range(*viewport_us)
        self.start_seconds = export_label("", "exportMuted")
        self.end_seconds = export_label("", "exportMuted")
        for row, edit, seconds in ((4, self.start, self.start_seconds), (5, self.end, self.end_seconds)):
            caption = QLabel(edit.accessibleName())
            caption.setBuddy(edit)
            time_form.addWidget(caption, row, 1)
            time_form.addWidget(edit, row, 2)
            time_form.addWidget(seconds, row, 3)
            edit.lineEdit().textChanged.connect(self._update_selection)
        return form

    def _build_channels(self, channels):
        layout = QVBoxLayout()
        layout.setSpacing(6)
        heading = export_label("通道选择", "exportHeading")
        heading.setFixedHeight(27)
        layout.addWidget(heading)
        card = QFrame()
        card.setObjectName("exportCard")
        channel_layout = QVBoxLayout(card)
        channel_layout.setContentsMargins(13, 4, 13, 4)
        channel_layout.setSpacing(0)
        self.checks = {}
        for key, label, color in channels:
            if self.checks:
                channel_layout.addWidget(export_divider())
            check = FilledCheckBox(label)
            check.setChecked(True)
            check.setMinimumHeight(32)
            swatch = QWidget()
            swatch.setFixedSize(29, 3)
            swatch.setStyleSheet(f"background: {color}; border-radius: 1.5px;")
            row = QHBoxLayout()
            row.addWidget(check, 1)
            row.addWidget(swatch)
            channel_layout.addLayout(row)
            self.checks[key] = check, color
            check.toggled.connect(self._update_channels)
        layout.addWidget(card)
        layout.addStretch()
        return layout

    def _build_preview(self):
        section = QVBoxLayout()
        section.setSpacing(8)
        section.addWidget(export_label("时间轴范围预览", "exportHeading"))
        card = QFrame()
        card.setObjectName("exportCard")
        preview_layout = QVBoxLayout(card)
        preview_layout.setContentsMargins(10, 9, 10, 7)
        section.addWidget(card, 1)
        self.preview = ExportWaveformTrack()
        first, last = self._bounds
        self.preview.setEnabled(first < last)
        self.preview.set_bounds((first / US, max(first + 1, last) / US))
        self.preview.range_changed.connect(self._drag_range)
        preview_layout.addWidget(self.preview)
        return section

    def _build_summary(self):
        card = QFrame()
        card.setObjectName("exportSummary")
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(13, 7, 13, 7)
        card_layout.setSpacing(10)
        card_layout.addWidget(IconView("chart-column", 18, "text"))
        self._summary_stack = QStackedLayout()
        details = QWidget()
        row = QHBoxLayout(details)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self._summary_fields = [QLabel() for _ in range(4)]
        for index, label in enumerate(self._summary_fields):
            if index:
                line = export_divider(vertical=True)
                line.setFixedHeight(16)
                row.addWidget(line, 0, Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(label)
        self._summary_stack.addWidget(details)
        self.summary = export_label("", "exportValidation")
        self.summary.setWordWrap(True)
        self._summary_stack.addWidget(self.summary)
        card_layout.addLayout(self._summary_stack, 1)
        return card

    def _build_footer(self):
        footer = QFrame()
        footer.setObjectName("exportFooter")
        layout = QGridLayout(footer)
        layout.setContentsMargins(4, 4, 4, 4)
        row = QHBoxLayout()
        row.setContentsMargins(10, 8, 10, 8)
        row.setSpacing(14)
        row.addStretch()
        cancel = QPushButton("取消")
        cancel.setObjectName("exportCancel")
        cancel.setFixedSize(91, 34)
        cancel.setAutoDefault(False)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.export_button = QPushButton("导出")
        self.export_button.setObjectName("exportApply")
        self.export_button.setFixedSize(102, 34)
        self.export_button.setDefault(True)
        button_icon(self.export_button, "download", "white", 19)
        self.export_button.clicked.connect(self.accept)
        row.addWidget(self.export_button)
        layout.addLayout(row, 0, 0)
        grip = QSizeGrip(footer)
        grip.setFixedSize(12, 12)
        layout.addWidget(grip, 0, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        return footer

    def _set_range(self, low, high):
        first, last = self._bounds
        begin, end = self._custom_bounds
        for editor, stamp in ((self.start, low), (self.end, high)):
            if first == last:
                stamp = first
            elif stamp <= first:
                stamp = begin
            elif stamp >= last:
                stamp = end
            editor.set_value(stamp)

    def _drag_range(self, start, end):
        self._syncing = True
        self.custom.setChecked(True)
        self._set_range(round(start * US), round(end * US))
        self._syncing = False
        self._update_selection()

    def _selected_range(self):
        return (self.start.value(), self.end.value()) if self.custom.isChecked() else self._bounds

    def _selected_channels(self):
        return tuple(key for key, (widget, _color) in self.checks.items() if widget.isChecked())

    def _update_selection(self, *_):
        if self._syncing:
            return
        self.start.setEnabled(self.custom.isChecked())
        self.end.setEnabled(self.custom.isChecked())
        for editor, label in ((self.start, self.start_seconds), (self.end, self.end_seconds)):
            value = editor.value()
            label.setText(f"({value / US:.3f} s)" if value is not None else "")
        first, last = self._bounds
        earliest, latest = self._custom_bounds if self.custom.isChecked() else self._bounds
        low, high = self._selected_range()
        self.export_button.setEnabled(False)
        if low is None or high is None or not earliest <= low <= high <= latest:
            self._set_validation("请输入记录范围内的起止时间，结束时间须大于或等于起始时间。")
            return
        self.preview.set_view_range(low / US, high / US)
        if high < first or low > last:
            self._set_validation("所选时间段内没有采样。")
            return
        rate = (self._count - 1) * US / (last - first) if last != first else 0
        if low <= first and high >= last:
            count_text = f"数据量：{self._count:,} 点 / 通道"
        elif self._count_in_range is not None:
            count = self._count_in_range(low, high)
            if not count:
                self._set_validation("所选时间段内没有采样。")
                return
            count_text = f"数据量：{count:,} 点 / 通道"
        else:
            count_text = f"预计数据量：{max(1, round((high - low) * rate / US) + 1):,} 点 / 通道"
        if not self._selected_channels():
            self._set_validation("请至少选择一个通道。")
            return
        rate_text = f"约 {rate:.2f}".rstrip("0").rstrip(".") + " Hz" if rate else "—"
        fields = (f"导出区间：{format_time(low)}  –  {format_time(high)}",
                  f"时长：{(high - low) / US:.3f} s", f"采样率：{rate_text}", count_text)
        for label, text in zip(self._summary_fields, fields):
            label.setText(text)
        self._summary_stack.setCurrentIndex(0)
        self.export_button.setEnabled(bool(self.path.text().strip()))

    def _set_validation(self, message):
        self.summary.setText(message)
        self._summary_stack.setCurrentWidget(self.summary)

    def set_preview(self, curves):
        self._curves = curves
        self._update_channels()

    def _update_channels(self, *_):
        self.preview.set_curves([(self.checks[key][1], *self._curves[key])
                                 for key in self._selected_channels() if key in self._curves])
        self._update_selection()

    def _path_with_format(self):
        suffix = self.format.currentData()
        path = Path(self.path.text().strip())
        if path.suffix.lower() in _FORMATS:
            return path.with_suffix(suffix)
        return path.with_name(path.name + suffix)

    def _format_changed(self, *_):
        if Path(self.path.text().strip()).name:
            self.path.setText(str(self._path_with_format()))

    def _choose_path(self):
        suffix = self.format.currentData()
        path = str(self._path_with_format()) if Path(self.path.text().strip()).name else dated_name(suffix)
        selected, _ = QFileDialog.getSaveFileName(
            self, "选择保存路径", path, f"{_FORMATS[suffix]} (*{suffix})", "",
            QFileDialog.Option.DontConfirmOverwrite,
        )
        if selected:
            self.path.setText(selected)
            self._format_changed()

    def accept(self):
        if not self.export_button.isEnabled():
            return
        path = Path(self.path.text().strip())
        if not path.name or path.name in (".", "..") or path.is_dir() or not path.parent.is_dir():
            QMessageBox.warning(self, "导出数据", "请选择存在的目录，并输入文件名。")
            return
        bounds = None
        if self.custom.isChecked():
            low, high = self._selected_range()
            first, last = self._bounds
            bounds = max(first, low), min(last, high)
        self.choice = ExportChoice(self._path_with_format(), bounds, self._selected_channels())
        super().accept()
