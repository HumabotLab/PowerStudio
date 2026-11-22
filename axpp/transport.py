"""串口传输。只负责打开、读写和清空，不解析协议。"""

from __future__ import annotations

import serial
from serial import SerialException
from serial.tools import list_ports

from axpp.errors import TransportError

SIMULATOR_PORT = "仿真器"


def list_serial_ports() -> list[str]:
    ports = []
    for item in list_ports.comports():
        name = item.device
        if name and name not in ports:
            ports.append(name)
    return ports


class SerialTransport:
    def __init__(self) -> None:
        self._serial: serial.Serial | None = None

    def open(self, port: str, baud: int) -> None:
        self.close()
        try:
            self._serial = serial.Serial(
                port=port,
                baudrate=int(baud),
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=0.05,
                write_timeout=0.3,
            )
        except (SerialException, OSError, ValueError) as exc:
            raise TransportError(f"无法打开 {port}：{exc}") from exc

    def close(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            except SerialException:
                pass
            self._serial = None

    def write(self, data: bytes) -> None:
        port = self._require()
        try:
            port.write(data)
            port.flush()
        except (SerialException, OSError) as exc:
            raise TransportError(f"发送失败：{exc}") from exc

    def read(self, size: int, timeout: float) -> bytes:
        port = self._require()
        try:
            port.timeout = max(0.0, timeout)
            return port.read(size)
        except (SerialException, OSError) as exc:
            raise TransportError(f"接收失败：{exc}") from exc

    def reset_input_buffer(self) -> None:
        port = self._require()
        try:
            port.reset_input_buffer()
        except (SerialException, OSError) as exc:
            raise TransportError(f"清空缓冲失败：{exc}") from exc

    def _require(self) -> serial.Serial:
        if self._serial is None or not self._serial.is_open:
            raise TransportError("串口未打开")
        return self._serial
