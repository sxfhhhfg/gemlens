"""HSMS-SS（SEMI E37）报文组帧与解析。

一个 HSMS 报文 = 4 字节消息长度 + 10 字节消息头 + 消息体：

.. code-block:: text

    0               2       3       4                               8       9
    +---------------+-------+-------+-------------------------------+-------+-------+
    |  Session ID   |  Hdr3 |  Hdr4 |         System Bytes          | PType | SType |
    +---------------+-------+-------+-------------------------------+-------+-------+

* 数据报文：Session ID = Device ID，Hdr3 = Stream(bit8=W-bit)，Hdr4 = Function。
* 控制报文：Session ID 固定 ``0xFFFF``，由 SType 标识类型（Select/Linktest/...），
  Hdr4 承载 Select.rsp / Deselect.rsp 的状态码。

现场经验：控制报文 Hdr3/Hdr4 的填充在不同厂商固件里并不一致（有的填 0，
有的重复填控制码）。GemLens 解析时**一律以 SType 为准**，不依赖这两个字节，
因此对两种实现都能正确还原——这也是排查"某台机台 Select 一直失败"时的
第一手依据。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum

from ..secs import Item, SecsMessage

__all__ = [
    "CONTROL_NAMES",
    "CONTROL_SESSION_ID",
    "ControlType",
    "FrameBuffer",
    "HsmsFrameError",
    "HsmsMessage",
    "REJECT_REASONS",
    "SELECT_STATUS",
]

#: 控制报文固定 Session ID
CONTROL_SESSION_ID = 0xFFFF
HEADER_LENGTH = 10
MIN_FRAME_LENGTH = 4 + HEADER_LENGTH


class HsmsFrameError(ValueError):
    """字节流不符合 E37 组帧规则。"""


class ControlType(IntEnum):
    SELECT_REQ = 1
    SELECT_RSP = 2
    DESELECT_REQ = 3
    DESELECT_RSP = 4
    LINKTEST_REQ = 5
    LINKTEST_RSP = 6
    REJECT_REQ = 7
    SEPARATE_REQ = 9


CONTROL_NAMES: dict[int, str] = {
    ControlType.SELECT_REQ: "Select.req",
    ControlType.SELECT_RSP: "Select.rsp",
    ControlType.DESELECT_REQ: "Deselect.req",
    ControlType.DESELECT_RSP: "Deselect.rsp",
    ControlType.LINKTEST_REQ: "Linktest.req",
    ControlType.LINKTEST_RSP: "Linktest.rsp",
    ControlType.REJECT_REQ: "Reject.req",
    ControlType.SEPARATE_REQ: "Separate.req",
}

#: Select.rsp / Deselect.rsp 状态码
SELECT_STATUS: dict[int, str] = {
    0: "Accept",
    1: "Not Ready",
    2: "Already Active",
    3: "Not Supported",
}

#: Reject.req 原因码（E37 Table 20）
REJECT_REASONS: dict[int, str] = {
    1: "Transaction Not Open",
    2: "Data Not Expected",
    3: "Transaction Not Open",
    4: "Illegal Data",
}

_RSP_TYPES = (ControlType.SELECT_RSP, ControlType.DESELECT_RSP)


@dataclass
class HsmsMessage:
    """HSMS 层报文（数据报文或控制报文）。"""

    session_id: int = 0
    stream: int = 0
    function: int = 0
    wbit: bool = False
    system_bytes: int = 0
    ptype: int = 0
    stype: int = 0
    status: int = 0
    body: bytes = b""
    #: 收到报文时的原始字节（含长度前缀），用于取证时保留字节级证据
    raw: bytes | None = None

    # ------------------------------------------------------------------ 语义
    @property
    def is_control(self) -> bool:
        return self.stype != 0

    @property
    def is_rsp_control(self) -> bool:
        return self.stype in (int(t) for t in _RSP_TYPES)

    @property
    def needs_reply(self) -> bool:
        return not self.is_control and bool(self.function % 2) and self.wbit

    @property
    def label(self) -> str:
        if self.is_control:
            return CONTROL_NAMES.get(self.stype, f"Control.{self.stype}")
        return f"S{self.stream}F{self.function}" + (" W" if self.wbit else "")

    def __str__(self) -> str:
        return self.label

    # ------------------------------------------------------------------ 编解码
    def encode(self) -> bytes:
        if self.is_control:
            status = self.status if self.is_rsp_control else 0
            header = struct.pack(
                ">HBBIBB",
                CONTROL_SESSION_ID,
                0,
                status,
                self.system_bytes,
                self.ptype,
                self.stype,
            )
        else:
            header = struct.pack(
                ">HBBIBB",
                self.session_id,
                (self.stream & 0x7F) | (0x80 if self.wbit else 0),
                self.function,
                self.system_bytes,
                self.ptype,
                0,
            )
        payload = header + self.body
        return struct.pack(">I", len(payload)) + payload

    @classmethod
    def decode(cls, data: bytes, offset: int = 0) -> tuple["HsmsMessage", int]:
        """解析一个完整报文，返回 ``(报文, 新偏移)``。"""
        if offset + 4 > len(data):
            raise HsmsFrameError("报文长度字段被截断")
        (length,) = struct.unpack_from(">I", data, offset)
        if length < HEADER_LENGTH:
            raise HsmsFrameError(f"报文长度 {length} 小于头部长度 {HEADER_LENGTH}")
        end = offset + 4 + length
        if end > len(data):
            raise HsmsFrameError(f"报文声明长度 {length}，实际可用 {len(data) - offset - 4}")
        session_id, hdr3, hdr4, system_bytes, ptype, stype = struct.unpack_from(
            ">HBBIBB", data, offset + 4
        )
        body = bytes(data[offset + 4 + HEADER_LENGTH : end])
        raw = bytes(data[offset:end])
        if stype:
            return (
                cls(
                    session_id=session_id,
                    system_bytes=system_bytes,
                    ptype=ptype,
                    stype=stype,
                    status=hdr4,
                    body=body,
                    raw=raw,
                ),
                end,
            )
        return (
            cls(
                session_id=session_id,
                stream=hdr3 & 0x7F,
                wbit=bool(hdr3 & 0x80),
                function=hdr4,
                system_bytes=system_bytes,
                ptype=ptype,
                body=body,
                raw=raw,
            ),
            end,
        )

    # ------------------------------------------------------------------ 转换
    def to_secs(self) -> SecsMessage:
        if self.is_control:
            raise HsmsFrameError("控制报文没有 SECS-II 消息体")
        body: Item | None = None
        if self.body:
            body = Item.decode(self.body)[0]
        return SecsMessage(self.stream, self.function, wbit=self.wbit, body=body, system_bytes=self.system_bytes)

    @classmethod
    def from_secs(cls, message: SecsMessage, system_bytes: int, session_id: int = 0) -> "HsmsMessage":
        body = message.body.encode() if message.body is not None else b""
        return cls(
            session_id=session_id,
            stream=message.stream,
            function=message.function,
            wbit=message.wbit,
            system_bytes=system_bytes,
            body=body,
        )


# ---------------------------------------------------------------------- 控制报文构造
def select_req(system_bytes: int) -> HsmsMessage:
    return HsmsMessage(system_bytes=system_bytes, stype=int(ControlType.SELECT_REQ))


def select_rsp(system_bytes: int, status: int = 0) -> HsmsMessage:
    return HsmsMessage(system_bytes=system_bytes, stype=int(ControlType.SELECT_RSP), status=status)


def deselect_req(system_bytes: int) -> HsmsMessage:
    return HsmsMessage(system_bytes=system_bytes, stype=int(ControlType.DESELECT_REQ))


def deselect_rsp(system_bytes: int, status: int = 0) -> HsmsMessage:
    return HsmsMessage(system_bytes=system_bytes, stype=int(ControlType.DESELECT_RSP), status=status)


def linktest_req(system_bytes: int) -> HsmsMessage:
    return HsmsMessage(system_bytes=system_bytes, stype=int(ControlType.LINKTEST_REQ))


def linktest_rsp(system_bytes: int) -> HsmsMessage:
    return HsmsMessage(system_bytes=system_bytes, stype=int(ControlType.LINKTEST_RSP))


def reject_req(system_bytes: int, reason: int) -> HsmsMessage:
    return HsmsMessage(system_bytes=system_bytes, stype=int(ControlType.REJECT_REQ), status=reason)


def separate_req(system_bytes: int) -> HsmsMessage:
    return HsmsMessage(system_bytes=system_bytes, stype=int(ControlType.SEPARATE_REQ))


class FrameBuffer:
    """TCP 字节流 → HSMS 报文。处理粘包与半包。"""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, chunk: bytes) -> list[HsmsMessage]:
        self._buf.extend(chunk)
        messages: list[HsmsMessage] = []
        while True:
            if len(self._buf) < 4:
                return messages
            (length,) = struct.unpack_from(">I", self._buf, 0)
            if length < HEADER_LENGTH:
                raise HsmsFrameError(f"报文长度 {length} 小于头部长度，无法继续解析（流已失步）")
            total = 4 + length
            if len(self._buf) < total:
                return messages
            message, _ = HsmsMessage.decode(bytes(self._buf[:total]))
            messages.append(message)
            del self._buf[:total]

    def __len__(self) -> int:
        return len(self._buf)

    def reset(self) -> None:
        self._buf.clear()
