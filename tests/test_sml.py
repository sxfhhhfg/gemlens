"""SML 解析与回写测试。"""

from __future__ import annotations

import pytest

from gemlens.secs import A, L, U4, parse_item, parse_items, parse_message
from gemlens.secs.sml import SmlParseError


def test_parse_simple_list() -> None:
    item = parse_item("<L [2] <A [3] 'abc'> <U4 [1] 1001>>")
    assert item == L(A("abc"), U4(1001))


def test_parse_ignores_wrong_length_hint() -> None:
    # 现场工具经常把长度标注写错，解析不应以它为准
    item = parse_item("<L [99] <U4 1>>")
    assert len(item) == 1


def test_parse_multiple_values() -> None:
    item = parse_item("<U4 1001 1002 1003>")
    assert item.value == [1001, 1002, 1003]


def test_parse_message_with_header() -> None:
    message = parse_message("S1F13 W\n<L [2]\n  <A [4] 'MDLN'>\n  <A [3] '1.0'>\n>")
    assert (message.stream, message.function, message.wbit) == (1, 13, True)
    assert message.body == L(A("MDLN"), A("1.0"))


def test_sml_roundtrip() -> None:
    text = "<L [2]\n  <A [3] 'a b'>\n  <L [1]\n    <U4 [1] 7>\n  >\n>"
    assert parse_item(text).to_sml() == text


def test_escaped_quotes() -> None:
    item = parse_item("<A [3] 'a\\'b'>")
    assert item.as_str == "a'b"


def test_parse_items_multiple() -> None:
    items = parse_items("<U4 1> <U4 2>")
    assert [item.as_int for item in items] == [1, 2]


def test_empty_list() -> None:
    assert parse_item("<L [0]>") == L()


def test_binary_values() -> None:
    item = parse_item("<B [2] 0x01 0x02>")
    assert item.value == b"\x01\x02"


def test_invalid_sml_raises() -> None:
    with pytest.raises(SmlParseError):
        parse_item("<L [1] <A [1] 'x'>")
    with pytest.raises(SmlParseError):
        parse_message("garbage")
