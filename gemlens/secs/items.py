"""SECS-II 数据项（SEMI E5）编解码。

SECS-II 报文体的基本单元是"数据项"（Item）。每个数据项由 1 字节头部 +
1~3 字节长度 + 负载组成：

    bit  8 7 6 5 4 3 2 1
         [ format  ] [nlb]     nlb = 长度字段占用的字节数（0~3）

注意两个容易踩错的细节（也是现场解码器最常见的 bug 来源）：

1. ``List`` 的长度字段表示**元素个数**，而其余类型的长度字段表示**字节数**。
2. 当长度为 0 时 ``nlb`` 必须为 0，头部只有 1 字节；此时不能再写长度字段。

格式码取自 E5 的 6 bit 编码表，例如 ASCII = 0b010000，因此单长度字节的
``<A [len]>`` 头部恒为 ``0x41``。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Any, Iterator

__all__ = [
    "FORMAT_CODES",
    "Item",
    "SecsDecodeError",
    "SecsEncodeError",
    "SecsError",
    "L",
    "A",
    "B",
    "BOOLEAN",
    "J",
    "I1",
    "I2",
    "I4",
    "I8",
    "U1",
    "U2",
    "U4",
    "U8",
    "F4",
    "F8",
    "decode_items",
]

#: 数据项格式码（E5 6 bit 编码）
FORMAT_CODES: dict[str, int] = {
    "L": 0b000000,
    "B": 0b001000,
    "BOOLEAN": 0b001001,
    "A": 0b010000,
    "J": 0b010001,
    "I8": 0b011000,
    "I1": 0b011001,
    "I2": 0b011010,
    "I4": 0b011100,
    "F8": 0b100000,
    "F4": 0b100100,
    "U8": 0b101000,
    "U1": 0b101001,
    "U2": 0b101010,
    "U4": 0b101100,
}

_CODE_TO_FORMAT = {code: fmt for fmt, code in FORMAT_CODES.items()}

_STRUCT_FMT: dict[str, str] = {
    "I1": ">b",
    "I2": ">h",
    "I4": ">i",
    "I8": ">q",
    "U1": ">B",
    "U2": ">H",
    "U4": ">I",
    "U8": ">Q",
    "F4": ">f",
    "F8": ">d",
}
_SIZES = {fmt: struct.calcsize(f) for fmt, f in _STRUCT_FMT.items()}

#: 除 List 外，长度字段的最大值（3 字节）
MAX_ITEM_LENGTH = 0xFF_FFFF


class SecsError(Exception):
    """SECS 编解码相关错误的基类。"""


class SecsEncodeError(SecsError):
    """无法把数据项编码为字节流。"""


class SecsDecodeError(SecsError):
    """字节流不满足 E5 数据项语法。"""

    def __init__(self, message: str, offset: int | None = None) -> None:
        super().__init__(f"{message} (offset={offset})" if offset is not None else message)
        self.offset = offset


@dataclass
class Item:
    """一个 SECS-II 数据项。

    ``value`` 的含义随 ``fmt`` 变化：

    ==========  ====================================================
    fmt         value
    ==========  ====================================================
    ``L``       ``list[Item]``
    ``A``/``J`` ``str``（解码时按 latin-1 还原，保证字节级可逆）
    ``B``       ``bytes``
    ``BOOLEAN`` ``list[bool]``
    数值类型    ``list[int]`` 或 ``list[float]``
    ==========  ====================================================
    """

    fmt: str
    value: Any = None

    def __post_init__(self) -> None:
        if self.fmt not in FORMAT_CODES:
            raise SecsEncodeError(f"未知数据项格式 {self.fmt!r}")
        self.value = _normalise(self.fmt, self.value)

    # ------------------------------------------------------------------ 构造
    @property
    def is_list(self) -> bool:
        return self.fmt == "L"

    @property
    def children(self) -> list["Item"]:
        return self.value if self.is_list else []

    @property
    def scalar(self) -> Any:
        """单值数据项的值；空数据项返回 ``None``。"""
        if self.is_list:
            raise SecsEncodeError("List 没有标量值")
        if self.fmt in ("A", "J", "B"):
            return self.value
        return self.value[0] if self.value else None

    @property
    def as_int(self) -> int:
        value = self.scalar
        if value is None:
            return 0
        return int(value)

    @property
    def as_str(self) -> str:
        value = self.value
        if isinstance(value, bytes):
            return value.decode("latin-1")
        return "" if value is None else str(value)

    def child(self, index: int) -> "Item":
        try:
            return self.value[index]
        except (IndexError, TypeError) as exc:  # pragma: no cover - 调用方错误
            raise SecsError(f"数据项 {self.brief()} 缺少第 {index} 个元素") from exc

    # ------------------------------------------------------------------ 编码
    def encode(self) -> bytes:
        fmt = self.fmt
        if fmt == "L":
            payload = b"".join(child.encode() for child in self.value)
            length = len(self.value)  # List 长度 = 元素个数
        elif fmt == "B":
            payload = bytes(self.value)
            length = len(payload)
        elif fmt == "BOOLEAN":
            payload = bytes(1 if v else 0 for v in self.value)
            length = len(payload)
        elif fmt in ("A", "J"):
            try:
                payload = self.value.encode("latin-1")
            except UnicodeEncodeError as exc:
                raise SecsEncodeError(
                    f"{fmt} 数据项只能承载单字节字符（ASCII/latin-1），收到 {self.value!r}"
                ) from exc
            length = len(payload)
        else:
            packer = _STRUCT_FMT[fmt]
            try:
                payload = b"".join(struct.pack(packer, v) for v in self.value)
            except struct.error as exc:
                raise SecsEncodeError(f"{fmt} 数据项数值越界: {exc}") from exc
            length = len(payload)
        return _encode_header(fmt, length) + payload

    # ------------------------------------------------------------------ 解码
    @classmethod
    def decode(cls, data: bytes, offset: int = 0) -> tuple["Item", int]:
        """从 ``data[offset:]`` 解析一个数据项，返回 ``(item, 新偏移)``。"""
        return _decode_item(data, offset)

    def __len__(self) -> int:
        if self.is_list:
            return len(self.value)
        if self.fmt in ("A", "J"):
            return len(self.value)
        if self.fmt == "B":
            return len(self.value)
        return len(self.value)

    # ------------------------------------------------------------------ 呈现
    def to_sml(self, indent: int = 0, step: int = 2) -> str:
        """渲染为 SML（SEMI E5 的文本表示），便于人工阅读与 diff。"""
        pad = " " * indent
        if self.fmt == "L":
            if not self.value:
                return f"{pad}<L [0]>"
            inner = "\n".join(child.to_sml(indent + step, step) for child in self.value)
            return f"{pad}<L [{len(self.value)}]\n{inner}\n{pad}>"
        if self.fmt in ("A", "J"):
            return f"{pad}<{self.fmt} [{len(self.value)}] {_quote(self.value)}>"
        if self.fmt == "B":
            body = " ".join(f"0x{b:02X}" for b in self.value)
            return f"{pad}<B [{len(self.value)}]{' ' + body if body else ''}>"
        if self.fmt == "BOOLEAN":
            body = " ".join("TRUE" if v else "FALSE" for v in self.value)
            return f"{pad}<BOOLEAN [{len(self.value)}]{' ' + body if body else ''}>"
        body = " ".join(_number(v) for v in self.value)
        return f"{pad}<{self.fmt} [{len(self.value)}]{' ' + body if body else ''}>"

    def brief(self, max_items: int = 6) -> str:
        """单行摘要，用于消息列表等空间受限的地方。"""
        if self.fmt == "L":
            parts = [child.brief(max_items) for child in self.value[:max_items]]
            suffix = ", …" if len(self.value) > max_items else ""
            return f"[{', '.join(parts)}{suffix}]"
        if self.fmt in ("A", "J"):
            text = self.value if len(self.value) <= 32 else self.value[:29] + "..."
            return f"A'{text}'"
        if self.fmt == "B":
            return f"B[{len(self.value)}]"
        if self.fmt == "BOOLEAN":
            return "[" + ",".join("T" if v else "F" for v in self.value) + "]"
        body = ",".join(_number(v) for v in self.value[:max_items])
        suffix = ",…" if len(self.value) > max_items else ""
        return f"{self.fmt}[{body}{suffix}]"

    def to_dict(self) -> dict[str, Any]:
        if self.fmt == "L":
            return {"format": "L", "value": [child.to_dict() for child in self.value]}
        if self.fmt == "B":
            return {"format": "B", "value": self.value.hex()}
        if self.fmt in ("A", "J"):
            return {"format": self.fmt, "value": self.value}
        return {"format": self.fmt, "value": list(self.value)}

    def walk(self) -> Iterator["Item"]:
        yield self
        if self.is_list:
            for child in self.value:
                yield from child.walk()

    def __str__(self) -> str:  # pragma: no cover - 调试辅助
        return self.to_sml()


# ---------------------------------------------------------------------- 构造器
def _flatten(values: tuple[Any, ...]) -> list[Any]:
    if len(values) == 1 and isinstance(values[0], (list, tuple)):
        return list(values[0])
    return list(values)


def L(*children: Any) -> Item:  # noqa: E741 - 与 SEMI 术语保持一致
    """构造 List。可传 ``L(a, b)`` 或 ``L([a, b])``。"""
    items = _flatten(children)
    for item in items:
        if not isinstance(item, Item):
            raise SecsEncodeError(f"List 子元素必须是 Item，收到 {type(item).__name__}")
    return Item("L", items)


def A(text: str) -> Item:
    return Item("A", text)


def J(text: str) -> Item:
    return Item("J", text)


def B(data: bytes | bytearray) -> Item:
    return Item("B", bytes(data))


def BOOLEAN(*values: Any) -> Item:
    return Item("BOOLEAN", _flatten(values))


def _numeric(fmt: str):
    def factory(*values: Any) -> Item:
        return Item(fmt, _flatten(values))

    factory.__name__ = fmt
    factory.__doc__ = f"构造 {fmt} 数据项。"
    return factory


I1 = _numeric("I1")
I2 = _numeric("I2")
I4 = _numeric("I4")
I8 = _numeric("I8")
U1 = _numeric("U1")
U2 = _numeric("U2")
U4 = _numeric("U4")
U8 = _numeric("U8")
F4 = _numeric("F4")
F8 = _numeric("F8")


# ---------------------------------------------------------------------- 内部实现
def _normalise(fmt: str, value: Any) -> Any:
    if fmt == "L":
        if value is None:
            return []
        if isinstance(value, Item):
            return [value]
        if not isinstance(value, (list, tuple)):
            raise SecsEncodeError(f"List 的值必须是 Item 序列，收到 {type(value).__name__}")
        items = list(value)
        for item in items:
            if not isinstance(item, Item):
                raise SecsEncodeError(f"List 子元素必须是 Item，收到 {type(item).__name__}")
        return items
    if fmt in ("A", "J"):
        if value is None:
            return ""
        if isinstance(value, (bytes, bytearray)):
            return bytes(value).decode("latin-1")
        if not isinstance(value, str):
            return str(value)
        return value
    if fmt == "B":
        if value is None:
            return b""
        if isinstance(value, str):
            return value.encode("latin-1")
        return bytes(value)
    if fmt == "BOOLEAN":
        if value is None:
            return []
        if isinstance(value, bool):
            return [value]
        return [bool(v) for v in value]
    # 数值类型
    if value is None:
        return []
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [value]
    if isinstance(value, bool):
        return [int(value)]
    return list(value)


def _encode_header(fmt: str, length: int) -> bytes:
    code = FORMAT_CODES[fmt]
    if length == 0:
        return bytes([code << 2])
    if length > MAX_ITEM_LENGTH:
        raise SecsEncodeError(f"{fmt} 数据项长度 {length} 超过 3 字节长度字段上限")
    if length <= 0xFF:
        nlb = 1
    elif length <= 0xFFFF:
        nlb = 2
    else:
        nlb = 3
    return bytes([(code << 2) | nlb]) + length.to_bytes(nlb, "big")


def _decode_item(data: bytes, offset: int) -> tuple[Item, int]:
    if offset >= len(data):
        raise SecsDecodeError("数据项头部被截断", offset)
    first = data[offset]
    code = first >> 2
    nlb = first & 0x03
    fmt = _CODE_TO_FORMAT.get(code)
    pos = offset + 1
    if fmt is None:
        raise SecsDecodeError(f"未定义的格式码 0b{code:06b}", offset)
    if nlb:
        if pos + nlb > len(data):
            raise SecsDecodeError("长度字段被截断", pos)
        length = int.from_bytes(data[pos : pos + nlb], "big")
        pos += nlb
    else:
        length = 0

    if fmt == "L":
        children = []
        for _ in range(length):
            child, pos = _decode_item(data, pos)
            children.append(child)
        return Item("L", children), pos

    end = pos + length
    if end > len(data):
        raise SecsDecodeError(f"{fmt} 数据项声明长度 {length} 超出可用字节数", pos)
    chunk = data[pos:end]
    if fmt == "B":
        return Item("B", bytes(chunk)), end
    if fmt == "BOOLEAN":
        return Item("BOOLEAN", [bool(b) for b in chunk]), end
    if fmt in ("A", "J"):
        return Item(fmt, chunk.decode("latin-1")), end

    size = _SIZES[fmt]
    if length % size:
        raise SecsDecodeError(f"{fmt} 数据项长度 {length} 不是 {size} 的整数倍", pos)
    count = length // size
    values = list(struct.unpack(f">{count}{_STRUCT_FMT[fmt][1]}", chunk)) if count else []
    return Item(fmt, values), end


def decode_items(data: bytes) -> list[Item]:
    """解析一段连续的数据项（用于报文只有裸 body 的场景）。"""
    items: list[Item] = []
    offset = 0
    while offset < len(data):
        item, offset = _decode_item(data, offset)
        items.append(item)
    return items


def _quote(text: str) -> str:
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _number(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)
