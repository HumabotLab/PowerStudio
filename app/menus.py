"""Application menus for power control, chart data and sequence execution."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QMenuBar, QMessageBox

from app.icons import lucide_icon
from app.panels.sequence_panel import KIND_WAIT


def _action(menu, text, callback, shortcut=None, icon=None):
    action = menu.addAction(lucide_icon(icon), text) if icon else menu.addAction(text)
    action.triggered.connect(lambda _checked=False: callback())
    if shortcut:
        action.setShortcut(shortcut)
        action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
    return action


def install_menu(window) -> QMenuBar:
    bar = QMenuBar(window)
    bar.setObjectName("menuBar")
    bar.setNativeMenuBar(False)
    menus = {}
    for title in ("文件", "设备", "曲线", "序列", "查看", "帮助"):
        menu = bar.addMenu(title)
        menu.setObjectName("appMenu")
        menus[title] = menu
    # Keep Python wrappers alive after popups: Qt also retains these menus.
    bar._app_menus = menus
    bar._app_menu_actions = [menu.menuAction() for menu in menus.values()]
    file_menu = menus["文件"]
    _action(file_menu, "打开…", window.plot.open_file, "Ctrl+O", "list")
    save = _action(file_menu, "保存", window.plot.save_file, "Ctrl+S", "download")
    save_as = _action(file_menu, "另存为…", window.plot.save_record, "Ctrl+Shift+S")
    export = file_menu.addMenu("导出")
    _action(export, "导出数据…", window.plot.export_data, icon="download")
    _action(export, "保存曲线截图（PNG）…", window.plot.save_plot_image, icon="image")
    file_menu.addSeparator()
    start = _action(file_menu, "开始记录…",
                    lambda: window.plot.start_recording(f"AX PP330S · {window.connection.selected_port()}"), icon="activity")
    stop = _action(file_menu, "结束记录", window.plot.stop_recording, icon="square")
    live = _action(file_menu, "返回实时数据", window.plot.show_live, icon="activity")
    def sync_file():
        has_samples = window.plot._active_count() > 0
        session = window.plot._recording
        export.setEnabled(has_samples)
        save.setEnabled(has_samples or session is not None)
        save_as.setEnabled(has_samples)
        live.setEnabled(window.plot._view == "history")
        start.setEnabled(session is None)
        stop.setEnabled(session is not None and not session.stopping)
    window.plot.data_state_changed.connect(sync_file)
    file_menu.aboutToShow.connect(sync_file)
    sync_file()
    file_menu.addSeparator()
    _action(file_menu, "退出", window.close, "Ctrl+Q")

    device = menus["设备"]
    controls = window.control
    link = window.connection
    actions = {}
    actions["refresh"] = _action(device, "刷新端口", link.refresh_button.click, "F5", "refresh-cw")
    actions["connect"] = _action(device, "连接设备", lambda: _connect(window), "Ctrl+L", "plug")
    actions["disconnect"] = _action(device, "断开设备", lambda: _disconnect(window), "Ctrl+Shift+L", "unplug")
    device.addSeparator()
    actions["on"] = _action(device, "打开输出", lambda: _output(window, False), icon="power")
    actions["off"] = _action(device, "关闭输出", lambda: _output(window, True), icon="power")
    device.addSeparator()
    writes = (("set", "写入输出设定", controls.write_set), ("protect", "写入保护参数", controls.write_protect),
              ("list", "写入当前参数列表", controls.write_list), ("select", "选用当前参数列表", controls.select_button))
    for key, title, button in writes:
        actions[key] = _action(device, title, button.click, icon="pencil" if key != "select" else "check")
    device.addSeparator()
    _action(device, "设备与界面设置", lambda: window._show_page("settings"), "Ctrl+,", "settings")
    previous = None
    def sync_device(*_args):
        nonlocal previous
        state = (window._connected, link.link_button.isEnabled(), controls.output_button.isEnabled(),
                 window._output_on, *(button.isEnabled() for _key, _title, button in writes))
        if state == previous:
            return
        previous = state
        actions["connect"].setEnabled(not state[0] and state[1])
        actions["disconnect"].setEnabled(state[0] and state[1])
        actions["on"].setEnabled(state[2] and state[3] is False)
        actions["off"].setEnabled(state[2] and state[3] is True)
        for (key, _title, _button), enabled in zip(writes, state[4:]):
            actions[key].setEnabled(enabled)
    device.aboutToShow.connect(sync_device)
    for signal in (window._bridge.link_changed, window._bridge.busy_changed,
                   window._bridge.write_done, window._bridge.status_received):
        signal.connect(sync_device)
    for field in (*controls.set_fields, *controls.protect_fields, *controls.list_fields, controls.shutdown):
        field.edited.connect(sync_device)
    controls.list_combo.currentIndexChanged.connect(sync_device)
    sync_device()

    curve = menus["曲线"]
    window.plot.populate_plot_menu(curve, shortcuts=True)
    curve.aboutToShow.connect(lambda: window.plot.populate_plot_menu(curve, shortcuts=True))

    sequence_menu = menus["序列"]
    sequence = controls.sequence
    for action in (sequence.add_group_action, sequence.rename_group_action, sequence.delete_group_action):
        sequence_menu.addAction(action)
    sequence_menu.addSeparator()
    sequence_actions = []
    for title, button, icon in (
        ("添加设定步骤", sequence.add_set_button, "circle-plus"),
        ("添加打开输出步骤", sequence.add_on_button, "play"),
        ("添加关闭输出步骤", sequence.add_off_button, "square"),
        ("全选步骤", sequence.select_all_button, "square-check"),
        ("取消全选", sequence.select_none_button, "square-dashed"),
        ("删除选中步骤", sequence.delete_button, "trash"),
        ("清空序列", sequence.clear_button, "brush"),
    ):
        if title in ("全选步骤", "删除选中步骤"):
            sequence_menu.addSeparator()
        action = _action(sequence_menu, title, button.click, icon=icon)
        sequence_actions.append((action, button))
        if button is sequence.add_off_button:
            wait = _action(sequence_menu, "添加延时等待步骤", lambda: sequence.add_step(KIND_WAIT), icon="clock")
            sequence_actions.append((wait, sequence.add_set_button))
    sequence_menu.addSeparator()
    run = _action(sequence_menu, "运行选中步骤", sequence.run_button.click, icon="play")
    stop = _action(sequence_menu, "停止序列", sequence.stop_button.click, icon="square")
    def sync_sequence():
        for action, button in sequence_actions:
            action.setEnabled(button.isEnabled())
        run.setEnabled(window._connected and not window._seq_running and bool(sequence.selected_steps()))
        stop.setEnabled(window._seq_running)
    sequence_menu.aboutToShow.connect(sync_sequence)
    sync_sequence()

    view = menus["查看"]
    for index, (title, page, icon) in enumerate((
        ("控制", "control", "sliders-horizontal"), ("保护", "protect", "shield-check"),
        ("参数列表", "list", "list"), ("序列", "sequence", "layers"), ("设置", "settings", "settings"),
    ), 1):
        _action(view, title, lambda name=page: window._show_page(name), f"Ctrl+{index}", icon)
    view.addSeparator()
    sidebar = _action(view, "显示侧栏", lambda: window._set_sidebar_visible(not window._side_open), "Ctrl+B")
    sidebar.setCheckable(True)
    pin = _action(view, "窗口置顶", lambda: controls.pin_combo.setCurrentIndex(0 if window._on_top else 1))
    pin.setCheckable(True)
    full = _action(view, "全屏", lambda: window._set_full_screen(not window.isFullScreen()), "F11")
    full.setCheckable(True)
    window._full_screen_action = full
    theme = view.addMenu("主题")
    group = QActionGroup(theme)
    group.setExclusive(True)
    window._theme_actions = {}
    for title, mode in (("深色", "dark"), ("浅色", "light")):
        action = _action(theme, title, lambda name=mode: window._choose_theme(name))
        action.setCheckable(True)
        group.addAction(action)
        window._theme_actions[mode] = action
    def sync_view():
        sidebar.setChecked(window._side_open)
        pin.setChecked(window._on_top)
        full.setChecked(window.isFullScreen())
        window._theme_actions[window._theme].setChecked(True)
    view.aboutToShow.connect(sync_view)
    sync_view()

    help_menu = menus["帮助"]
    _action(help_menu, "操作说明", lambda: QMessageBox.information(window, "操作说明",
        "1. 在控制页选择端口、波特率并连接；仿真器可用于离线操作。\n"
        "2. 修改输出、保护或列表参数后，点击对应写入按钮才会发送。\n"
        "3. 开关输出使用控制页按钮或设备菜单。\n"
        "4. 曲线支持滚轮缩放时间轴、拖动平移、双击鼠标左键添加 C1/C2、拖动红线测量。\n"
        "5. 暂停绘图不改变设备输出；停止序列也不会自动关闭输出。\n"
        "6. 文件菜单可开始或结束曲线记录，打开 .pslog 或 CSV，保存记录或导出原始数据和截图。"))
    _action(help_menu, "快捷键", lambda: QMessageBox.information(window, "快捷键",
        "Ctrl+O 打开曲线数据\nCtrl+S 保存\nCtrl+Shift+S 另存为\nF5 刷新端口\n"
        "Ctrl+L：连接设备\nCtrl+Shift+L：断开设备\nF6：暂停/继续绘图\n"
        "F7：重置曲线视图\nCtrl+1…5：切换侧栏页面\nCtrl+B：显示/隐藏侧栏\n"
        "Ctrl+,：设置\nF11：全屏\nDelete：删除已选测量游标\n"
        "输入框保留 Ctrl+C / Ctrl+V / Ctrl+Z 等文本编辑快捷键。"))
    _action(help_menu, "关于", window._about)
    return bar


def _connect(window):
    if not window._connected and window.connection.link_button.isEnabled():
        window._connect()


def _disconnect(window):
    if window._connected and window.connection.link_button.isEnabled():
        window._device.disconnect()


def _output(window, current):
    if window._connected and window._output_on is current and window.control.output_button.isEnabled():
        window.control.output_button.click()
