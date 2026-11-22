import time

import pytest

from axpp.device import DeviceService
from axpp.errors import ProtocolError
from axpp.protocol import (
    Command,
    encode_query,
    encode_set,
    engineering_to_raw,
    list_command,
    parse_ack,
    parse_status,
    try_parse_status_stream,
)
from axpp.simulator import EXAMPLE, Simulator


def test_set_voltage_10v():
    raw = engineering_to_raw(Command.VSET, 10.00)
    assert raw == 1000
    assert encode_set(Command.VSET, raw) == bytes.fromhex("A500E803EB5A")


def test_output_on():
    raw = engineering_to_raw(Command.OUTPUT, 1)
    assert encode_set(Command.OUTPUT, raw) == bytes.fromhex("A5080100095A")


def test_list_shutdown_examples():
    command = list_command(0, 5)
    raw = engineering_to_raw(command, (5, 1))
    assert command == 0x0F
    assert encode_set(command, raw) == bytes.fromhex("A50F0501155A")

    command = list_command(1, 5)
    raw = engineering_to_raw(command, (5, 2))
    assert command == 0x1F
    assert encode_set(command, raw) == bytes.fromhex("A51F0502265A")


def test_query_frame():
    assert encode_query() == bytes.fromhex("A5FF0000FF5A")


def test_status_example():
    frame = bytes.fromhex("A5881300000000B407250100017D5A")
    status = parse_status(frame)
    assert status.voltage_v == pytest.approx(5.000)
    assert status.current_a == pytest.approx(0)
    assert status.power_w == pytest.approx(0)
    assert status.input_voltage_v == pytest.approx(19.72)
    assert status.temperature_c == pytest.approx(29.3)
    assert status.constant_current is False
    assert status.output_on is True


def test_status_rejects_bad_tail_and_checksum():
    frame = bytearray.fromhex("A5881300000000B407250100017D5A")
    bad_tail = bytearray(frame)
    bad_tail[-1] = 0x00
    with pytest.raises(ProtocolError):
        parse_status(bytes(bad_tail))
    bad_sum = bytearray(frame)
    bad_sum[13] ^= 0xFF
    with pytest.raises(ProtocolError):
        parse_status(bytes(bad_sum))


def test_protection_raw_values():
    assert engineering_to_raw(Command.OTP, 80) == 8
    assert engineering_to_raw(Command.OPP, 10) == 0
    assert engineering_to_raw(Command.OPP, 310) == 30
    with pytest.raises(ProtocolError):
        engineering_to_raw(Command.VSET, 30.01)
    with pytest.raises(ProtocolError):
        engineering_to_raw(Command.OPP, 320)
    with pytest.raises(ProtocolError):
        engineering_to_raw(Command.LIST_SELECT, 5)
    with pytest.raises(ProtocolError):
        list_command(5, 0)


def test_ack_and_sticky_status():
    assert parse_ack(b"\x01") is True
    assert parse_ack(b"\x00") is False
    frame = bytes.fromhex("A5881300000000B407250100017D5A")
    status, rest = try_parse_status_stream(b"\x01" + frame + b"\x00")
    assert status is not None
    assert status.voltage_v == pytest.approx(5)
    assert rest == b"\x00"


def test_simulator_example_and_output_bit():
    sim = Simulator(live=False)
    sim.open()
    sim.write(encode_query())
    assert sim.read(32, 0.2) == EXAMPLE
    sim.write(encode_set(Command.OUTPUT, 0))
    assert sim.read(1, 0.2) == b"\x01"
    sim.write(encode_query())
    frame = sim.read(32, 0.2)
    status = parse_status(frame)
    assert status.output_on is False
    assert status.voltage_v == pytest.approx(5)


def test_device_reads_simulator():
    service = DeviceService()
    statuses = []
    linked = []
    writes = []
    service.on_status = statuses.append
    service.on_link = lambda ok, message: linked.append((ok, message))
    service.on_write_done = lambda label, ok, detail: writes.append((label, ok, detail))
    service.start()
    try:
        service.connect("仿真器", 115200, Simulator(live=True))
        deadline = time.time() + 2
        while time.time() < deadline and not statuses:
            time.sleep(0.02)
        assert linked and linked[-1][0] is True
        assert statuses[-1].output_on is True
        assert statuses[-1].voltage_v == pytest.approx(5, abs=0.02)
        service.write_raw(Command.VSET, engineering_to_raw(Command.VSET, 10), "设定电压")
        deadline = time.time() + 2
        while time.time() < deadline and not writes:
            time.sleep(0.02)
        assert writes[-1] == ("设定电压", True, "0x01")
        deadline = time.time() + 2
        while time.time() < deadline and statuses[-1].voltage_v < 9.5:
            time.sleep(0.02)
        assert statuses[-1].voltage_v == pytest.approx(10, abs=0.05)
    finally:
        service.close()
