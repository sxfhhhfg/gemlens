"""SECS-II 编解码测试。

用到的期望字节都是按 SEMI E5 手工推导的，用来锁死格式码与长度字段的实现，
避免"看起来能跑"的编解码器在真实报文上翻车。
"""

from __future__ import annotations

import pytest

from gemlens.secs import (
    A,
    B,
    BOOLEAN,
    F4,
    I2,
    I4,
    L,
    U1,
    U4,
    Item,
    SecsDecodeError,
    SecsEncodeError,
)


def test_ascii_header_is_0x41() -> None:
    assert A("ABC").encode() == bytes.fromhex("4103414243")


def test_list_length_is_element_count_not_bytes() -> None:
    item = L(A("AB"), U4(1))
    encoded = item.encode()
    # <L [2]> = 0x01 0x02，后面是两个子项的字节（U4 头部 0xB1 + 4 字节）
    assert encoded == bytes.fromhex("0102") + bytes.fromhex("41024142") + bytes.fromhex("B10400000001")


def test_s1f13_body_matches_known_vector() -> None:
    """S1F13 的消息体：<L[2] <A[13]> <A[5]>>，现场抓包里随处可见。"""
    body = L(A("VIRTUAL-ETCH1"), A("1.0.0"))
    assert body.encode() == bytes.fromhex(
        "0102" "410d" "5649525455414c2d4554434831" "4105" "312e302e30"
    )


def test_empty_list_has_no_length_field() -> None:
    assert L().encode() == b"\x00"


def test_roundtrip_all_formats() -> None:
    body = L(
        A("hello 世界".encode("utf-8").decode("latin-1")),
        B(b"\x00\xff\x10"),
        BOOLEAN([True, False]),
        U1(255),
        U4(0, 4_294_967_295),
        I2(-1, 100),
        I4(-2_147_483_648),
        F4(0.5, -1.25),
        L(A("nested"), L()),
    )
    encoded = body.encode()
    decoded, consumed = Item.decode(encoded)
    assert consumed == len(encoded)
    assert decoded == body
    assert decoded.child(0).as_str.startswith("hello")


def test_two_byte_length_field() -> None:
    text = "x" * 300
    encoded = A(text).encode()
    assert encoded[0] == 0x42  # 0b010000 << 2 | 2
    assert int.from_bytes(encoded[1:3], "big") == 300
    assert Item.decode(encoded)[0].as_str == text


def test_truncated_item_raises() -> None:
    with pytest.raises(SecsDecodeError):
        Item.decode(bytes.fromhex("4105") + b"abc")


def test_unknown_format_code_raises() -> None:
    with pytest.raises(SecsDecodeError):
        Item.decode(b"\xff\x01\x00")


def test_ascii_rejects_non_latin1() -> None:
    with pytest.raises(SecsEncodeError):
        A("中文").encode()


def test_brief_is_compact() -> None:
    assert A("MDLN").brief() == "A'MDLN'"
    assert L(A("a"), U4(1)).brief() == "[A'a', U4[1]]"


def test_scalar_and_children() -> None:
    item = L(U4(7))
    # List 没有标量值，取标量必须报错，避免调用方静默拿到错误的默认值
    with pytest.raises(SecsEncodeError):
        _ = item.scalar
    assert item.child(0).as_int == 7
    assert U4(3).scalar == 3
