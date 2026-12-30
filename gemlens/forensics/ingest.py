"""抓包摄取：把实时记录或历史日志统一成 :class:`Capture`。

支持两种格式：

``jsonl``（GemLens 原生）
    第一行是 meta，之后每条一行 JSON。字段见 ``capture.py``。

``text``（兼容现场习惯）
    每行 ``<ISO 时间> <方向> <报文 hex>``，``#`` 开头为注释。
    这类日志几乎任何抓包/网关工具都能导出，是接入既有产线的最小成本路径。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..capture import DEFAULT_TIMERS, SCHEMA_VERSION, record_from_message
from ..hsms.frame import HsmsFrameError, HsmsMessage

__all__ = ["Capture", "load", "loads", "load_jsonl", "load_text"]


@dataclass
class Capture:
    meta: dict[str, Any]
    records: list[dict[str, Any]]

    # ------------------------------------------------------------------ 视图
    @property
    def frames(self) -> list[dict[str, Any]]:
        return [record for record in self.records if record.get("type") == "frame"]

    @property
    def faults(self) -> list[dict[str, Any]]:
        return [record for record in self.records if record.get("type") == "fault"]

    @property
    def timers(self) -> dict[str, float]:
        return {**DEFAULT_TIMERS, **(self.meta.get("timers") or {})}

    @property
    def duration_s(self) -> float:
        frames = self.frames
        if len(frames) < 2:
            return 0.0
        return round((frames[-1]["ts_ms"] - frames[0]["ts_ms"]) / 1000, 3)

    # ------------------------------------------------------------------ 输出
    def to_jsonl(self) -> str:
        lines = [json.dumps(self.meta, ensure_ascii=False)]
        lines.extend(json.dumps(record, ensure_ascii=False) for record in self.records)
        return "\n".join(lines) + "\n"

    def write(self, path: str) -> None:
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(self.to_jsonl())

    @classmethod
    def from_recorder(cls, recorder: Any) -> "Capture":
        return cls(meta=dict(recorder.meta), records=list(recorder.records))


# ---------------------------------------------------------------------- 读取
def load(path: str) -> Capture:
    with open(path, "r", encoding="utf-8") as handle:
        text = handle.read()
    return loads(text, source=path)


def loads(text: str, *, source: str = "<memory>") -> Capture:
    stripped = text.lstrip()
    if not stripped:
        raise ValueError(f"{source}: 空文件")
    if stripped.startswith("{"):
        return load_jsonl(text, source=source)
    return load_text(text, source=source)


def load_jsonl(text: str, *, source: str = "<memory>") -> Capture:
    records: list[dict[str, Any]] = []
    meta: dict[str, Any] = {
        "type": "meta",
        "schema": SCHEMA_VERSION,
        "tool": "gemlens",
        "timers": dict(DEFAULT_TIMERS),
        "source": source,
    }
    for index, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{source}:{index} 不是合法 JSON：{exc}") from exc
        if record.get("type") == "meta":
            meta.update(record)
        else:
            records.append(record)
    return Capture(meta=meta, records=records)


def load_text(text: str, *, source: str = "<memory>") -> Capture:
    records: list[dict[str, Any]] = []
    seq = 0
    for index, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split()
        if len(parts) < 3:
            raise ValueError(f"{source}:{index} 需要 '<时间> <方向> <hex>' 三段，实际 {len(parts)} 段")
        try:
            moment = datetime.fromisoformat(parts[0])
        except ValueError as exc:
            raise ValueError(f"{source}:{index} 时间戳无法解析：{parts[0]!r}") from exc
        direction = parts[1].upper()
        if direction not in ("H2E", "E2H"):
            raise ValueError(f"{source}:{index} 方向必须是 H2E 或 E2H，实际 {parts[1]!r}")
        hex_text = "".join(parts[2:]).replace("-", "")
        try:
            raw = bytes.fromhex(hex_text)
        except ValueError as exc:
            raise ValueError(f"{source}:{index} hex 无法解析") from exc
        try:
            message, _ = HsmsMessage.decode(raw)
        except HsmsFrameError as exc:
            raise ValueError(f"{source}:{index} 不是完整的 HSMS 报文：{exc}") from exc
        seq += 1
        records.append(
            record_from_message(direction, message, raw, seq=seq, epoch_ms=moment.timestamp() * 1000)
        )
    meta = {
        "type": "meta",
        "schema": SCHEMA_VERSION,
        "tool": "gemlens",
        "capture_point": "unknown",
        "timers": dict(DEFAULT_TIMERS),
        "source": source,
        "format": "text",
    }
    return Capture(meta=meta, records=records)
