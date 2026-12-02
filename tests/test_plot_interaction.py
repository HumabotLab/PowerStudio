import math
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QSplitter

from app.panels.plot_panel import PlotPanel, Sample, _format_quantity, _CURSOR_RED


@pytest.fixture
def rendered_panel():
    application = QApplication.instance() or QApplication([])
    if not QFontDatabase.families():
        for filename in ("msyh.ttc", "segoeui.ttf"):
            path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / filename
            if path.exists():
                QFontDatabase.addApplicationFont(str(path))
        application.setFont(QFont("Microsoft YaHei UI", 10))
    panel = PlotPanel()
    panel._timer.stop()
    panel.resize(1700, 1000)
    panel.show()
    panel.add_sample(Sample(0, 5, 0, 0, 19, 25, False, True))
    panel.add_sample(Sample(30, 5.02, 0, 0, 20, 25, False, True))
    for check in panel.checks.values():
        check.setChecked(True)
    panel._cursor_xs = [0, 30]
    panel._redraw()
    yield application, panel
    panel.close()
    panel.deleteLater()
    application.processEvents()


def settle(application, panel):
    for _ in range(8):
        application.processEvents()
    panel._update_cursor_marks()
    panel.grab()
    application.processEvents()


@pytest.mark.parametrize("mode", ["overlay", "stack"])
def test_cursor_creation_and_reposition_require_left_double_click(rendered_panel, mode):
    application, panel = rendered_panel
    panel.clear()
    for index in range(301):
        panel.add_sample(Sample(index / 10, 5, 1, 5, 19, 25, False, True))
    panel.layout_box.setCurrentIndex(0 if mode == "overlay" else 1)
    panel._redraw()
    settle(application, panel)
    viewport = panel.canvas.viewport()

    def point_at(moment):
        host = panel._master()
        low, high = host.viewRange()[1]
        return panel.canvas.mapFromScene(host.mapViewToScene(QPointF(moment, (low + high) / 2)))

    def double_click(moment):
        position = point_at(moment)
        QTest.mouseDClick(viewport, Qt.MouseButton.LeftButton, pos=position)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=position)
        application.processEvents()

    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point_at(8))
    assert panel._cursor_xs == []
    double_click(8)
    assert panel._cursor_xs == pytest.approx([8], abs=0.15)

    first = list(panel._cursor_xs)
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point_at(22))
    assert panel._cursor_xs == first
    double_click(22)
    assert panel._cursor_xs == pytest.approx([8, 22], abs=0.15)

    positions = list(panel._cursor_xs)
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point_at(15))
    assert panel._cursor_xs == positions
    double_click(15)
    assert len(panel._cursor_xs) == 2
    assert min(abs(moment - 15) for moment in panel._cursor_xs) < 0.15
    remaining = panel._cursor_xs[1]
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point_at(panel._cursor_xs[0]))
    assert panel._selected_cursor == 0
    QTest.keyClick(panel.canvas, Qt.Key.Key_Delete)
    assert panel._cursor_xs == [remaining]


