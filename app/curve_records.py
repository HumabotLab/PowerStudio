"""SQLite curve records, raw CSV exchange and time-bucket queries."""

from __future__ import annotations

import csv
import io
import json
import math
import os
import sqlite3
import time
from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread

import numpy as np

from app.file_outputs import candidates, publish_output, temporary_output

US = 1_000_000
FEEDBACK_STALE_S = 1.0
_DEVICE_GAP_US = round(FEEDBACK_STALE_S * US)
CHANNEL_KEYS = ("voltage_v", "current_a", "power_w", "input_voltage_v", "temperature_c")
CURVE_KEYS = CHANNEL_KEYS[:-1]
RAW_COLUMNS = "timestamp_us, voltage_v, current_a, power_w, input_voltage_v, temperature_c, mode, output"
_PLOT_COLUMNS = "timestamp_us, voltage_v, current_a, power_w, input_voltage_v, gap_before"
CSV_HEADERS = ("timestamp_us", "voltage_out_V", "current_out_A", "power_out_W", "voltage_in_V",
               "temperature_C", "mode", "output")
_BLOCK = 8192
_STEP = 8
_FORMAT_VERSION = 1
_APPLICATION_ID = 0x50534C47
_POINT = np.dtype([("t", "<i8"), ("v", "<f8")])
_PLOT_ROW = np.dtype([("t", "<i8"), *((key, "<f8") for key in CHANNEL_KEYS[:-1]), ("gap", "?")])
_MAX_TIME = 2**63 - 1


@dataclass(frozen=True)
class RecordInfo:
    path: Path
    count: int
    first: int
    last: int
    gap_us: int
    base: int
    levels: int
    complete: bool
    last_sample_id: int = 2**63 - 1

    @property
    def bounds(self) -> tuple[float, float]:
        return self.first / US, self.last / US


@dataclass
class PlotData:
    curves: dict[str, tuple[np.ndarray, np.ndarray]]
    extrema: dict[str, tuple[float, float]]


