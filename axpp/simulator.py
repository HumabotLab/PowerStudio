"""按 AX PP300 帧应答的仿真电源。

live=False 时查询应答固定为协议示例，只跟随输出开关位。
live=True 时输出打开后回读电压跟随设定电压，空载电流为 0。
"""

from __future__ import annotations

import math
import time

from axpp.errors import ProtocolError
from axpp.protocol import (
    HEADER,
    TAIL,
    Command,
    Status,
    encode_status,
    list_command,
    parse_status,
)

EXAMPLE = bytes.fromhex("A5881300000000B407250100017D5A")


class Simulator:
    def __init__(self, live: bool = True) -> None:
        self.live = live
        self._rx = bytearray()
        self._tx = bytearray()
        self.output_on = True
        self.vset = 5.0
        self.iset = 0.0
        self.input_voltage_v = 19.72
        self.temperature_c = 29.3
        self._opened = False

    def open(self) -> None:
        self._opened = True

    def close(self) -> None:
        self._opened = False
        self._rx.clear()
        self._tx.clear()

    def write(self, data: bytes) -> None:
        if not self._opened:
            return
        self._rx.extend(data)
        self._drain()

    def read(self, size: int, timeout: float) -> bytes:
        if not self._opened:
            return b""
        deadline = time.perf_counter() + max(0.0, timeout)
        while not self._tx and time.perf_counter() < deadline:
            time.sleep(0.005)
        if not self._tx:
            return b""
        count = min(size, len(self._tx))
        out = bytes(self._tx[:count])
        del self._tx[:count]
        return out

    def reset_input_buffer(self) -> None:
        self._tx.clear()

    def _drain(self) -> None:
        while True:
            if not self._rx:
                return
            if self._rx[0] != HEADER:
                del self._rx[0]
                continue
            if len(self._rx) < 6:
                return
            frame = bytes(self._rx[:6])
            if frame[5] != TAIL or ((frame[1] + frame[2] + frame[3]) & 0xFF) != frame[4]:
                del self._rx[0]
                continue
            del self._rx[:6]
            self._handle(frame)

    def _handle(self, frame: bytes) -> None:
        command = frame[1]
        raw = frame[2] | (frame[3] << 8)
        if command == Command.QUERY:
            self._tx.extend(self._status_frame())
            return
        try:
            self._apply(command, raw)
        except ProtocolError:
            return
        self._tx.append(0x01)

    def _apply(self, command: int, raw: int) -> None:
        if command == Command.VSET:
            self.vset = raw / 100
        elif command == Command.ISET:
            self.iset = raw / 100
        elif command == Command.OUTPUT:
            if raw not in (0, 1):
                raise ProtocolError("输出开关无效")
            self.output_on = raw == 1
        elif command == Command.LIST_SELECT:
            if not 0 <= raw <= 4:
                raise ProtocolError("列表号无效")
        elif command in (Command.OVP, Command.OCP, Command.DELAY, Command.REV, Command.OPP, Command.OTP):
            return
        else:
            # 列表字段：合法标识直接应答，仿真器不保存 5 组内容。
            for index in range(5):
                for offset in range(6):
                    if command == list_command(index, offset):
                        return
            raise ProtocolError("仿真器不认识该标识")

    def _status_frame(self) -> bytes:
        if not self.live:
            frame = bytearray(EXAMPLE)
            frame[12] = 1 if self.output_on else 0
            frame[13] = sum(frame[1:13]) & 0xFF
            return bytes(frame)
        if self.output_on:
            wiggle = 0.008 * math.sin(time.perf_counter() * 2.0)
            voltage = max(0.0, self.vset + wiggle)
            current = 0.0
            power = 0.0
        else:
            voltage = 0.0
            current = 0.0
            power = 0.0
        status = Status(
            voltage_v=voltage,
            current_a=current,
            power_w=power,
            input_voltage_v=self.input_voltage_v,
            temperature_c=self.temperature_c,
            constant_current=False,
            output_on=self.output_on,
        )
        frame = encode_status(status)
        parse_status(frame)
        return frame
