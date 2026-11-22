"""串口事务线程。同一时刻只处理一条设定或查询。"""

from __future__ import annotations

import queue
import threading
import time
from typing import Callable

from loguru import logger

from axpp.errors import ProtocolError, TransportError
from axpp.protocol import Command, Status, encode_query, encode_set, try_parse_status_stream
from axpp.simulator import Simulator
from axpp.transport import SerialTransport

QUERY_TIMEOUT_S = 0.3
SET_TIMEOUT_S = 0.3
POLL_INTERVAL_S = 0.1
QUERY_ATTEMPTS = 3
SET_ATTEMPTS = 2

StatusCallback = Callable[[Status], None]
LinkCallback = Callable[[bool, str], None]
WriteCallback = Callable[[str, bool, str], None]
BusyCallback = Callable[[bool], None]
LatencyCallback = Callable[[float], None]
NoticeCallback = Callable[[str, str], None]


class DeviceService:
    def __init__(self) -> None:
        self.on_status: StatusCallback = lambda _status: None
        self.on_link: LinkCallback = lambda _ok, _message: None
        self.on_write_done: WriteCallback = lambda _label, _ok, _detail: None
        self.on_busy: BusyCallback = lambda _busy: None
        self.on_latency: LatencyCallback = lambda _ms: None
        self.on_notice: NoticeCallback = lambda _text, _level: None
        self._commands: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="axpp-io", daemon=True)
        self._transport = None
        self._next_poll = 0.0
        self._poll_interval = POLL_INTERVAL_S
        self._fail_notified = False

    def start(self) -> None:
        if not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="axpp-io", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._commands.put(("stop",))
        if self._thread.is_alive():
            self._thread.join(timeout=2)

    def connect(self, port: str, baud: int, simulator: Simulator | None = None) -> None:
        self._commands.put(("connect", port, baud, simulator))

    def disconnect(self) -> None:
        self._commands.put(("disconnect",))

    def write_raw(self, command: int, raw_value: int, label: str) -> None:
        self._commands.put(("set", int(command), int(raw_value), label))

    def set_poll_hz(self, hz: float) -> None:
        rate = min(50.0, max(10.0, float(hz)))
        self._poll_interval = 1.0 / rate

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                item = self._commands.get(timeout=0.02)
            except queue.Empty:
                item = None
            try:
                if item is not None:
                    self._handle(item)
                elif self._transport is not None and time.perf_counter() >= self._next_poll:
                    self._query(notify=True)
                    self._next_poll = time.perf_counter() + self._poll_interval
            except Exception:
                logger.exception("设备线程异常")
                self._shutdown_link("通信中断")

    def _handle(self, item: tuple) -> None:
        kind = item[0]
        if kind == "stop":
            self._close_transport()
            self._stop.set()
        elif kind == "connect":
            _, port, baud, simulator = item
            self._connect(port, baud, simulator)
        elif kind == "disconnect":
            self._shutdown_link("")
        elif kind == "set":
            _, command, raw_value, label = item
            self._set(command, raw_value, label)

    def _connect(self, port: str, baud: int, simulator: Simulator | None) -> None:
        self._close_transport()
        try:
            if simulator is not None:
                simulator.open()
                self._transport = simulator
            else:
                transport = SerialTransport()
                transport.open(port, baud)
                self._transport = transport
            if not self._query(notify=False):
                if self._transport is not None:
                    self._close_transport()
                    self._emit(self.on_link, False, "没有收到电源的查询应答")
                return
            self._fail_notified = False
            self._next_poll = time.perf_counter() + self._poll_interval
            self._emit(self.on_link, True, "")
        except (TransportError, OSError) as exc:
            self._close_transport()
            self._emit(self.on_link, False, str(exc))

    def _shutdown_link(self, message: str) -> None:
        self._close_transport()
        self._emit(self.on_link, False, message)

    def _close_transport(self) -> None:
        transport = self._transport
        self._transport = None
        if transport is not None:
            try:
                transport.close()
            except Exception:
                logger.exception("关闭传输失败")

    def _set(self, command: int, raw_value: int, label: str) -> None:
        if self._transport is None:
            self._emit(self.on_write_done, label, False, "未连接")
            return
        self._emit(self.on_busy, True)
        detail = "超时"
        try:
            frame = encode_set(command, raw_value)
            for _ in range(SET_ATTEMPTS):
                try:
                    self._transport.reset_input_buffer()
                    logger.debug("TX {}", frame.hex(" "))
                    self._transport.write(frame)
                    self._read_ack(SET_TIMEOUT_S)
                    self._emit(self.on_write_done, label, True, "0x01")
                    self._next_poll = 0
                    return
                except (TimeoutError, ProtocolError, TransportError) as exc:
                    detail = "超时" if isinstance(exc, TimeoutError) else str(exc)
                    logger.warning("{} 写入失败：{}", label, detail)
                    self._safe_flush()
            self._emit(self.on_write_done, label, False, detail)
        finally:
            self._emit(self.on_busy, False)

    def _query(self, notify: bool) -> bool:
        if self._transport is None:
            return False
        detail = "超时"
        frame = encode_query()
        for _ in range(QUERY_ATTEMPTS):
            try:
                self._transport.reset_input_buffer()
                started = time.perf_counter()
                logger.debug("TX {}", frame.hex(" "))
                self._transport.write(frame)
                status = self._read_status(QUERY_TIMEOUT_S)
                elapsed = (time.perf_counter() - started) * 1000
                self._fail_notified = False
                self._emit(self.on_latency, elapsed)
                self._emit(self.on_status, status)
                return True
            except (TimeoutError, ProtocolError, TransportError) as exc:
                detail = "超时" if isinstance(exc, TimeoutError) else str(exc)
                self._safe_flush()
                if isinstance(exc, TransportError):
                    logger.warning("查询失败：{}", detail)
                    self._shutdown_link("上位机已断开，设备输出状态未知")
                    return False
        logger.warning("查询失败：{}", detail)
        if notify and not self._fail_notified:
            self._fail_notified = True
            self._emit(self.on_notice, "反馈中断", "error")
        return False

    def _read_ack(self, timeout: float) -> None:
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            chunk = self._transport.read(1, min(0.05, deadline - time.perf_counter()))
            if not chunk:
                continue
            if chunk == bytes((0x01,)):
                logger.debug("RX 01")
                return
            raise ProtocolError(f"应答 0x{chunk[0]:02X}")
        raise TimeoutError("超时")

    def _read_status(self, timeout: float) -> Status:
        deadline = time.perf_counter() + timeout
        pending = b""
        while time.perf_counter() < deadline:
            chunk = self._transport.read(64, min(0.05, deadline - time.perf_counter()))
            if chunk:
                pending += chunk
                status, pending = try_parse_status_stream(pending)
                if status is not None:
                    logger.debug("RX status {:.3f} V", status.voltage_v)
                    return status
        raise TimeoutError("超时")

    def _safe_flush(self) -> None:
        if self._transport is None:
            return
        try:
            self._transport.reset_input_buffer()
        except TransportError:
            pass

    def _emit(self, callback, *args) -> None:
        try:
            callback(*args)
        except Exception:
            logger.exception("界面回调失败")


def command_is_output(command: int) -> bool:
    return int(command) == int(Command.OUTPUT)
