import csv
import math
import sqlite3
import time
from contextlib import closing
from threading import Event

import numpy as np
import pytest

from app import curve_records as records
from app.panels.plot_panel import Sample


def test_recording_keeps_raw_values_events_and_explicit_disconnect_gap(tmp_path):
    path = tmp_path / "session.pslog"
    writer = records.Recorder(path, {"sample_hz": 10, "device": "simulator"})
    writer.add(Sample(0, 5.123456789, 1, 5.1234, 19, math.nan, False, True), writer.start + .1)
    writer.event("disconnect", "", writer.start + .12)
    writer.add(Sample(0, 5.5, 1, 5.5, 19, 25, True, False), writer.start + .2)
    writer.stop()
    deadline = time.monotonic() + 5
    while not writer.done and time.monotonic() < deadline:
        time.sleep(.01)
    assert writer.done and writer.error is None
    assert not path.with_name(path.name + "-wal").exists()
    info = records.open_record(path)
    assert info.complete and info.count == 2
    assert info.bounds == (.1, .2)
    data = records.query_view(info, info.bounds, 1200)
    assert np.isnan(data.curves["voltage_v"][1][1])
    assert records.query_cursors(info, (.101,))[0][1]["voltage_v"] == 5.123456789
    with closing(sqlite3.connect(path)) as db:
        kinds = [row[0] for row in db.execute("SELECT kind FROM events ORDER BY event_id")]
    assert kinds == ["mode", "output", "disconnect", "mode", "output"]


def test_lod_preserves_spikes_and_uses_exact_partial_interval_extrema(tmp_path):
    path = tmp_path / "lod.pslog"
    count = 20_000
    rows = ((i * 10_000, 999.5 if i == 10_031 else 4.0, 3.0 if i == 8300 else 1.0,
             None if 8000 <= i < 8200 else 5.0, 19.0, None, 0, 1) for i in range(count))
    records.save_samples(path, rows, Event(), lambda _p: None, count)
    info = records.open_record(path)
    assert info.levels > 1
    plot = records.query_view(info, info.bounds, 128)
    assert plot.extrema["voltage_v"] == (4, 999.5)
    assert 999.5 in plot.curves["voltage_v"][1]
    assert 3 in plot.curves["current_a"][1]
    assert np.isnan(plot.curves["power_w"][1]).any()
    assert len(plot.curves["voltage_v"][0]) <= 128 * 4
    clipped = records.query_view(info, (0, 100.3), 64)
    assert clipped.extrema["voltage_v"] == (4, 4)
    exact, = records.query_cursors(info, (100.309,))
    assert exact == (100.31, {"voltage_v": 999.5, "current_a": 1, "power_w": 5,
                              "input_voltage_v": 19, "temperature_c": None})
    copy = tmp_path / "copy.pslog"
    records.save_copy(info, copy, Event(), lambda _p: None)
    assert records.open_record(copy).count == count


@pytest.mark.parametrize("legacy", [False, True])
def test_device_record_joins_retry_gaps_in_raw_and_overview_plots(tmp_path, legacy):
    path = tmp_path / "device.pslog"
    times = np.arange(2000, dtype=np.int64) * 20_000
    times[100:] += 310_000
    times[550:] += 180_000
    times[1050:] += 1_100_000
    rows = [(int(stamp), 5, 1, 5, 19, 25, 0, 1, index == 550) for index, stamp in enumerate(times)]
    cancel = Event()
    records.save_samples(path, rows, cancel, lambda _: None, len(rows), {"sample_hz": 50},
                         gap_column=True, gap_us=250_000 if legacy else None)

    info = records.open_record(path)
    assert info.complete and info.gap_us == records.US
    assert (info.levels == 0) == legacy
    expected_gaps = set(times[[550, 1050]] / records.US)

    def assert_gaps(record, pixels, overview=False):
        plot = records.query_view(record, record.bounds, pixels, overview=overview)
        stamps, values = plot.curves["voltage_v"]
        assert set(stamps[np.isnan(values)]) == expected_gaps

    assert_gaps(info, 1200)
    assert_gaps(info, 64, overview=True)

    copy = tmp_path / "copy.pslog"
    records.save_copy(info, copy, cancel, lambda _: None)
    copied = records.open_record(copy)
    assert copied.levels > 0
    assert_gaps(copied, 64, overview=True)