@pytest.mark.parametrize("mode", ["overlay", "stack"])
@pytest.mark.parametrize("kind", [0, 1])
def test_badge_drag_updates_linked_cursors_and_measurements(rendered_panel, mode, kind):
    application, panel = rendered_panel
    panel.layout_box.setCurrentIndex(0 if mode == "overlay" else 1)
    panel._cursor_xs = [8, 22]
    panel._refresh_cursor_lines()
    settle(application, panel)
    host, badge, _ = [item for item in panel._cursor_badges if item[2] == kind][-1]
    start = panel.canvas.mapFromScene(badge.pos() + QPointF(6, -20))
    end = start + QPoint(120, 0)
    expected = host.mapSceneToView(badge.pos() + QPointF(120, 0)).x()
    viewport = panel.canvas.viewport()
    QTest.mouseMove(viewport, start)
    assert badge.cursor().shape() == Qt.CursorShape.OpenHandCursor
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    assert badge.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    QTest.mouseMove(viewport, end, delay=30)
    application.processEvents()
    assert panel._cursor_xs[kind] == pytest.approx(expected, abs=0.03)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    assert badge.cursor().shape() == Qt.CursorShape.OpenHandCursor
    application.processEvents()
    assert len(panel._cursor_xs) == 2
    assert panel._selected_cursor == kind
    group = panel._c1 if kind == 0 else panel._c2
    assert all(line.value() == panel._cursor_xs[kind] for line in group)
    assert panel._value_deltas["voltage_v"].isVisible()
    point = panel._curve_at("voltage_v", panel._cursor_xs[kind])
    assert panel._cursor_tags[(kind, "voltage_v")]._text == f"C{kind + 1}  {_format_quantity(point[1], 'V')}"
    for badge_host, other, index in panel._cursor_badges:
        if index == kind:
            assert badge_host.mapSceneToView(other.pos()).x() == pytest.approx(panel._cursor_xs[kind])
    # 从五边形边缘按下不跳位；拖出绘图区后限制在时间轴范围内。
    start = panel.canvas.mapFromScene(badge.pos() + QPointF(6, -20))
    end = panel.canvas.mapFromScene(QPointF(host.sceneBoundingRect().right() + 40, badge.pos().y() - 20))
    QTest.mouseMove(viewport, start)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(viewport, end, delay=30)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    application.processEvents()
    assert panel._cursor_xs[kind] == pytest.approx(host.viewRange()[0][1])


@pytest.mark.parametrize("mode", ["overlay", "stack"])
def test_unit_labels_stay_inside_plot_without_overlapping(rendered_panel, mode):
    application, panel = rendered_panel
    panel.layout_box.setCurrentIndex(0 if mode == "overlay" else 1)
    for width, height in ((1700, 1000), (1400, 800)):
        panel.resize(width, height)
        settle(application, panel)
        assert panel.measure.isHidden()
        assert len(panel._cursor_deltas) == 1
        occupied = []
        for (_kind, key), tag in panel._cursor_tags.items():
            assert tag.isVisible()
            rect = tag.boundingRect().translated(tag.mapToScene(QPointF()))
            assert panel.curves[key].getViewBox().sceneBoundingRect().contains(rect)
            assert all(not rect.intersects(other) for other in occupied)
            occupied.append(rect)
        for delta in panel._value_deltas.values():
            assert delta.isVisible()
            rect = delta.label_scene_rect()
            assert all(not rect.intersects(other) for other in occupied)
            occupied.append(rect)


@pytest.mark.parametrize("mode", ["overlay", "stack"])
def test_delta_units_and_cleanup_after_drag(rendered_panel, mode):
    from app.panels.plot_panel import ValueDeltaSpan

    application, panel = rendered_panel
    panel.layout_box.setCurrentIndex(0 if mode == "overlay" else 1)
    panel._cursor_xs = [7.5, 22.5]
    panel._refresh_cursor_lines()
    settle(application, panel)
    assert panel._value_deltas["voltage_v"]._text == "ΔVout = 10.00 mV"
    assert panel._value_deltas["current_a"]._text == "ΔIout = 0.00 mA"
    assert panel._value_deltas["power_w"]._text == "ΔPout = 0.00 mW"
    assert panel._value_deltas["input_voltage_v"]._text == "ΔVin = 500.00 mV"
    panel.checks["power_w"].setChecked(False)
    settle(application, panel)
    assert sum(isinstance(item, ValueDeltaSpan) for item in panel.canvas.scene().items()) == 3
    panel._delete_cursor(0)
    assert all(not delta.isVisible() for delta in panel._value_deltas.values())


