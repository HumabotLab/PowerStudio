import csv
import sqlite3
from contextlib import closing
from threading import Event

import pytest

from app import curve_records as records


@pytest.mark.parametrize("suffixes", [True, False])
def test_csv_round_trip_preserves_duplicate_times_missing_values_and_precision(tmp_path, suffixes):
    source = tmp_path / "legacy.csv"
    titles = ["时间", "输出电压", "输出电流", "输出功率", "输入电压", "温度", "模式", "输出开关"]
    if suffixes:
        titles[:6] = [f"{title}（{unit}）" for title, unit in zip(titles, ("s", "V", "A", "W", "V", "℃"))]
    with source.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(titles)
        writer.writerows([("1.000001", "12.501234567", "", "3.5", "19.7", "29.4", "恒流", "开"),
                          ("0", "5", "0.2", "1", "19.72", "29.3", "恒压", "关"),
                          ("1.000001", "12.6", "0.1", "", "", "", "", ""),
                          ("nan", "0", "0", "0", "0", "0", "", "")])
    cancel = Event()
    info, skipped = records.import_csv(source, tmp_path / "import.pslog", cancel, lambda _p: None)
    assert skipped == 1
    assert info.count == 3
    assert info.bounds == (0, 1.000001)
    output = tmp_path / "roundtrip.csv"
    records.export_record(info, output, None, cancel, lambda _p: None)
    with output.open("r", newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == list(records.CSV_HEADERS)
    assert rows[2] == ["1000001", "12.501234567", "", "3.5", "19.7", "29.4", "1", "1"]
    assert rows[3][0] == rows[2][0]

    second, _skipped = records.import_csv(output, tmp_path / "roundtrip.pslog", cancel, lambda _p: None)
    with closing(sqlite3.connect(info.path)) as before, closing(sqlite3.connect(second.path)) as after:
        sql = f"SELECT {records.RAW_COLUMNS} FROM samples ORDER BY timestamp_us, sample_id"
        assert before.execute(sql).fetchall() == after.execute(sql).fetchall()


def test_csv_mapping_cancellation_and_atomic_file(tmp_path):
    source = tmp_path / "unknown.csv"
    source.write_bytes("Date;U;I\n2026-11-29T09:00:00+08:00;5000,2;1000,1\n".encode("utf-8"))
    dest = tmp_path / "record.pslog"
    cancel = Event()
    with pytest.raises(records.ColumnMappingRequired):
        records.import_csv(source, dest, cancel, lambda _p: None)
    assert not dest.exists()
    mapping = {0: ("Date", "iso"), 1: ("U", .001), 2: ("I", .001)}
    cancel.set()
    with pytest.raises(records.Cancelled):
        records.import_csv(source, dest, cancel, lambda _p: None, mapping, True)
    assert list(tmp_path.iterdir()) == [source]
    cancel.clear()
    info, _ = records.import_csv(source, dest, cancel, lambda _p: None, mapping, True)
    point, = records.query_cursors(info, (0,))
    assert point[1]["voltage_v"] == pytest.approx(5.0002)
    assert point[1]["current_a"] == pytest.approx(1.0001)