def test_incomplete_record_opens_and_copy_rebuilds_its_index(tmp_path):
    path = tmp_path / "interrupted.pslog"
    with closing(sqlite3.connect(path)) as db:
        records._create(db, {"sample_hz": 10})
        db.execute(f"INSERT INTO samples({records.RAW_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (123, 6.25, 1, 6.25, 19, 25, 0, 1))
        db.commit()
    info = records.open_record(path)
    assert not info.complete and info.count == 1 and info.levels == 0
    assert records.query_view(info, info.bounds, 100).extrema["voltage_v"] == (6.25, 6.25)
    destination = tmp_path / "recovered.pslog"
    records.save_copy(info, destination, Event(), lambda _p: None)
    result = records.open_record(destination)
    assert result.complete and result.count == info.count and result.levels > 0
    assert not records.open_record(path).complete


def test_copy_running_record_finishes_a_consistent_single_file_snapshot(tmp_path):
    path = tmp_path / "running.pslog"
    writer = records.Recorder(path, {"sample_hz": 10})
    sample = Sample(0, 5, 1, 5, 19, 25, False, True)
    try:
        writer.add(sample, writer.start + .1)
        writer.flush(Event())
        assert not writer.stopping
        info = records.open_record(path)
        snapshot = tmp_path / "snapshot.pslog"
        records.save_copy(info, snapshot, Event(), lambda _p: None)
        assert records.open_record(snapshot).complete
        writer.add(sample, writer.start + .1)
        writer.flush(Event())
        exported = records.export_record_selection(info, tmp_path / "selected.pslog", None,
                                                   records.CURVE_KEYS, Event(), lambda _: None)
        assert records.open_record(exported).count == 1
        writer.add(sample, writer.start + .2)
    finally:
        writer.stop()
        deadline = time.monotonic() + 4
        while not writer.done and time.monotonic() < deadline:
            time.sleep(.02)
    assert writer.done and writer.error is None
    assert records.open_record(path).count == 3
    assert records.open_record(snapshot).count == 1
    assert not snapshot.with_name(snapshot.name + "-wal").exists()


def test_record_and_csv_outputs_keep_existing_files(tmp_path):
    raw = [(0, 8, 1, 8, 19, 25, 0, 1)]
    path = tmp_path / "PowerStudio-20261129-090000.pslog"
    path.write_bytes(b"existing record")
    cancel = Event()
    saved = records.save_samples(path, raw, cancel, lambda _: None, 1)
    assert saved.name == "PowerStudio-20261129-090000-02.pslog"
    assert path.read_bytes() == b"existing record"
    info = records.open_record(saved)
    clone = records.save_copy(info, path, cancel, lambda _: None)
    assert clone.name == "PowerStudio-20261129-090000-03.pslog"
    csv = path.with_suffix(".csv")
    csv.write_bytes(b"existing CSV")
    exported = records.export_record(info, csv, None, cancel, lambda _: None)
    assert exported == csv.with_stem(csv.stem + "-02")
    assert csv.read_bytes() == b"existing CSV"


def test_partial_exports_keep_inclusive_raw_times_channels_and_events(tmp_path):
    source = tmp_path / "source.pslog"
    times = [1_000_001, 1_500_003, 1_500_003, 2_000_007, 3_000_009]
    with closing(sqlite3.connect(source)) as db:
        records._create(db, {"device": "tester", "started_at": "2026-11-30T01:00:00+00:00"})
        db.executemany(f"INSERT INTO samples({records.RAW_COLUMNS},gap_before) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       [(stamp, 5 + index / 100, 1, 5, 19, 25, 0, 1, index == 3)
                        for index, stamp in enumerate(times)])
        db.executemany("INSERT INTO events(timestamp_us,kind,value) VALUES (?, ?, ?)",
                       [(stamp, "event", str(stamp)) for stamp in times])
        db.commit()
        records._finish(db)
    info = records.open_record(source)
    selection = times[1], times[3]
    cancel = Event()
    exported = records.export_record_selection(info, tmp_path / "subset.pslog", selection,
                                               ("voltage_v",), cancel, lambda _: None)
    subset = records.open_record(exported)
    assert (subset.first, subset.last, subset.count) == (*selection, 3)
    assert subset.complete and subset.levels > 0
    with closing(sqlite3.connect(exported)) as db:
        assert db.execute("SELECT timestamp_us, voltage_v, current_a, gap_before FROM samples").fetchall() == [
            (times[1], 5.01, None, 0), (times[2], 5.02, None, 0), (times[3], 5.03, None, 1),
        ]
        assert [row[0] for row in db.execute("SELECT timestamp_us FROM events")] == times[1:4]
        assert db.execute("SELECT value FROM metadata WHERE key='started_at'").fetchone()[0] == '"2026-11-30T01:00:00+00:00"'
    text = records.export_record_selection(info, tmp_path / "subset.csv", selection,
                                           ("power_w",), cancel, lambda _: None)
    with text.open(encoding="utf-8-sig", newline="") as handle:
        raw = list(csv.DictReader(handle))
    assert [int(row["timestamp_us"]) for row in raw] == times[1:4]
    assert "power_out_W" in raw[0] and "voltage_out_V" not in raw[0]
    reloaded, _ = records.import_csv(text, tmp_path / "reloaded.pslog", cancel, lambda _: None)
    assert reloaded.count == 3
    assert records.open_record(source).count == 5
    with pytest.raises(ValueError, match="没有采样"):
        records.export_record_selection(info, tmp_path / "empty.csv", (times[1] + 1, times[1] + 9),
                                        records.CURVE_KEYS, cancel, lambda _: None)
    assert not (tmp_path / "empty.csv").exists()
