"""AX PP300 / PP330S 串口帧编解码。

设定帧 6 字节：A5 标识 数据低 数据高 校验 5A。
校验 = (标识 + 数据低 + 数据高) & 0xFF。
查询应答 15 字节，校验 = 帧头之后、校验字节之前的 12 字节之和 & 0xFF。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import IntEnum

from axpp.errors import ProtocolError

HEADER = 0xA5
TAIL = 0x5A
ACK = 0x01
SET_FRAME_LEN = 6
STATUS_FRAME_LEN = 15


class Command(IntEnum):
    VSET = 0x00
    ISET = 0x01
    OVP = 0x02
    OCP = 0x03
    DELAY = 0x04
    REV = 0x05
    OPP = 0x06
    OTP = 0x07
    OUTPUT = 0x08
    LIST_SELECT = 0x09
    QUERY = 0xFF


LIST_BASE = 0x0A
LIST_STRIDE = 0x10
LIST_COUNT = 5
LIST_FIELD_COUNT = 6

# 关断时间高字节：0 秒，1 分，2 时。秒/分上限按协议暂定。
SHUTDOWN_LIMITS = {0: 99, 1: 60, 2: 99}

_SCALE_10MV = (
    Command.VSET,
    Command.OVP,
)
_SCALE_10MA = (
    Command.ISET,
    Command.OCP,
)


@dataclass(frozen=True)
class Status:
    voltage_v: float
    current_a: float
    power_w: float
    input_voltage_v: float
    temperature_c: float
    constant_current: bool
    output_on: bool


def encode_set(command: int, raw_value: int) -> bytes:
    """生成 6 字节设定帧。raw_value 为协议原始整数。"""
    command = int(command)
    raw_value = int(raw_value)
    if not 0 <= command <= 0xFF:
        raise ProtocolError("标识超出 1 字节")
    if not 0 <= raw_value <= 0xFFFF:
        raise ProtocolError("数据超出 16 位")
    low = raw_value & 0xFF
    high = (raw_value >> 8) & 0xFF
    checksum = (command + low + high) & 0xFF
    return bytes((HEADER, command, low, high, checksum, TAIL))


def encode_query() -> bytes:
    """查询帧。数据域按方案暂定为 00 00。"""
    return encode_set(Command.QUERY, 0)


def encode_status(status: Status) -> bytes:
    """把运行量编成 15 字节查询应答，供仿真器使用。"""
    body = bytearray()
    body += _u16(round(status.voltage_v * 1000))
    body += _u16(round(status.current_a * 1000))
    body += _u16(round(status.power_w * 100))
    body += _u16(round(status.input_voltage_v * 100))
    body += _u16(round(status.temperature_c * 10))
    body.append(1 if status.constant_current else 0)
    body.append(1 if status.output_on else 0)
    checksum = sum(body) & 0xFF
    return bytes((HEADER, *body, checksum, TAIL))


def parse_ack(data: bytes) -> bool:
    """设定成功时应答单字节 0x01。"""
    return data == bytes((ACK,))


def parse_status(frame: bytes) -> Status:
    """解析 15 字节查询应答。失败时抛出 ProtocolError。"""
    if len(frame) != STATUS_FRAME_LEN:
        raise ProtocolError("查询应答长度不是 15 字节")
    if frame[0] != HEADER:
        raise ProtocolError("查询应答帧头不对")
    if frame[14] != TAIL:
        raise ProtocolError("查询应答帧尾不对")
    expect = sum(frame[1:13]) & 0xFF
    if frame[13] != expect:
        raise ProtocolError("查询应答校验失败")
    mode = frame[11]
    output = frame[12]
    if mode not in (0, 1) or output not in (0, 1):
        raise ProtocolError("模式或输出开关字节无效")
    return Status(
        voltage_v=_u16_at(frame, 1) / 1000,
        current_a=_u16_at(frame, 3) / 1000,
        power_w=_u16_at(frame, 5) / 100,
        input_voltage_v=_u16_at(frame, 7) / 100,
        temperature_c=_u16_at(frame, 9) / 10,
        constant_current=mode == 1,
        output_on=output == 1,
    )


def try_parse_status_stream(buffer: bytes) -> tuple[Status | None, bytes]:
    """从字节流里拆出一帧查询应答。前面的杂字节会被跳过。"""
    data = bytearray(buffer)
    while len(data) >= STATUS_FRAME_LEN:
        if data[0] != HEADER:
            del data[0]
            continue
        frame = bytes(data[:STATUS_FRAME_LEN])
        if frame[-1] != TAIL:
            del data[0]
            continue
        try:
            status = parse_status(frame)
        except ProtocolError:
            del data[0]
            continue
        del data[:STATUS_FRAME_LEN]
        return status, bytes(data)
    return None, bytes(data)


def list_command(index: int, offset: int) -> int:
    """参数列表标识。index 为 0–4，offset 为 0–5。"""
    index = int(index)
    offset = int(offset)
    if not 0 <= index < LIST_COUNT:
        raise ProtocolError("列表号超出 0–4")
    if not 0 <= offset < LIST_FIELD_COUNT:
        raise ProtocolError("列表字段偏移无效")
    return LIST_BASE + index * LIST_STRIDE + offset


def engineering_to_raw(command: int, value) -> int:
    """工程值转协议整数，含范围检查。关断时间的 value 为 (数值, 单位)。"""
    command = int(command)
    if command == Command.OPP:
        return _opp_raw(value)
    if command == Command.OTP:
        return _otp_raw(value)
    if command == Command.OUTPUT:
        raw = int(value)
        if raw not in (0, 1):
            raise ProtocolError("输出开关只能是 0 或 1")
        return raw
    if command == Command.LIST_SELECT:
        raw = int(value)
        if not 0 <= raw <= 4:
            raise ProtocolError("列表号超出 0–4")
        return raw
    if command == Command.QUERY:
        return 0
    offset = _list_offset(command)
    if offset is not None:
        return _list_field_raw(offset, value)
    if command in (Command.VSET, Command.OVP):
        maximum = 30.00 if command == Command.VSET else 30.50
        return _step_raw(value, 0, maximum, 0.01, "电压")
    if command in (Command.ISET, Command.OCP):
        maximum = 10.10 if command == Command.ISET else 10.50
        return _step_raw(value, 0, maximum, 0.01, "电流")
    if command in (Command.DELAY, Command.REV):
        return _step_raw(value, 0, 9999, 1, "时间")
    raise ProtocolError(f"未知标识 0x{command:02X}")


def snap_engineering(command: int, value: float) -> float:
    """把输入夹到协议步进。返回夹紧后的工程值。"""
    command = int(command)
    if command == Command.OPP:
        snapped = _nearest(float(value), 10, 310, 10)
        return float(snapped)
    if command == Command.OTP:
        return float(_nearest(float(value), 60, 100, 10))
    if command in (Command.VSET,):
        return _nearest(float(value), 0, 30.00, 0.01)
    if command == Command.OVP:
        return _nearest(float(value), 0, 30.50, 0.01)
    if command == Command.ISET:
        return _nearest(float(value), 0, 10.10, 0.01)
    if command == Command.OCP:
        return _nearest(float(value), 0, 10.50, 0.01)
    if command in (Command.DELAY, Command.REV):
        return float(_nearest(float(value), 0, 9999, 1))
    offset = _list_offset(command)
    if offset == 0:
        return _nearest(float(value), 0, 30.00, 0.01)
    if offset == 1:
        return _nearest(float(value), 0, 10.10, 0.01)
    if offset == 2:
        return _nearest(float(value), 0, 30.50, 0.01)
    if offset == 3:
        return _nearest(float(value), 0, 10.50, 0.01)
    if offset == 4:
        return _nearest(float(value), 0, 10.00, 0.01)
    raise ProtocolError(f"标识 0x{command:02X} 不能按步进夹紧")


def _list_offset(command: int) -> int | None:
    if command < LIST_BASE:
        return None
    delta = command - LIST_BASE
    group, offset = divmod(delta, LIST_STRIDE)
    if group >= LIST_COUNT or offset >= LIST_FIELD_COUNT:
        return None
    if LIST_BASE + group * LIST_STRIDE + offset != command:
        return None
    return offset


def _list_field_raw(offset: int, value) -> int:
    if offset == 0:
        return _step_raw(value, 0, 30.00, 0.01, "列表电压")
    if offset == 1:
        return _step_raw(value, 0, 10.10, 0.01, "列表电流")
    if offset == 2:
        return _step_raw(value, 0, 30.50, 0.01, "列表过压")
    if offset == 3:
        return _step_raw(value, 0, 10.50, 0.01, "列表过流")
    if offset == 4:
        return _step_raw(value, 0, 10.00, 0.01, "关断电流")
    if offset == 5:
        return _shutdown_raw(value)
    raise ProtocolError("列表字段偏移无效")


def _shutdown_raw(value) -> int:
    try:
        magnitude, unit = value
    except (TypeError, ValueError) as exc:
        raise ProtocolError("关断时间需要数值和单位") from exc
    unit = int(unit)
    if unit not in SHUTDOWN_LIMITS:
        raise ProtocolError("关断时间单位无效")
    magnitude = int(magnitude)
    if not 0 <= magnitude <= SHUTDOWN_LIMITS[unit]:
        raise ProtocolError("关断时间超出范围")
    return magnitude | (unit << 8)


def _otp_raw(value) -> int:
    snapped = _nearest(float(value), 60, 100, 10)
    if abs(snapped - float(value)) > 0.1:
        raise ProtocolError("过温保护超出范围或不符合步进")
    return int(round(snapped / 10))


def _opp_raw(value) -> int:
    watts = float(value)
    raw = (watts - 10) / 10
    if raw < 0 or raw > 30 or abs(raw - round(raw)) > 1e-6:
        raise ProtocolError("过功率保护必须是 10 W 到 310 W 之间的 10 W 整数档")
    return int(round(raw))


def _step_raw(value, minimum, maximum, step, name: str) -> int:
    number = float(value)
    snapped = _nearest(number, minimum, maximum, step)
    if abs(snapped - number) > step * 0.01:
        raise ProtocolError(f"{name}超出范围或不符合步进")
    if step >= 1:
        return int(round(snapped / step)) if minimum == 0 else int(round((snapped - minimum) / step))
    # 0.01 的电压/电流：原始值 = 工程值 / 0.01
    return int(round(snapped / step))


def _nearest(value: float, minimum: float, maximum: float, step: float) -> float:
    if step <= 0:
        raise ProtocolError("步进无效")
    clamped = min(maximum, max(minimum, value))
    steps = int(math.floor((clamped - minimum) / step + 0.5))
    snapped = minimum + steps * step
    if snapped > maximum:
        snapped = maximum
    if step >= 1:
        return float(int(round(snapped)))
    return round(snapped, 2)


def _u16(value: int) -> bytes:
    if not 0 <= value <= 0xFFFF:
        raise ProtocolError("应答字段超出 16 位")
    return bytes((value & 0xFF, (value >> 8) & 0xFF))


def _u16_at(frame: bytes, index: int) -> int:
    return frame[index] | (frame[index + 1] << 8)
