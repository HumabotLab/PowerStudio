import csv

from app.panels.plot_panel import _CSV_FIELDS, _csv_title, _read_csv


def test_csv_headers_carry_units():
    headers = [_csv_title(title, unit) for title, _key, unit in _CSV_FIELDS]
    assert headers == ["时间（s）", "输出电压（V）", "输出电流（A）", "输出功率（W）", "输入电压（V）", "温度（℃）"]


def test_read_csv_accepts_unit_headers_and_old_headers(tmp_path):
    new_file = tmp_path / "new.csv"
    _write(new_file, ["时间（s）", "输出电压（V）", "输出电流（A）", "输出功率（W）", "输入电压（V）", "温度（℃）", "模式", "输出开关"])
    loaded = _read_csv(str(new_file))
    assert loaded is not None
    times, hist, _modes, _outputs = loaded
    assert list(times) == [0.0, 1.0]
    assert hist["voltage_v"][1] == 12.5
    assert hist["current_a"][0] == 0.2
    assert hist["power_w"][1] == 3.5
    assert hist["temperature_c"][0] == 29.3

    old_file = tmp_path / "old.csv"
    _write(old_file, ["时间", "输出电压", "输出电流", "输出功率", "输入电压", "温度", "模式", "输出开关"])
    assert _read_csv(str(old_file)) is not None


def _write(path, headers) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerow(["0.000", "5.000", "0.200", "1.00", "19.72", "29.3", "恒压", "开"])
        writer.writerow(["1.000", "12.500", "0.280", "3.50", "19.70", "29.4", "恒压", "开"])
