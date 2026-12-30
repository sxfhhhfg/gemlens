"""SML（SEMI E5 文本表示）解析与生成。

现场有大量工具用 SML 记录报文（比 hex 可读得多），因此 GemLens 需要能在
SML、hex、JSON 三种表示之间无损转换。支持的语法是括号式：

.. code-block:: text

    S1F13 W
    <L [2]
      <A [13] 'VIRTUAL-ETCH1'>
      <A [5] '1.0.0'>
    >

解析时对长度标注 ``[n]`` 做宽容处理：只作为校验提示，不作为切分依据，
这样可以容忍厂商工具误标长度。也支持不带消息头的纯数据项片段。
"""

from __future__ import annotations

import re

from .items import Item, L, SecsDecodeError
from .message import SecsMessage

__all__ = ["SmlParseError", "parse_item", "parse_message", "parse_items", "dumps"]

_HEADER_RE = re.compile(r"^\s*(?:Message\s+)?S(\d{1,3})F(\d{1,3})(?:\s+(W|W-bit))?", re.IGNORECASE)
_INT_RE = re.compile(r"^[+-]?\d+$")


class SmlParseError(ValueError):
    """SML 文本不符合语法。"""


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.length = len(text)

    # ------------------------------------------------------------------ 基础
    def skip_ws(self) -> None:
        while self.pos < self.length and self.text[self.pos].isspace():
            self.pos += 1

    def peek(self) -> str:
        return self.text[self.pos] if self.pos < self.length else ""

    def expect(self, char: str) -> None:
        self.skip_ws()
        if self.peek() != char:
            raise SmlParseError(f"位置 {self.pos} 期望 {char!r}，实际 {self.peek()!r}")
        self.pos += 1

    def read_token(self) -> str:
        self.skip_ws()
        start = self.pos
        while self.pos < self.length and not self.text[self.pos].isspace() and self.text[self.pos] not in "<>[]":
            self.pos += 1
        return self.text[start : self.pos]

    # ------------------------------------------------------------------ 数据项
    def parse_item(self) -> Item:
        self.expect("<")
        fmt = self.read_token().upper()
        if not fmt:
            raise SmlParseError(f"位置 {self.pos} 缺少数据项格式名")
        self.skip_ws()
        if self.peek() == "[":
            end = self.text.find("]", self.pos)
            if end < 0:
                raise SmlParseError("长度标注缺少 ']'")
            self.pos = end + 1

        if fmt == "L":
            children: list[Item] = []
            while True:
                self.skip_ws()
                ch = self.peek()
                if ch == ">":
                    self.pos += 1
                    break
                if ch == "<":
                    children.append(self.parse_item())
                    continue
                if not ch:
                    raise SmlParseError("List 未闭合")
                raise SmlParseError(f"位置 {self.pos} 出现意外的 {ch!r}")
            return L(children)

        values = self.parse_values()
        self.expect(">")
        return _build(fmt, values)

    def parse_values(self) -> list[tuple[str, str]]:
        """返回 ``[(kind, raw)]``，kind 为 ``str`` 或 ``bare``。"""
        values: list[tuple[str, str]] = []
        while True:
            self.skip_ws()
            ch = self.peek()
            if ch in ("", ">"):
                break
            if ch in ("'", '"'):
                values.append(("str", self.parse_quoted(ch)))
            else:
                token = self.read_token()
                if not token:
                    raise SmlParseError(f"位置 {self.pos} 无法解析取值")
                values.append(("bare", token))
        return values

    def parse_quoted(self, quote: str) -> str:
        self.pos += 1
        out: list[str] = []
        while self.pos < self.length:
            ch = self.text[self.pos]
            if ch == "\\" and self.pos + 1 < self.length:
                nxt = self.text[self.pos + 1]
                out.append({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
                self.pos += 2
                continue
            if ch == quote:
                self.pos += 1
                return "".join(out)
            out.append(ch)
            self.pos += 1
        raise SmlParseError("字符串未闭合")


def _build(fmt: str, values: list[tuple[str, str]]) -> Item:
    if fmt in ("A", "J"):
        text = "".join(raw if kind == "str" else raw for kind, raw in values)
        return Item(fmt, text)
    if fmt == "B":
        data = bytearray()
        for kind, raw in values:
            if kind == "str":
                data.extend(raw.encode("latin-1"))
            else:
                token = raw[2:] if raw.lower().startswith("0x") else raw
                try:
                    data.extend(bytes.fromhex(token))
                except ValueError as exc:
                    raise SmlParseError(f"无法解析二进制值 {raw!r}") from exc
        return Item("B", bytes(data))
    if fmt == "BOOLEAN":
        out = []
        for _, raw in values:
            upper = raw.upper()
            if upper in ("TRUE", "T", "1"):
                out.append(True)
            elif upper in ("FALSE", "F", "0"):
                out.append(False)
            else:
                raise SmlParseError(f"无法解析布尔值 {raw!r}")
        return Item("BOOLEAN", out)
    out_num: list[float] = []
    for kind, raw in values:
        if kind == "str":
            raise SmlParseError(f"{fmt} 不接收字符串取值 {raw!r}")
        try:
            out_num.append(int(raw) if _INT_RE.match(raw) else float(raw))
        except ValueError as exc:
            raise SmlParseError(f"无法解析数值 {raw!r}") from exc
    return Item(fmt, out_num)


def parse_item(text: str) -> Item:
    parser = _Parser(text)
    item = parser.parse_item()
    parser.skip_ws()
    if parser.pos != parser.length:
        raise SmlParseError(f"数据项之后存在多余内容: {text[parser.pos:parser.pos + 20]!r}")
    return item


def parse_items(text: str) -> list[Item]:
    parser = _Parser(text)
    items: list[Item] = []
    while True:
        parser.skip_ws()
        if parser.pos >= parser.length:
            return items
        items.append(parser.parse_item())


def parse_message(text: str) -> SecsMessage:
    """解析带消息头的 SML 片段，例如 ``S1F13 W`` + 消息体。"""
    match = _HEADER_RE.match(text)
    if not match:
        raise SmlParseError("缺少 'SxFy' 消息头")
    stream = int(match.group(1))
    function = int(match.group(2))
    wbit = bool(match.group(3))
    rest = text[match.end() :]
    body = parse_item(rest) if rest.strip() else None
    return SecsMessage(stream, function, wbit=wbit, body=body)


def dumps(message: SecsMessage) -> str:
    """``parse_message`` 的逆操作。"""
    return message.to_sml()


def decode_body(data: bytes, offset: int = 0) -> Item:
    """把原始 body 字节解析为数据项（供 hex 日志使用）。"""
    item, _ = Item.decode(data, offset)
    return item


__all__ += ["decode_body"]
_ = SecsDecodeError  # 便于调用方 from .sml import SecsDecodeError
