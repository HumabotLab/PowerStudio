"""Power Studio 入口。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication
from loguru import logger

if not getattr(sys, "frozen", False):
    _ROOT = Path(__file__).resolve().parents[1]
    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))

from app.mainwindow import APP_TITLE, APP_VERSION, MainWindow, load_settings
from axpp.device import DeviceService


def main(argv: list[str] | None = None) -> int:
    _set_windows_app_id()
    args = list(sys.argv if argv is None else argv)
    debug = "--debug" in args
    data_dir = _data_dir()
    logger.remove()
    if sys.stderr is not None:
        logger.add(sys.stderr, level="DEBUG" if debug else "INFO")
    if debug:
        logger.add(data_dir / "digital_power_studio.log", level="DEBUG", rotation="2 MB")

    application = QApplication(args)
    application.setApplicationName(APP_TITLE)
    application.setApplicationDisplayName("")
    application.setApplicationVersion(APP_VERSION)
    application.setWindowIcon(QIcon(str(_icon_path())))
    application.setStyle("Fusion")
    application.setFont(_font())

    settings_path = data_dir / "settings.json"
    window = MainWindow(load_settings(settings_path), DeviceService(), settings_path)
    window.show()
    return application.exec()


def _data_dir() -> Path:
    """开发时写在工程目录。安装后的程序写到本机用户目录，避免装到 Program Files 后无法保存。"""
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parents[1]
    folder = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Power Studio"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _set_windows_app_id() -> None:
    """让任务栏使用本程序的图标，而不是 python.exe 的图标。"""
    if sys.platform != "win32":
        return
    import ctypes

    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DigPower.PowerStudio.AXPP330S")


def _icon_path() -> Path:
    sibling = Path(__file__).resolve().with_name("icon.ico")
    if sibling.exists():
        return sibling
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "app" / "icon.ico"
    return sibling


def _font() -> QFont:
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(13)
    if not font.exactMatch():
        font = QFont("Microsoft YaHei")
        font.setPixelSize(13)
    return font


if __name__ == "__main__":
    raise SystemExit(main())
