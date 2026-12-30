"""HSMS-SS 组帧测试（E37）。"""

from __future__ import annotations

import pytest

from gemlens.hsms.frame import (
    FrameBuffer,
    HsmsFrameError,
    HsmsMessage,
    linktest_req,
    select_req,
    select_rsp,
    separate_req,
)


def test_select_req_known_vector() -> None:
    assert select_req(1).encode().hex() == "0000000affff0000000000010001"


def test_select_rsp_carries_status() -> None:
    raw = select_rsp(2, status=2).encode()
    message, consumed = HsmsMessage.decode(raw)
    assert consumed == len(raw)
    assert message.stype == 2
    assert message.status == 2
    assert message.label == "Select.rsp"


def test_data_frame_roundtrip() -> None:
    original = HsmsMessage(session_id=1, stream=6, function=11, wbit=False, system_bytes=0x20, body=b"\x01\x02")
    decoded, _ = HsmsMessage.decode(original.encode())
    assert (decoded.session_id, decoded.stream, decoded.function, decoded.wbit) == (1, 6, 11, False)
    assert decoded.body == b"\x01\x02"
    assert decoded.system_bytes == 0x20


def test_wbit_bit_is_highest_bit_of_stream_byte() -> None:
    raw = HsmsMessage(session_id=0, stream=1, function=13, wbit=True, system_bytes=7).encode()
    assert raw[4 + 2] == 0x81


def test_framebuffer_handles_coalesced_and_split_frames() -> None:
    a = select_req(1).encode()
    b = linktest_req(2).encode()
    buffer = FrameBuffer()
    assert [m.label for m in buffer.feed(a + b)] == ["Select.req", "Linktest.req"]

    buffer = FrameBuffer()
    assert buffer.feed(a[:5]) == []
    assert [m.label for m in buffer.feed(a[5:])] == ["Select.req"]


def test_short_length_raises() -> None:
    with pytest.raises(HsmsFrameError):
        HsmsMessage.decode(bytes.fromhex("00000003") + b"abc")


def test_truncated_body_raises() -> None:
    with pytest.raises(HsmsFrameError):
        HsmsMessage.decode(separate_req(1).encode()[:-1])


def test_control_header_of_other_vendors_is_tolerated() -> None:
    """有的固件把控制码也写进 Header Byte 3，解析必须以 SType 为准。"""
    raw = bytes.fromhex("0000000affff0100000000010001")
    message, _ = HsmsMessage.decode(raw)
    assert message.is_control
    assert message.stype == 1
    assert message.label == "Select.req"


def test_control_message_has_no_secs_body() -> None:
    message, _ = HsmsMessage.decode(select_req(1).encode())
    with pytest.raises(HsmsFrameError):
        message.to_secs()
