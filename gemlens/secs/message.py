"""SECS-II 消息（Stream / Function / W-bit + 消息体）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .items import Item, L

__all__ = ["SecsMessage"]


@dataclass
class SecsMessage:
    """一条 SECS-II 消息。

    ``function`` 为奇数表示 primary（发起方），偶数表示 secondary（回复）。
    ``wbit``（W-bit）单独标记"需要回复"，两者不是一回事：S5F1 报警上报是
    primary 但不要求回复（W=0），这是现场误判"机台不回消息"的常见来源。
    """

    stream: int
    function: int
    wbit: bool = False
    body: Item | None = None
    system_bytes: int | None = None

    def __post_init__(self) -> None:
        if not 0 <= self.stream <= 127:
            raise ValueError(f"Stream 必须在 0..127，收到 {self.stream}")
        if not 0 <= self.function <= 255:
            raise ValueError(f"Function 必须在 0..255，收到 {self.function}")
        if self.body is not None and not isinstance(self.body, Item):
            raise TypeError("消息体必须是 Item（根数据项通常为 List）")

    # ------------------------------------------------------------------ 语义
    @property
    def is_primary(self) -> bool:
        return self.function % 2 == 1

    @property
    def needs_reply(self) -> bool:
        """只有 primary + W-bit 才构成一个需要回复的事务。"""
        return self.is_primary and self.wbit

    @property
    def label(self) -> str:
        return f"S{self.stream}F{self.function}"

    def __str__(self) -> str:
        return self.label + (" W" if self.wbit else "")

    # ------------------------------------------------------------------ 序列化
    def to_sml(self) -> str:
        head = str(self)
        if self.body is None:
            return head
        return f"{head}\n{self.body.to_sml()}"

    def brief(self) -> str:
        if self.body is None:
            return self.label
        return f"{self.label} {self.body.brief()}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "stream": self.stream,
            "function": self.function,
            "wbit": self.wbit,
            "label": str(self),
            "body": self.body.to_dict() if self.body is not None else None,
        }

    # ------------------------------------------------------------------ 便捷构造
    @classmethod
    def make(cls, stream: int, function: int, *children: Item, wbit: bool = False) -> "SecsMessage":
        """用 List 作为根数据项的快捷构造。"""
        return cls(stream, function, wbit=wbit, body=L(*children) if children else None)

    def empty_list_body(self) -> Item:
        return self.body if self.body is not None else L()
