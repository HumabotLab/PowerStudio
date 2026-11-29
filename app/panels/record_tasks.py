"""Keep file operations and history queries outside the Qt event loop."""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QMessageBox, QProgressDialog, QWidget,
)

from app.curve_records import Cancelled, ColumnMappingRequired, US


class RecordTasks(QObject):
    def __init__(self, panel):
        super().__init__(panel)
        self._panel = panel
        self._files = ThreadPoolExecutor(max_workers=1, thread_name_prefix="curve-file")
        self._queries = ThreadPoolExecutor(max_workers=3, thread_name_prefix="curve-query")
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._poll)
        self._task = None
        self._latest = {}
        self._running = {}
        self._cache = OrderedDict()
        self._cache_dir = None
        self._import_cache = {}
        self._closing = False

    @property
    def busy(self):
        return self._task is not None or bool(self._running)

    def import_target(self, source: Path):
        if self._cache_dir is None:
            self._cache_dir = TemporaryDirectory(prefix="powerstudio-curves-")
        source = source.resolve()
        stat = source.stat()
        fingerprint = source, stat.st_size, stat.st_mtime_ns
        target = self._import_cache.get(fingerprint)
        if target is None:
            target = Path(self._cache_dir.name) / f"{len(self._import_cache)}.pslog"
            self._import_cache[fingerprint] = target
        return target

    def file_job(self, label, work, success, mapping=None):
        if self._closing:
            return
        if self._task is not None:
            self._panel.record_message.emit("已有曲线文件任务在运行，请等待或取消该任务。", "info")
            return
        cancel = Event()
        progress = [0]
        dialog = QProgressDialog(label, "取消", 0, 100, self._panel)
        dialog.setWindowTitle("曲线记录")
        dialog.setWindowModality(Qt.WindowModality.NonModal)
        dialog.setMinimumDuration(250)
        dialog.canceled.connect(cancel.set)
        future = self._files.submit(work, cancel, lambda value: progress.__setitem__(0, value))
        self._task = future, dialog, cancel, progress, success, mapping
        self._timer.start()

    def query(self, kind, key, work, success):
        if self._closing or (kind in self._latest and self._latest[kind][0] == key):
            return
        self._latest[kind] = key, work, success
        if key in self._cache:
            self._cache.move_to_end(key)
            success(self._cache[key])
        elif kind not in self._running:
            self._start_query(kind)

    def _start_query(self, kind):
        key, work, _callback = self._latest[kind]
        cancel = Event()
        self._running[kind] = key, self._queries.submit(work, cancel), cancel
        self._timer.start()

    def reset_queries(self):
        self._latest.clear()
        self._cache.clear()
        for _key, _future, cancel in self._running.values():
            cancel.set()

    def cancel_query(self, kind):
        self._latest.pop(kind, None)
        if kind in self._running:
            self._running[kind][2].set()

    def _poll(self):
        if self._task is not None:
            future, dialog, cancel, progress, success, mapping = self._task
            if future.done():
                self._task = None
                dialog.blockSignals(True)
                dialog.close()
                dialog.deleteLater()
                if not self._closing:
                    try:
                        result = future.result()
                    except Cancelled:
                        pass
                    except ColumnMappingRequired as exc:
                        if mapping is not None:
                            mapping(exc)
                    except Exception as exc:
                        QMessageBox.warning(self._panel, "曲线记录", str(exc))
                    else:
                        if not cancel.is_set():
                            success(result)
            elif not cancel.is_set():
                dialog.setValue(progress[0])
        for kind, (key, future, cancel) in list(self._running.items()):
            if not future.done():
                continue
            del self._running[kind]
            wanted = self._latest.get(kind)
            if wanted is None:
                continue
            if not cancel.is_set():
                try:
                    result = future.result()
                except Exception as exc:
                    if key == wanted[0]:
                        self._panel.record_message.emit(f"读取历史数据失败：{exc}", "error")
                else:
                    if len(self._cache) >= 12:
                        self._cache.popitem(last=False)
                    self._cache[key] = result
                    if key == wanted[0]:
                        wanted[2](result)
            if (cancel.is_set() or key != wanted[0]) and wanted[0] not in self._cache and kind in self._latest:
                self._start_query(kind)
        if not self.busy:
            self._timer.stop()

    def prepare_close(self):
        self._closing = True
        self.reset_queries()
        if self._task is not None:
            self._task[2].set()
        if self.busy:
            return False
        self._files.shutdown(wait=False, cancel_futures=True)
        self._queries.shutdown(wait=False, cancel_futures=True)
        if self._cache_dir is not None:
            self._cache_dir.cleanup()
            self._cache_dir = None
        return True


def choose_csv_mapping(parent, request: ColumnMappingRequired):
    dialog = QDialog(parent)
    dialog.setWindowTitle("确认 CSV 列与单位")
    layout = QFormLayout(dialog)
    fields = (
        ("时间", (("秒", US), ("毫秒", 1000), ("微秒", 1), ("ISO 8601（无时区按 UTC）", "iso"))),
        ("输出电压", (("V", 1), ("mV", .001))),
        ("输出电流", (("A", 1), ("mA", .001))),
        ("输出功率", (("W", 1), ("mW", .001))),
        ("输入电压", (("V", 1), ("mV", .001))),
        ("温度", (("℃", 1),)),
        ("模式", ()),
        ("输出开关", ()),
    )
    controls = []
    for index, (title, units) in enumerate(fields):
        row = QWidget()
        bar = QHBoxLayout(row)
        bar.setContentsMargins(0, 0, 0, 0)
        column = QComboBox()
        column.addItem("请选择" if index == 0 else "不导入", None)
        for header in request.headers:
            column.addItem(header, header)
        unit = QComboBox()
        for text, value in units:
            unit.addItem(text, value)
        if index in request.suggestions:
            header, scale = request.suggestions[index]
            column.setCurrentIndex(column.findData(header))
            unit.setCurrentIndex(max(0, unit.findData(scale)))
        bar.addWidget(column, 1)
        if units:
            bar.addWidget(unit)
        controls.append((column, unit))
        layout.addRow(title, row)
    decimal_comma = QCheckBox("数字使用逗号作小数点")
    layout.addRow(decimal_comma)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.rejected.connect(dialog.reject)

    def accept():
        columns = [column.currentData() for column, _unit in controls]
        chosen = [value for value in columns if value is not None]
        if columns[0] is None or not any(columns[1:5]) or len(chosen) != len(set(chosen)):
            QMessageBox.warning(dialog, "确认列", "请选择时间和至少一个曲线通道，且每一列只能映射一次。")
            return
        dialog.accept()

    buttons.accepted.connect(accept)
    layout.addRow(buttons)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return ({i: (column.currentData(), unit.currentData() or 1)
             for i, (column, unit) in enumerate(controls) if column.currentData() is not None},
            decimal_comma.isChecked())