def test_stacked_cursors_have_one_red_badge_and_one_continuous_guide(rendered_panel):
    application, panel = rendered_panel
    panel.layout_box.setCurrentIndex(1)
    panel._cursor_xs = [8, 22]
    panel._refresh_cursor_lines()
    settle(application, panel)
    assert len(panel._cursor_badges) == 2
    assert all(host is panel._plots[0].vb for host, _badge, _kind in panel._cursor_badges)
    assert all(badge._color.name() == _CURSOR_RED.lower() for _host, badge, _kind in panel._cursor_badges)
    top = panel._plots[0].vb.sceneBoundingRect().top()
    bottom = panel._plots[-1].vb.sceneBoundingRect().bottom()
    for group in (panel._c1, panel._c2):
        assert len(group) == 1
        guide = group[0]
        assert guide.isVisible()
        assert guide.pos().y() == pytest.approx(top)
        assert guide._height == pytest.approx(bottom - top)
        assert guide.cursor().shape() == Qt.CursorShape.SplitHCursor
    divider = QSplitter(Qt.Orientation.Horizontal)
    divider.addWidget(QSplitter())
    divider.addWidget(QSplitter())
    assert panel._c1[0].cursor().shape() == divider.handle(1).cursor().shape()
    assert all(badge.cursor().shape() == Qt.CursorShape.OpenHandCursor
               for _host, badge, _kind in panel._cursor_badges)

    guide = panel._c1[0]
    gap = (panel._plots[0].vb.sceneBoundingRect().bottom() + panel._plots[1].vb.sceneBoundingRect().top()) / 2
    start = panel.canvas.mapFromScene(QPointF(guide.pos().x(), gap))
    end = start + QPoint(110, 0)
    expected = panel._plots[0].vb.mapSceneToView(QPointF(guide.pos().x() + 110, gap)).x()
    viewport = panel.canvas.viewport()
    QTest.mouseMove(viewport, start)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(viewport, end, delay=30)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    application.processEvents()
    assert panel._cursor_xs[0] == pytest.approx(expected, abs=0.03)
    assert panel._selected_cursor == 0


def test_two_decimal_output_readouts_and_compact_content_width_controls(rendered_panel):
    from app.panels.feedback_panel import FeedbackPanel
    from axpp.protocol import Status

    application, panel = rendered_panel
    settle(application, panel)
    feedback = FeedbackPanel()
    feedback.update_status(Status(5.007, 1.234, 6.178, 19, 25, False, True))
    assert feedback.voltage.value.text() == "5.01"
    assert feedback.current.value.text() == "1.23"
    assert feedback.power.value.text() == "6.18"
    assert _format_quantity(-0.0000001, "A") == "0.00 mA"
    widths = {control.width() for control in panel._toolbar_controls}
    assert len(widths) > 1
    assert max(widths) < 118
    assert all(control.width() >= control.sizeHint().width() for control in panel._toolbar_controls
               if control is not panel.more_button)
    assert panel.more_button.width() == panel.more_button.height()
    assert len({control.height() for control in panel._toolbar_controls}) == 1
    assert all(not button.icon().isNull() for button in
               (panel.y_button, panel.hold_button, panel.fit_button, panel.return_button, panel.clear_button))
    feedback.deleteLater()


def test_sampling_rate_dropdown_has_five_working_presets(rendered_panel):
    _application, panel = rendered_panel
    choice = panel.sample_hz
    assert [choice.itemData(index) for index in range(choice.count())] == [10, 20, 30, 40, 50]
    assert [choice.itemText(index) for index in range(choice.count())] == [f"{rate} Hz" for rate in (10, 20, 30, 40, 50)]
    changes = []
    panel.sample_hz_changed.connect(changes.append)
    for rate in (20, 30, 40, 50, 10):
        choice.setValue(rate)
        assert choice.value() == rate
    assert changes == [20, 30, 40, 50, 10]


def test_live_trace_bridges_short_retries_and_preserves_feedback_gaps(rendered_panel):
    _application, panel = rendered_panel
    panel.clear_live()
    panel.sample_hz.setValue(50)
    for stamp in (0, .02, .35, .37, .57, .59, 1.7, 1.72):
        panel.add_sample(Sample(stamp, 5, 1, 5, 19, 25, False, True), gap_before=stamp == .57)

    panel._redraw()
    for curve in panel.curves.values():
        times, values = curve.getOriginalDataset()
        assert [stamp for stamp, value in zip(times, values) if math.isnan(value)] == [.57, 1.7]

    snapshot = panel._export_snapshot()
    times, values = snapshot.overview()["voltage_v"]
    assert [stamp for stamp, value in zip(times, values) if math.isnan(value)] == [.57, 1.7]
    assert snapshot.count == 8