class LodCache:
    """Cache indexed blocks around the viewport for adjacent pans and zooms."""

    def __init__(self):
        self._blocks = OrderedDict()
        self._lock = Lock()

    def rows(self, db, level, channel, first, last):
        size = 128
        sql = ("SELECT bucket,points FROM lod_buckets WHERE level=? AND channel=? AND bucket BETWEEN ? AND ? "
               "ORDER BY bucket")
        for block in range(first // size, last // size + 1):
            key = level, channel, block
            with self._lock:
                rows = self._blocks.get(key)
                if rows is not None:
                    self._blocks.move_to_end(key)
            if rows is None:
                low = block * size
                rows = db.execute(sql, (level, channel, low, low + size - 1)).fetchall()
                with self._lock:
                    self._blocks[key] = rows
                    if len(self._blocks) > 128:
                        self._blocks.popitem(last=False)
            for bucket, blob in rows:
                if first <= bucket <= last:
                    yield np.frombuffer(blob, dtype=_POINT)


class Cancelled(Exception):
    pass


class ColumnMappingRequired(ValueError):
    def __init__(self, headers, suggestions):
        super().__init__("请确认 CSV 的列名和单位。")
        self.headers = headers
        self.suggestions = suggestions


def _check(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def _number(value):
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def sample_values(sample) -> tuple:
    return tuple(_number(getattr(sample, key)) for key in CHANNEL_KEYS) + (
        int(sample.constant_current), int(sample.output_on),
    )


def _mode_events(timestamp, mode_and_output, previous):
    return [(timestamp, kind, str(value))
            for kind, value, old in zip(("mode", "output"), mode_and_output, previous)
            if value is not None and value != old]


def _metadata(db, values) -> None:
    db.executemany("INSERT OR REPLACE INTO metadata VALUES (?, ?)",
                   ((key, json.dumps(value, ensure_ascii=False)) for key, value in values.items()))


def _create(db, metadata) -> None:
    db.executescript(f"""
        PRAGMA application_id = {_APPLICATION_ID};
        PRAGMA user_version = {_FORMAT_VERSION};
        CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
        CREATE TABLE samples (
            sample_id INTEGER PRIMARY KEY, timestamp_us INTEGER NOT NULL, voltage_v REAL,
            current_a REAL, power_w REAL, input_voltage_v REAL, temperature_c REAL, mode INTEGER, output INTEGER,
            gap_before INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX sample_time ON samples(timestamp_us, sample_id);
        CREATE TABLE events (event_id INTEGER PRIMARY KEY, timestamp_us INTEGER NOT NULL, kind TEXT NOT NULL, value TEXT);
        CREATE TABLE lod_buckets (
            level INTEGER, channel INTEGER, bucket INTEGER, points BLOB NOT NULL,
            PRIMARY KEY (level, channel, bucket)
        ) WITHOUT ROWID;
    """)
    _metadata(db, {"complete": False, "format_version": _FORMAT_VERSION,
                   "units": dict(zip(CHANNEL_KEYS, ("V", "A", "W", "V", "°C"))), **metadata})
    db.commit()


def _read(path: Path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def _bounds(db) -> tuple[int, int]:
    first = db.execute("SELECT timestamp_us FROM samples ORDER BY timestamp_us, sample_id LIMIT 1").fetchone()
    last = db.execute("SELECT timestamp_us FROM samples ORDER BY timestamp_us DESC, sample_id DESC LIMIT 1").fetchone()
    if first is None or last is None:
        raise ValueError("记录文件中没有采样数据。")
    return int(first[0]), int(last[0])


def open_record(path: Path, cancel=None) -> RecordInfo:
    path = Path(path)
    with _read(path) as db:
        if cancel is not None:
            db.set_progress_handler(cancel.is_set, 10000)
        db.execute("BEGIN")
        if db.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID:
            raise ValueError("文件不是 PowerStudio 曲线记录。")
        if db.execute("PRAGMA user_version").fetchone()[0] != _FORMAT_VERSION:
            raise ValueError("此版本的 PowerStudio 无法读取该记录格式。")
        metadata = {key: json.loads(value) for key, value in db.execute("SELECT key, value FROM metadata")}
        first, last = _bounds(db)
        _check(cancel)
        count = metadata.get("count")
        complete = bool(metadata.get("complete"))
        if count is None or not complete:
            try:
                count = db.execute("SELECT count(*) FROM samples").fetchone()[0]
            except sqlite3.OperationalError:
                _check(cancel)
                raise
        last_sample_id = db.execute("SELECT max(sample_id) FROM samples").fetchone()[0]
        gap = metadata.get("gap_us", US)
        levels = metadata.get("lod_levels", 0)
        if metadata.get("sample_hz") and gap < _DEVICE_GAP_US:
            # Older device indexes already contain breaks from the shorter threshold.
            gap, levels = _DEVICE_GAP_US, 0
        return RecordInfo(path, count, first, last, gap,
                          metadata.get("lod_base", US), levels, complete, last_sample_id)


def _points(times, values):
    points = np.empty(len(times), dtype=_POINT)
    points["t"] = times
    points["v"] = values
    return points


def _gaps(points, gap_us: int, explicit=None):
    if not len(points):
        return points
    splits = np.zeros(len(points), dtype=bool) if explicit is None else explicit.copy()
    if gap_us:
        splits[1:] |= np.diff(points["t"]) > gap_us
    indices = np.flatnonzero(splits)
    if not len(indices):
        return points
    return np.insert(points, indices, _points(points["t"][indices], np.full(len(indices), np.nan)))


def _m4(points):
    """Keep real extrema in order and a break wherever the original line was discontinuous."""
    values = points["v"]
    valid = np.flatnonzero(np.isfinite(values))
    if not len(valid):
        return points[:1]
    selected = sorted({valid[0], valid[-1], valid[np.argmin(values[valid])], valid[np.argmax(values[valid])]})
    missing = np.flatnonzero(~np.isfinite(values))
    if not len(missing):
        return points[selected]
    splits = np.searchsorted(missing, selected)
    indices = []
    previous = 0
    for index, split in zip(selected, splits):
        if split > previous:
            indices.append(missing[split - 1])
        indices.append(index)
        previous = split
    if previous < len(missing):
        indices.append(missing[-1])
    return points[indices]


def _reduce(points, width):
    if not len(points):
        return points
    values = points["v"]
    if not np.isfinite(values).all():
        return _join([_m4(group) for _bucket, group in _buckets(points, width)])
    starts = np.r_[0, np.flatnonzero(np.diff(points["t"] // width)) + 1]
    ends = np.r_[starts[1:], len(points)]
    sizes = ends - starts
    indices = np.arange(len(points))
    minima = np.repeat(np.minimum.reduceat(values, starts), sizes)
    maxima = np.repeat(np.maximum.reduceat(values, starts), sizes)
    a = np.minimum.reduceat(np.where(values == minima, indices, len(points)), starts)
    b = np.minimum.reduceat(np.where(values == maxima, indices, len(points)), starts)
    return points[np.unique(np.concatenate((starts, a, b, ends - 1)))]


def reduce_live(times, values, pixels, gap_before):
    if len(times) < 2:
        return times, values
    if len(times) <= pixels * 4 and not gap_before.any() and np.max(np.diff(times)) <= FEEDBACK_STALE_S:
        return times, values
    stamps = np.rint(times * US).astype(np.int64)
    points = _gaps(_points(stamps, values), _DEVICE_GAP_US, gap_before)
    if len(points) > pixels * 4:
        width = max(1, math.ceil((stamps[-1] - stamps[0] + 1) / pixels))
        points = _reduce(points, width)
    return points["t"].astype(float) / US, points["v"].copy()


def _buckets(points, width: int):
    bins = points["t"] // width
    cuts = np.flatnonzero(np.diff(bins)) + 1
    for group in np.split(points, cuts) if len(points) else ():
        yield int(group["t"][0] // width), group


def _join(parts, gap_us=0):
    """Insert breaks between blocks using their actual first and last raw positions."""
    parts = [part for part in parts if len(part)]
    if not parts:
        return np.empty(0, dtype=_POINT)
    if not gap_us or len(parts) == 1:
        return np.concatenate(parts) if len(parts) > 1 else parts[0]
    joined = [parts[0]]
    for previous, part in zip(parts, parts[1:]):
        if part["t"][0] - previous["t"][-1] > gap_us:
            joined.append(_points([part["t"][0]], [np.nan]))
        joined.append(part)
    return np.concatenate(joined)


def _store_buckets(db, source, level, channel, width, gap_us, cancel):
    current = None
    buffer = []
    pending = []
    for points in source:
        _check(cancel)
        for bucket, group in _buckets(_reduce(points, width), width):
            if current != bucket and buffer:
                merged = buffer[0] if len(buffer) == 1 else _m4(_join(buffer, gap_us))
                pending.append((level, channel, current, merged.tobytes()))
                buffer.clear()
            current = bucket
            buffer.append(group)
        if len(buffer) > 64:
            buffer = [_m4(_join(buffer, gap_us))]
        if len(pending) >= 2048:
            db.executemany("INSERT INTO lod_buckets VALUES (?, ?, ?, ?)", pending)
            pending.clear()
    if buffer:
        pending.append((level, channel, current, _m4(_join(buffer, gap_us)).tobytes()))
    db.executemany("INSERT INTO lod_buckets VALUES (?, ?, ?, ?)", pending)


def _sample_batches(cursor):
    while rows := cursor.fetchmany(_BLOCK):
        yield rows


def _raw_channel(db, key, gap_us):
    sql = f"SELECT timestamp_us, {key}, gap_before FROM samples ORDER BY timestamp_us, sample_id"
    for rows in _sample_batches(db.execute(sql)):
        times = np.fromiter((row[0] for row in rows), np.int64, len(rows))
        values = np.fromiter((row[1] if row[1] is not None else np.nan for row in rows), np.float64, len(rows))
        splits = np.fromiter((row[2] for row in rows), bool, len(rows))
        yield _gaps(_points(times, values), gap_us, splits)


def _lod_rows(db, level, channel, first, last):
    sql = ("SELECT points FROM lod_buckets WHERE level=? AND channel=? AND bucket BETWEEN ? AND ? "
           "ORDER BY bucket")
    for (blob,) in db.execute(sql, (level, channel, first, last)):
        yield np.frombuffer(blob, dtype=_POINT)


def _lod_batches(db, level, channel, first, last, gap):
    block = []
    for points in _lod_rows(db, level, channel, first, last):
        block.append(points)
        if len(block) == 2048:
            yield _join(block, gap)
            block.clear()
    if block:
        yield _join(block, gap)


def _finish(db, hz=None, cancel=None, progress=lambda _value: None, complete=True, gap_us=None):
    count = db.execute("SELECT count(*) FROM samples").fetchone()[0]
    if not count:
        _metadata(db, {"count": 0, "complete": complete})
        db.commit()
        return
    first, last = _bounds(db)
    if hz:
        period = US / hz
    else:
        stamp = np.array([row[0] for row in db.execute(
            "SELECT timestamp_us FROM samples ORDER BY timestamp_us, sample_id LIMIT 4096")], np.int64)
        diff = np.diff(stamp)
        positive = diff[diff > 0]
        period = float(np.median(positive)) if len(positive) else 100_000
    min_gap = _DEVICE_GAP_US if hz else 250_000
    gap = max(min_gap, int(period * 6)) if gap_us is None else gap_us
    base = max(16_000, int(period * 16))
    levels = 1
    while (last - first) // (base * _STEP ** (levels - 1)) > 16:
        levels += 1
    db.execute("DELETE FROM lod_buckets")
    # Commit the cache once, so an interrupted build leaves the raw data readable.
    for channel, key in enumerate(CHANNEL_KEYS[:-1]):
        for level in range(levels):
            width = base * _STEP ** level
            if level == 0:
                source = _raw_channel(db, key, gap)
            else:
                smaller = width // _STEP
                source = _lod_batches(db, level - 1, channel, first // smaller, last // smaller, gap)
            _store_buckets(db, source, level, channel, width, gap, cancel)
        progress(90 + 2 * (channel + 1))
    _check(cancel)
    _metadata(db, {"count": count, "complete": complete, "gap_us": gap,
                   "lod_base": base, "lod_levels": levels})
    db.commit()


def _raw_rows(db, low, high, limit=None, last_sample_id=None):
    sql = f"SELECT {_PLOT_COLUMNS} FROM samples WHERE timestamp_us BETWEEN ? AND ?"
    params = (low, high)
    if last_sample_id is not None:
        sql += " AND sample_id <= ?"
        params += (last_sample_id,)
    sql += " ORDER BY timestamp_us, sample_id"
    if limit is None:
        return db.execute(sql, params)
    return db.execute(sql + " LIMIT ?", (*params, limit))


def _plot_arrays(rows, gap):
    if not rows:
        return {key: np.empty(0, dtype=_POINT) for key in CHANNEL_KEYS[:-1]}
    columns = np.asarray(rows, dtype=_PLOT_ROW)
    return {key: _gaps(_points(columns["t"], columns[key]), gap, columns["gap"]) for key in CHANNEL_KEYS[:-1]}


def _raw_reduced(db, low, high, gap, width, cancel=None, last_sample_id=None):
    output = {key: [] for key in CHANNEL_KEYS[:-1]}
    for rows in _sample_batches(_raw_rows(db, low, high, last_sample_id=last_sample_id)):
        _check(cancel)
        for key, points in _plot_arrays(rows, gap).items():
            output[key].append(_reduce(points, width))
    return {key: _reduce(_join(parts, gap), width) for key, parts in output.items()}


def _lod_range(db, info, level, low, high, cancel=None, cache=None):
    width = info.base * _STEP ** max(0, level)
    if level < 0:
        return _raw_reduced(db, low, high, info.gap_us, width, cancel,
                            None if info.complete else info.last_sample_id)
    first = (low + width - 1) // width
    last = (high + 1) // width - 1
    if first > last:
        return _lod_range(db, info, level - 1, low, high, cancel, cache)
    before = _lod_range(db, info, level - 1, low, first * width - 1, cancel, cache) if low < first * width else {}
    after = _lod_range(db, info, level - 1, (last + 1) * width, high, cancel, cache) if high >= (last + 1) * width else {}
    empty = np.empty(0, dtype=_POINT)
    rows = _lod_rows if cache is None else cache.rows
    return {key: _join([before.get(key, empty), *rows(db, level, channel, first, last),
                        after.get(key, empty)], info.gap_us)
            for channel, key in enumerate(CHANNEL_KEYS[:-1])}


def _limits(bounds):
    return (math.ceil(math.nextafter(bounds[0] * US, -math.inf)),
            math.floor(math.nextafter(bounds[1] * US, math.inf)))


def query_view(info: RecordInfo, bounds: tuple[float, float], pixels: int,
               overview=False, cancel=None, cache=None) -> PlotData:
    pixels = max(64, min(4096, pixels))
    low, high = _limits(bounds)
    low, high = max(info.first, low), min(info.last, high)
    span = max(1, high - low + 1)
    budget = pixels * (2 if overview else 4)
    last_sample_id = None if info.complete else info.last_sample_id
    with _read(info.path) as db:
        if cancel is not None:
            db.set_progress_handler(cancel.is_set, 10000)
        rows = []
        if low <= high and (span < info.base * pixels or info.count <= budget):
            rows = _raw_rows(db, low, high, budget + 1, last_sample_id=last_sample_id).fetchall()
        if low > high or (rows and len(rows) <= budget):
            series = _plot_arrays(rows, info.gap_us)
        elif info.levels:
            level = 0
            while level + 1 < info.levels and info.base * _STEP ** level < span / pixels:
                level += 1
            series = _lod_range(db, info, level, low, high, cancel, cache)
        else:
            series = _raw_reduced(db, low, high, info.gap_us, max(1, math.ceil(span / pixels)), cancel, last_sample_id)
        if not overview and low <= high:
            previous = db.execute(
                f"SELECT {_PLOT_COLUMNS} FROM samples WHERE timestamp_us < ? ORDER BY timestamp_us DESC, sample_id DESC LIMIT 1",
                (low,)).fetchall()
            following = db.execute(
                f"SELECT {_PLOT_COLUMNS} FROM samples WHERE timestamp_us > ? ORDER BY timestamp_us, sample_id LIMIT 1",
                (high,)).fetchall()
            left, right = _plot_arrays(previous, 0), _plot_arrays(following, 0)
        else:
            left = right = _plot_arrays([], 0)
    extrema, curves = {}, {}
    for key, points in series.items():
        valid = points["v"][np.isfinite(points["v"])]
        if len(valid):
            extrema[key] = float(valid.min()), float(valid.max())
        if len(points) > budget:
            points = _reduce(points, max(1, math.ceil(span / pixels)))
        plot = _join([left[key], points, right[key]], info.gap_us)
        curves[key] = plot["t"].astype(float) / US, plot["v"].copy()
    return PlotData(curves, extrema)


def query_cursors(info: RecordInfo, moments: tuple[float, ...]) -> list[tuple[float, dict]]:
    results = []
    with _read(info.path) as db:
        for moment in moments:
            t = min(info.last, max(info.first, round(moment * US)))
            before = db.execute(
                f"SELECT {RAW_COLUMNS} FROM samples WHERE timestamp_us <= ? ORDER BY timestamp_us DESC, sample_id DESC LIMIT 1",
                (t,)).fetchone()
            after = db.execute(
                f"SELECT {RAW_COLUMNS} FROM samples WHERE timestamp_us >= ? ORDER BY timestamp_us, sample_id LIMIT 1",
                (t,)).fetchone()
            row = min((row for row in (before, after) if row is not None), key=lambda row: abs(row[0] - t))
            results.append((row[0] / US, dict(zip(CHANNEL_KEYS, row[1:]))))
    return results


class Recorder:
    """The writer owns its connection and drains accepted samples before finalizing."""

    def __init__(self, path: Path, metadata: dict):
        for target in candidates(Path(path)):
            try:
                target.touch(exist_ok=False)
            except FileExistsError:
                continue
            self.path = target
            break
        self.start = time.monotonic()
        self._queue = Queue(maxsize=20_000)
        self._stop = Event()
        self._enqueue_lock = Lock()
        self.error: str | None = None
        self.sample_count = 0
        self._thread = Thread(target=self._write, args=(metadata,), name="pslog-writer")
        self._thread.start()

    @property
    def done(self):
        return not self._thread.is_alive()

    @property
    def stopping(self):
        return self._stop.is_set()

    def stop(self):
        with self._enqueue_lock:
            self._stop.set()

    def flush(self, cancel):
        committed = Event()
        with self._enqueue_lock:
            if self.stopping:
                raise ValueError("记录正在结束，请等待保存完成。")
            try:
                self._queue.put_nowait(("flush", 0, committed))
            except Full as exc:
                raise ValueError("记录队列繁忙，请稍后保存。") from exc
        while not committed.wait(.1):
            _check(cancel)
            if self.done:
                raise ValueError(self.error or "记录已结束。")

    def _submit(self, kind, values, sampled_at):
        with self._enqueue_lock:
            if self._stop.is_set() or sampled_at < self.start:
                return
            t = max(0, round((sampled_at - self.start) * US))
            try:
                self._queue.put_nowait((kind, t, values))
            except Full:
                self.error = "记录队列已满，记录已停止。文件保留此前已写入的样本。"
                self._stop.set()

    def add(self, sample, sampled_at):
        self._submit("sample", sample_values(sample), sampled_at)

    def event(self, kind, value, sampled_at):
        self._submit(kind, value, sampled_at)

    def _write(self, metadata):
        from time import monotonic

        try:
            with closing(sqlite3.connect(self.path)) as db:
                db.execute("PRAGMA journal_mode=WAL")
                _create(db, metadata)
                last_state = (None, None)
                gap_before = False
                rows, events = [], []
                deadline = monotonic() + 0.5
                while not self._stop.is_set() or not self._queue.empty() or rows or events:
                    try:
                        kind, t, value = self._queue.get(timeout=max(0, min(0.1, deadline - monotonic())))
                    except Empty:
                        kind = None
                    if kind == "sample":
                        rows.append((t, *value, gap_before))
                        gap_before = False
                        events.extend(_mode_events(t, value[-2:], last_state))
                        last_state = value[-2:]
                    elif kind not in (None, "flush"):
                        events.append((t, kind, str(value)))
                        if kind in ("disconnect", "feedback_lost"):
                            gap_before = True
                    if kind == "flush" or monotonic() >= deadline or len(rows) >= 1024 or self._stop.is_set() and self._queue.empty():
                        db.executemany(f"INSERT INTO samples({RAW_COLUMNS},gap_before) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
                        db.executemany("INSERT INTO events(timestamp_us,kind,value) VALUES (?, ?, ?)", events)
                        db.commit()
                        self.sample_count += len(rows)
                        rows.clear()
                        events.clear()
                        deadline = monotonic() + 0.5
                        if kind == "flush":
                            value.set()
                _finish(db, metadata.get("sample_hz"), complete=self.error is None)
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                db.execute("PRAGMA journal_mode=DELETE")
        except (OSError, sqlite3.Error, ValueError) as exc:
            self.error = f"写入记录失败，已提交的采样可尝试恢复。{exc}"
        finally:
            self.stop()


def _csv_source(path):
    with path.open("rb") as handle:
        sample = handle.read(65536)
    if sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ("utf-16",)
    else:
        encodings = ("utf-8-sig", "gb18030")
    for encoding in encodings:
        try:
            import codecs
            text = codecs.getincrementaldecoder(encoding)().decode(sample, final=False)
            break
        except UnicodeError:
            continue
    else:
        raise ValueError("无法识别 CSV 文件编码。")
    try:
        delimiter = csv.Sniffer().sniff(text, delimiters=",;\t").delimiter
    except csv.Error:
        header = text.splitlines()[0] if text.splitlines() else ""
        delimiter = max((",", ";", "\t"), key=header.count)
    headers = next(csv.reader(io.StringIO(text), delimiter=delimiter), [])
    if not headers:
        raise ValueError("CSV 文件没有表头。")
    return encoding, delimiter, [header.strip() for header in headers]


def _csv_mapping(headers):
    mapping = {}
    names = ("时间", "输出电压", "输出电流", "输出功率", "输入电压", "温度", "模式", "输出开关")
    units = ("s", "V", "A", "W", "V", "℃", "", "")
    for index, (name, unit, english) in enumerate(zip(names, units, CSV_HEADERS)):
        for header in headers:
            normalized = header.casefold().replace("（", "(").replace("）", ")").replace(" ", "")
            if normalized == english.casefold():
                mapping[index] = (header, 1 if index == 0 else 1.0)
                break
            if normalized in {name, f"{name}({unit.casefold()})"}:
                mapping[index] = (header, US if index == 0 else 1.0)
                break
    return mapping


def _csv_row(row, mapping, decimal_comma):
    def text(index):
        return (row.get(mapping[index][0]) or "").strip() if index in mapping else ""

    def read(index):
        value = text(index)
        if decimal_comma:
            value = value.replace(",", ".")
        number = _number(value)
        if number is not None:
            return _number(number * mapping[index][1])
        return None

    if mapping[0][1] == "iso":
        try:
            stamp = datetime.fromisoformat(text(0).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            elapsed = stamp - datetime(1970, 1, 1, tzinfo=timezone.utc)
            t = elapsed.days * 86400 * US + elapsed.seconds * US + elapsed.microseconds
        except ValueError:
            return None
    else:
        value = text(0)
        if decimal_comma:
            value = value.replace(",", ".")
        scale = mapping[0][1]
        try:
            if "." not in value and "e" not in value.lower():
                t = int(value) * scale
            else:
                number = Decimal(value) * scale
                if not number.is_finite() or not 0 <= number <= _MAX_TIME:
                    return None
                t = round(number)
        except (ValueError, InvalidOperation):
            return None
        if not 0 <= t <= _MAX_TIME:
            return None
    mode = {"恒压": 0, "恒流": 1, "cv": 0, "cc": 1, "0": 0, "1": 1}.get(text(6).lower())
    output = {"关": 0, "开": 1, "off": 0, "on": 1, "0": 0, "1": 1}.get(text(7).lower())
    return t, *(read(index) for index in range(1, 6)), mode, output


def import_csv(source: Path, path: Path, cancel, progress, mapping=None, decimal_comma=None):
    encoding, delimiter, headers = _csv_source(source)
    if mapping is None:
        mapping = _csv_mapping(headers)
        if 0 not in mapping or not {1, 2, 3, 4}.intersection(mapping) or len(headers) != len(mapping):
            raise ColumnMappingRequired(headers, mapping)
    if decimal_comma is None:
        decimal_comma = delimiter != ","
    initial = source.stat()
    temp = temporary_output(path)
    skipped = count = 0
    try:
        with closing(sqlite3.connect(temp)) as db, source.open("r", newline="", encoding=encoding) as handle:
            db.set_progress_handler(cancel.is_set, 10000)
            _create(db, {"source": str(source), "power_source": "CSV"})
            reader = csv.DictReader(handle, fieldnames=headers, delimiter=delimiter)
            next(reader, None)
            batch = []
            for index, row in enumerate(reader, 1):
                try:
                    parsed = _csv_row(row, mapping, decimal_comma)
                except (OverflowError, ValueError):
                    parsed = None
                if parsed is None:
                    skipped += 1
                else:
                    batch.append(parsed)
                if index % _BLOCK == 0:
                    _check(cancel)
                    db.executemany(f"INSERT INTO samples({RAW_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", batch)
                    count += len(batch)
                    batch.clear()
                    progress(min(88, int(handle.buffer.tell() * 88 / max(1, initial.st_size))))
            db.executemany(f"INSERT INTO samples({RAW_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", batch)
            count += len(batch)
            if not count:
                raise ValueError("CSV 中没有可用的时间和采样数据。")
            if mapping[0][1] == "iso":
                first, _last = _bounds(db)
                db.execute("UPDATE samples SET timestamp_us = timestamp_us - ?", (first,))
                _metadata(db, {"started_at": datetime.fromtimestamp(first / US, timezone.utc).isoformat()})
            _metadata(db, {"skipped_rows": skipped})
            db.commit()
            _finish(db, cancel=cancel, progress=progress)
        _check(cancel)
        final = source.stat()
        if (initial.st_size, initial.st_mtime_ns) != (final.st_size, final.st_mtime_ns):
            raise ValueError("导入期间 CSV 文件已修改，请重新打开。")
        os.replace(temp, path)
        return open_record(path), skipped
    except sqlite3.OperationalError:
        _check(cancel)
        raise
    finally:
        temp.unlink(missing_ok=True)


def _channel_columns(channels):
    return tuple(index for index, key in enumerate(CURVE_KEYS, 1) if key in channels)


def write_csv(path: Path, rows, cancel, progress, count, channels=CURVE_KEYS):
    indices = (0, *_channel_columns(channels), 5, 6, 7)
    temp = temporary_output(path)
    written = 0
    try:
        with temp.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow(tuple(CSV_HEADERS[index] for index in indices))
            for written, row in enumerate(rows, 1):
                if written % 2048 == 0:
                    _check(cancel)
                    progress(min(99, written * 100 // max(1, count)))
                writer.writerow(tuple(row[index] for index in indices))
        _check(cancel)
        if not written:
            raise ValueError("所选时间段内没有采样。")
        return publish_output(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def export_record(info, path, bounds, cancel, progress):
    return export_record_selection(info, path, None if bounds is None else _limits(bounds),
                                   CURVE_KEYS, cancel, progress)


def export_record_selection(info, path, bounds_us, channels, cancel, progress):
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".pslog"):
        raise ValueError("请选择 CSV 或 PSLOG 格式。")
    if not channels or not set(channels).issubset(CURVE_KEYS):
        raise ValueError("请至少选择一个有效的曲线通道。")
    csv_output = suffix == ".csv"
    if not csv_output and bounds_us is None and set(channels) == set(CURVE_KEYS) and info.complete:
        return save_copy(info, path, cancel, progress)
    low, high = (info.first, info.last) if bounds_us is None else bounds_us
    low, high = max(info.first, low), min(info.last, high)
    params = (low, high, info.last_sample_id)
    where = "WHERE timestamp_us BETWEEN ? AND ? AND sample_id <= ?"
    order = "ORDER BY timestamp_us, sample_id"
    with _read(info.path) as db:
        db.set_progress_handler(cancel.is_set, 10000)
        try:
            db.execute("BEGIN")
            count = db.execute(f"SELECT count(*) FROM samples {where}", params).fetchone()[0]
            if not count:
                raise ValueError("所选时间段内没有采样。")
            if csv_output:
                rows = db.execute(f"SELECT {RAW_COLUMNS} FROM samples {where} {order}", params)
                return write_csv(path, rows, cancel, progress, count, channels)
            metadata = {key: json.loads(value) for key, value in db.execute("SELECT key, value FROM metadata")
                        if key not in {"count", "gap_us", "lod_base", "lod_levels", "complete"}}
            if not info.complete:
                metadata["copied_from_incomplete"] = True
            rows = db.execute(f"SELECT {RAW_COLUMNS}, gap_before FROM samples {where} {order}", params)
            def event_batches():
                events = db.execute(
                    "SELECT timestamp_us, kind, value FROM events WHERE timestamp_us BETWEEN ? AND ? ORDER BY event_id",
                    (low, high),
                )
                yield from _sample_batches(events)
                db.rollback()

            return save_samples(path, rows, cancel, progress, count, metadata, channels,
                                source_event_batches=event_batches(), gap_column=True, gap_us=info.gap_us)
        except sqlite3.OperationalError:
            _check(cancel)
            raise


def save_copy(info, path, cancel, progress):
    temp = temporary_output(path)
    try:
        def report(_status, remaining, total):
            _check(cancel)
            progress(min(99, (total - remaining) * 100 // max(1, total)))

        with closing(sqlite3.connect(temp)) as destination:
            with _read(info.path) as source:
                source.execute("BEGIN")
                source.execute("SELECT timestamp_us FROM samples ORDER BY timestamp_us LIMIT 1").fetchone()
                source.backup(destination, pages=256, progress=report)
            if not info.complete:
                _metadata(destination, {"copied_from_incomplete": True})
            if not info.levels:
                rate = destination.execute("SELECT value FROM metadata WHERE key='sample_hz'").fetchone()
                _finish(destination, hz=json.loads(rate[0]) if rate else None, cancel=cancel, progress=progress)
            elif not info.complete:
                _metadata(destination, {"complete": True})
                destination.commit()
            destination.execute("PRAGMA journal_mode=DELETE")
        _check(cancel)
        return publish_output(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def save_samples(path, rows, cancel, progress, count, metadata=None, channels=CURVE_KEYS,
                 *, source_event_batches=None, gap_column=False, gap_us=None):
    metadata = dict(metadata or {})
    if set(channels) != set(CURVE_KEYS):
        metadata["export_channels"] = list(channels)
    columns = RAW_COLUMNS + ", gap_before" if gap_column else RAW_COLUMNS
    samples_sql = f"INSERT INTO samples({columns}) VALUES ({','.join(['?'] * (9 if gap_column else 8))})"
    events_sql = "INSERT INTO events(timestamp_us,kind,value) VALUES (?, ?, ?)"
    omitted = [index for index, key in enumerate(CURVE_KEYS, 1) if key not in channels]
    temp = temporary_output(path)
    try:
        with closing(sqlite3.connect(temp)) as db:
            _create(db, {"power_source": "device", **metadata})
            batch, events = [], []
            last_state = (None, None)
            written = 0
            for written, row in enumerate(rows, 1):
                if omitted:
                    row = list(row)
                    for index in omitted:
                        row[index] = None
                batch.append(row)
                if source_event_batches is None:
                    state = row[6:8]
                    events.extend(_mode_events(row[0], state, last_state))
                    last_state = state
                if len(batch) >= _BLOCK:
                    _check(cancel)
                    db.executemany(samples_sql, batch)
                    db.executemany(events_sql, events)
                    batch.clear()
                    events.clear()
                    progress(min(88, written * 88 // max(1, count)))
            _check(cancel)
            if not written:
                raise ValueError("所选时间段内没有采样。")
            db.executemany(samples_sql, batch)
            db.executemany(events_sql, events)
            if source_event_batches is not None:
                for event_batch in source_event_batches:
                    _check(cancel)
                    db.executemany(events_sql, event_batch)
            db.commit()
            _finish(db, hz=metadata.get("sample_hz"), cancel=cancel, progress=progress, gap_us=gap_us)
        _check(cancel)
        return publish_output(temp, path)
    finally:
        temp.unlink(missing_ok=True)
