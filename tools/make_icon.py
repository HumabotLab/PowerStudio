"""用 doc/NewICON.png 生成软件图标，并去掉不透明的深色底。"""

from __future__ import annotations

import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QImage, QPainter

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "doc" / "NewICON.png"
DEST = ROOT / "app" / "icon.ico"
PREVIEW = ROOT / "build" / "icon-preview.png"
SIZES = (16, 20, 24, 32, 40, 48, 64, 256)


def knock_out_background(image: QImage) -> QImage:
    """原图是闪电叠在深色底上。底色没有透明通道，按与底色的差值还原成透明。"""
    source = image.convertToFormat(QImage.Format.Format_ARGB32)
    background = source.pixelColor(0, 0)
    base_r, base_g, base_b = background.red(), background.green(), background.blue()
    result = QImage(source.size(), QImage.Format.Format_ARGB32)
    result.fill(Qt.GlobalColor.transparent)
    for y in range(source.height()):
        for x in range(source.width()):
            color = source.pixelColor(x, y)
            excess_r = max(0, color.red() - base_r)
            excess_g = max(0, color.green() - base_g)
            excess_b = max(0, color.blue() - base_b)
            strength = max(excess_r, excess_g, excess_b)
            if strength < 12:
                continue
            alpha = min(255, int((strength - 8) * 2.5))
            if alpha <= 0:
                continue
            scale = 255 / strength
            color.setRed(min(255, int(excess_r * scale)))
            color.setGreen(min(255, int(excess_g * scale)))
            color.setBlue(min(255, int(excess_b * scale)))
            color.setAlpha(alpha)
            result.setPixelColor(x, y, color)
    return result


def png_bytes(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def write_ico(master: QImage, path: Path) -> None:
    images = []
    for size in SIZES:
        scaled = master.scaled(
            size,
            size,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        images.append((size, png_bytes(scaled)))
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = bytearray()
    payload = bytearray()
    for size, png in images:
        stored = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", stored, stored, 0, 0, 1, 32, len(png), offset)
        payload += png
        offset += len(png)
    path.write_bytes(header + entries + payload)


def main() -> None:
    master = QImage(str(SOURCE))
    if master.isNull():
        raise SystemExit(f"找不到图标: {SOURCE}")
    master = knock_out_background(master)
    PREVIEW.parent.mkdir(parents=True, exist_ok=True)
    check = QImage(master.width(), master.height(), QImage.Format.Format_ARGB32)
    check.fill(QColor("#1B2744"))
    painter = QPainter(check)
    painter.drawImage(0, 0, master)
    painter.end()
    check.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation).save(
        str(PREVIEW), "PNG"
    )
    write_ico(master, DEST)
    corner = master.pixelColor(0, 0)
    print(DEST, "corner alpha", corner.alpha())


if __name__ == "__main__":
    main()