def test_more_menu_applies_settings_and_exports_a_collision_safe_png(rendered_panel, monkeypatch, tmp_path):
    import app.panels.plot_panel as plot_module

    application, panel = rendered_panel
    settle(application, panel)
    QTest.mouseClick(panel.more_button, Qt.MouseButton.LeftButton, pos=panel.more_button.rect().center())
    application.processEvents()
    assert panel.more_menu.isVisible()
    more_position = panel.more_button.mapTo(panel._toolbar, QPoint())
    clear_position = panel.clear_button.mapTo(panel._toolbar, QPoint())
    assert more_position.x() > clear_position.x() + panel.clear_button.width()
    actions = {action.text(): action for action in panel.more_menu.actions()}
    assert set(actions) == {"导出数据…", "保存曲线截图（PNG）…", "曲线外观…", "测量游标"}
    assert all(action.isEnabled() for action in actions.values())
    panel.more_menu.hide()
    appearance = {"channels": {"voltage_v": ("#cc8844", 2.5)}, "grid": False}
    monkeypatch.setattr(plot_module, "choose_appearance", lambda *args: appearance)
    actions["曲线外观…"].trigger()
    pen = panel.curves["voltage_v"].opts["pen"]
    assert pen.color().name() == "#cc8844" and pen.widthF() == 2.5
    assert not panel._grid_visible
    panel.apply_display_preferences({"precision": 6})
    assert panel._plots[0].getAxis("left").tickStrings([5.02], 1, .01) == ["5.02"]
    y_range = list(panel._master().viewRange()[1])
    panel.y_button.click()
    panel._navigate_x(60, 140)
    panel._on_frame()
    time_axis = panel._plots[0].getAxis("bottom")
    assert time_axis.labelUnits == "min"
    assert time_axis.tickStrings([60, 120], 1, 8) == ["1.00", "2.00"]
    panel.layout_box.setCurrentIndex(1)
    assert panel._master().viewRange()[1] == y_range

    target = tmp_path / "chart.png"
    target.write_bytes(b"original")

    def select_output(_parent, _title, default, *_rest):
        assert default.startswith("PowerStudio-") and default.endswith(".png")
        return str(target), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", select_output)
    actions["保存曲线截图（PNG）…"].trigger()
    deadline = time.monotonic() + 5
    while panel._tasks.busy and time.monotonic() < deadline:
        QTest.qWait(20)
    assert target.read_bytes() == b"original"
    assert (tmp_path / "chart-02.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.parametrize("mode", ["overlay", "stack"])
def test_axis_titles_stay_horizontal_above_axes_without_colliding(rendered_panel, mode):
    application, panel = rendered_panel
    panel.layout_box.setCurrentIndex(0 if mode == "overlay" else 1)
    for width in (700, 980, 1400):
        panel.resize(width, 900)
        settle(application, panel)
        titles = []
        axes = [plot.getAxis("left") for plot in panel._plots]
        if mode == "overlay":
            axes += [panel._plots[0].getAxis("right"), *(axis for axis, _view in panel._extras)]
        for axis in axes:
            assert axis.label.rotation() == 0
            rect = axis.label.sceneBoundingRect()
            origin = axis.mapToScene(QPointF(axis.size().width() if axis.orientation == "left" else 0, 0))
            assert rect.bottom() <= origin.y() - 35
            assert rect.center().x() == pytest.approx(origin.x(), abs=1)
            assert all(not rect.intersects(other) for other in titles)
            titles.append(rect)
        toolbar = panel._toolbar
        groups = toolbar.groups
        assert len({group.mapTo(toolbar, QPoint()).y() for group in groups}) == 1
        frames = (*toolbar.frames, toolbar.overflow)
        assert all(frame.geometry().left() >= 0 and frame.geometry().right() < toolbar.width() for frame in frames)
        assert all(left.geometry().right() < right.geometry().left() for left, right in zip(frames, frames[1:]))
        if width == 1400:
            assert toolbar.frames[1].geometry().center().x() == pytest.approx(toolbar.rect().center().x(), abs=1)
        for button in (panel.fit_button, panel.clear_button):
            point = button.mapTo(toolbar.frames[2], QPoint())
            assert point.x() >= 0
            assert point.x() + button.width() <= toolbar.frames[2].width()
        if width == 700:
            assert panel._toolbar.scroll.horizontalScrollBar().maximum() > 0


def test_toolbar_groups_channels_display_choices_and_actions_in_three_frames(rendered_panel):
    application, panel = rendered_panel
    settle(application, panel)
    toolbar = panel._toolbar
    assert all(toolbar.frames[0].isAncestorOf(widget) for widget in panel.checks.values())
    assert all(toolbar.frames[1].isAncestorOf(widget) for widget in
               (panel.sample_label, panel.sample_hz, panel.layout_box, panel.window_box))
    assert all(toolbar.frames[2].isAncestorOf(widget) for widget in
               (panel.y_button, panel.hold_button, panel.fit_button, panel.return_button, panel.clear_button))
    assert panel.more_button.parentWidget() is toolbar.overflow
    assert toolbar.overflow.width() == toolbar.overflow.height()
    from PySide6.QtWidgets import QFrame
    assert len(toolbar.findChildren(QFrame, "plotToolGroup")) == 3


def test_axis_and_play_buttons_flash_then_return_to_neutral(rendered_panel):
    _application, panel = rendered_panel
    for button in (panel.y_button, panel.hold_button):
        assert not button.property("emphasis")
        button.click()
        assert button.property("flash")
        deadline = time.monotonic() + 1
        while button.property("flash") and time.monotonic() < deadline:
            QTest.qWait(20)
        assert button.property("flash") is False
        button.click()
        deadline = time.monotonic() + 1
        while button.property("flash") and time.monotonic() < deadline:
            QTest.qWait(20)
        assert button.property("flash") is False
    assert panel._y_mode == "fit"
    assert panel._hold is False


def test_toggle_labels_describe_next_action_and_pause_holds_rendered_data(rendered_panel):
    _application, panel = rendered_panel
    assert panel.hold_button.text() == "暂停"
    assert panel.y_button.text() == "纵轴手动"
    before = panel.curves["voltage_v"].xData.copy()
    panel.hold_button.click()
    assert panel._hold is True
    assert panel.hold_button.text() == "开始"
    panel.add_sample(Sample(31, 5.03, 0, 0, 20, 25, False, True))
    panel._on_frame()
    assert panel.curves["voltage_v"].xData.tolist() == before.tolist()
    assert panel._active_count() == 3
    panel.hold_button.click()
    assert panel._hold is False
    assert panel.hold_button.text() == "暂停"
    panel._on_frame()
    assert panel.curves["voltage_v"].xData[-1] == 31
    panel.y_button.click()
    assert panel._y_mode == "manual"
    assert panel.y_button.text() == "纵轴自动"
    panel.y_button.click()
    assert panel._y_mode == "fit"
    assert panel.y_button.text() == "纵轴手动"
    panel.y_button.click()
    panel.fit_button.click()
    assert panel._y_mode == "fit"
    assert panel.y_button.text() == "纵轴手动"


def test_live_range_scrolls_between_samples_without_reloading_curve_data(rendered_panel, monkeypatch):
    _application, panel = rendered_panel
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now)
    panel.clear()
    panel.add_sample(Sample(0, 5, 1, 5, 19, 25, False, True))
    now += 30
    panel.add_sample(Sample(30, 5.02, 1, 5.02, 19, 25, False, True))
    panel._on_frame()
    curve = panel.curves["voltage_v"]
    samples = curve.xData
    assert panel._master().viewRange()[0] == pytest.approx([0, 30])

    for step in range(1, 4):
        now += 0.016
        panel._on_frame()
        assert panel._master().viewRange()[0] == pytest.approx([step * 0.016, 30 + step * 0.016])
        assert curve.xData is samples

    now += 0.052
    panel.add_sample(Sample(30.1, 5.03, 1, 5.03, 19, 25, False, True))
    panel._on_frame()
    assert panel._master().viewRange()[0] == pytest.approx([0.1, 30.1])
    assert curve.xData[-1] == 30.1

    now += 1
    panel._on_frame()
    stopped_range = panel._master().viewRange()[0]
    now += 1
    panel._on_frame()
    assert panel._master().viewRange()[0] == stopped_range


