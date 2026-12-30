"""抓包记录：GemLens 的通用取证格式（capture）。

所有分析、报告、可视化都只依赖这一种记录格式，因此"实时抓包"和"离线导入
历史日志"走完全相同的下游代码——这是工具可复用的关键。

记录分两种：

``frame``
    在**采集点**（默认 Host 侧网卡）观察到的一条 HSMS 报文。丢包/错帧不会
    出现在这里，因为接收端本来就没收到——这是取证的基本原则：只记录证据，
    不记录推测。

``fault``
    故障注入器（如链路抖动代理）产生的"真值"标注。规则引擎**不会**读取它，
    它只用于 ``gemlens selftest`` 计算检出率/误报率。证据与真值分离，
    避免"用答案证明答案"。
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Iterable

if TYPE_CHECKING:  # 避免与 hsms 包形成循环导入
    from .hsms.frame import HsmsMessage

__all__ = ["SCHEMA_VERSION", "Recorder", "iso_now", "record_from_message"]

SCHEMA_VERSION = 1

TIMER_KEYS = ("t3", "t5", "t6", "t7", "t8")

#: 标准（SEMI E37）定时器默认值，单位秒
DEFAULT_TIMERS = {"t3": 45.0, "t5": 10.0, "t6": 5.0, "t7": 10.0, "t8": 5.0}


def iso_now(epoch_ms: float | None = None) -> str:
    if epoch_ms is None:
        return datetime.now().astimezone().isoformat(timespec="milliseconds")
    # 走 tz-aware 路径：Windows 上 datetime.fromtimestamp(接近 0).astimezone()
    # 会抛 OSError(22)，而带 tz 的构造不会调用平台的 localtime。
    moment = datetime.fromtimestamp(epoch_ms / 1000, tz=timezone.utc).astimezone()
    return moment.isoformat(timespec="milliseconds")


def record_from_message(
    direction: str,
    message: "HsmsMessage",
    raw: bytes,
    *,
    note: str = "",
    seq: int = 0,
    epoch_ms: float | None = None,
) -> dict[str, Any]:
    """把一条 HSMS 报文转成 capture 记录。"""
    ts_ms = time.time() * 1000 if epoch_ms is None else epoch_ms
    record: dict[str, Any] = {
        "type": "frame",
        "seq": seq,
        "ts": iso_now(ts_ms),
        "ts_ms": round(ts_ms, 3),
        "dir": direction,
        "raw": raw.hex(),
        "stype": message.stype,
        "label": message.label,
        "system_bytes": message.system_bytes,
        "session_id": message.session_id,
        "ptype": message.ptype,
    }
    if message.is_control:
        record["status"] = message.status
        record["body_hex"] = message.body.hex()
    else:
        record["stream"] = message.stream
        record["function"] = message.function
        record["wbit"] = message.wbit
        record["body_hex"] = message.body.hex()
        if message.body:
            try:
                item = message.to_secs().body
                record["body_sml"] = item.to_sml() if item is not None else None
                record["body_brief"] = item.brief() if item is not None else None
            except Exception as exc:  # noqa: BLE001 - 解码失败本身就是重要线索
                record["body_sml"] = None
                record["decode_error"] = f"{type(exc).__name__}: {exc}"
        else:
            record["body_sml"] = None
    if note:
        record["note"] = note
    return record


class Recorder:
    """采集点上的记录器。线程/协程内单点写入，无需加锁。"""

    def __init__(self, meta: dict[str, Any] | None = None) -> None:
        self.meta: dict[str, Any] = {
            "type": "meta",
            "schema": SCHEMA_VERSION,
            "tool": "gemlens",
            "capture_point": "host",
            "timers": dict(DEFAULT_TIMERS),
        }
        if meta:
            self.meta.update(meta)
        self.records: list[dict[str, Any]] = []
        self._seq = 0

    # ------------------------------------------------------------------ 写入
    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def add(self, direction: str, message: "HsmsMessage", raw: bytes, note: str = "") -> dict[str, Any]:
        record = record_from_message(direction, message, raw, note=note, seq=self._next_seq())
        self.records.append(record)
        return record

    def add_fault(self, code: str, note: str, *, direction: str | None = None, detail: str | None = None) -> dict:
        """登记一条故障真值（仅 selftest 使用）。"""
        record = {
            "type": "fault",
            "seq": self._next_seq(),
            "ts": iso_now(),
            "ts_ms": round(time.time() * 1000, 3),
            "code": code,
            "note": note,
        }
        if direction:
            record["dir"] = direction
        if detail:
            record["detail"] = detail
        self.records.append(record)
        return record

    def annotate(self, seq: int, note: str) -> None:
        for record in self.records:
            if record["seq"] == seq:
                record["note"] = note
                return

    # ------------------------------------------------------------------ 读取
    @property
    def frames(self) -> list[dict[str, Any]]:
        return [r for r in self.records if r["type"] == "frame"]

    @property
    def faults(self) -> list[dict[str, Any]]:
        return [r for r in self.records if r["type"] == "fault"]

    @property
    def duration_s(self) -> float:
        frames = self.frames
        if len(frames) < 2:
            return 0.0
        return round((frames[-1]["ts_ms"] - frames[0]["ts_ms"]) / 1000, 3)

    def to_jsonl(self) -> str:
        lines = [json.dumps(self.meta, ensure_ascii=False)]
        lines.extend(json.dumps(record, ensure_ascii=False) for record in self.records)
        return "\n".join(lines) + "\n"

    def write(self, path: str) -> None:
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(self.to_jsonl())

    def __len__(self) -> int:
        return len(self.records)

    def __iter__(self) -> Iterable[dict[str, Any]]:
        return iter(self.records)