@pytest.mark.parametrize("stop_following", ["pause", "pan"])
def test_live_range_stays_fixed_when_following_stops(rendered_panel, monkeypatch, stop_following):
    _application, panel = rendered_panel
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now)
    panel.clear()
    panel.add_sample(Sample(30, 5, 1, 5, 19, 25, False, True))
    panel._on_frame()
    if stop_following == "pause":
        panel.hold_button.click()
    else:
        panel._master().sigRangeChangedManually.emit([True, False])
    now += 0.05
    panel._on_frame()
    assert panel._master().viewRange()[0] == pytest.approx([0, 30])


def test_chart_menu_has_measurement_actions_and_no_plotting_internals(rendered_panel):
    from PySide6.QtWidgets import QMenu
    _application, panel = rendered_panel
    menu = QMenu()
    panel.populate_plot_menu(menu)
    items = {action.text(): action for action in menu.actions()}
    assert {"重置视图", "暂停绘图", "纵轴自动缩放", "曲线布局", "显示曲线", "显示网格", "测量游标", "导出数据…"} <= items.keys()
    assert not {"X axis", "Y axis", "Mouse Mode", "View All", "Export...", "Delete"} & items.keys()
    items["显示网格"].trigger()
    assert panel._grid_visible is False
    assert panel._plots[0].getAxis("left").grid is False
    cursors = {action.text(): action for action in items["测量游标"].menu().actions()}
    positions = list(panel._cursor_xs)
    cursors["显示测量游标"].trigger()
    assert not panel._c1[0].isVisible()
    assert not any(mark.isVisible() for mark in panel._cursor_marks.values())
    cursors["显示测量游标"].trigger()
    assert panel._c1[0].isVisible()
    assert panel._cursor_xs == positions
    assert all(mark.isVisible() for mark in panel._cursor_marks.values())
    cursors["定位 C1 / C2"].trigger()
    assert panel._cursor_xs == pytest.approx([10, 20])
    cursors["复制测量结果"].trigger()
    assert "C1" in QApplication.clipboard().text()
    assert "Δt=10.000 s" in QApplication.clipboard().text()


def test_cursor_drag_moves_guide_before_refreshing_measurements(rendered_panel, monkeypatch):
    _application, panel = rendered_panel
    updates = []
    monkeypatch.setattr(panel, "_update_cursor_marks", lambda: updates.append(True))
    panel._move_cursor_to(0, 12)
    expected_x = panel._plots[0].vb.mapViewToScene(QPointF(12, 0)).x()
    assert panel._c1[0].pos().x() == pytest.approx(expected_x)
    assert panel._cursor_xs[0] == 12
    assert not updates
    panel._finish_cursor_drag()
    assert updates == [True]


def test_ring_cursor_interpolation_does_not_copy_recording(monkeypatch):
    import app.panels.plot_panel as module
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(module, "_CAPACITY", 8)
    panel = PlotPanel()
    panel._timer.stop()
    for index in range(10):
        panel.add_sample(Sample(index, index * 2, index, 0, 19, 25, False, True))
    monkeypatch.setattr(panel, "_active_rows", lambda: pytest.fail("cursor lookup must not copy/reorder all samples"))
    assert panel._curve_at("voltage_v", 1) is None
    assert panel._curve_at("voltage_v", 2) == (2, 4)
    assert panel._curve_at("voltage_v", 5.5) == (5.5, 11)
    assert panel._curve_at("voltage_v", 9) == (9, 18)
    panel.close()
