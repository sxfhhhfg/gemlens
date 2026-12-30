"""把"一堆报文"重建成"可解释的时间轴"。

这一步是取证的核心。原始抓包只有字节，人看不出因果关系；重建之后每一行
都能回答四个问题：**谁发起、发给谁、多久回、回了什么**。再往上叠状态带、
报警表、Trace 曲线，通讯问题才有"业务含义"。
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..secs import Item, SecsDecodeError
from ..gem.model import (
    ALID_BY_ID,
    CEID_BY_ID,
    E79_TO_E10,
    E79State,
    RPTID_DEFS,
    SVID_BY_NAME,
)

__all__ = ["Transaction", "build_timeline", "decode_body", "percentile"]

#: 控制报文的请求类型
_CONTROL_REQUESTS = {1, 3, 5, 7, 9}
_CONTROL_REPLIES = {2, 4, 6, 8}


@dataclass
class Transaction:
    key: str
    request: dict[str, Any] | None = None
    response: dict[str, Any] | None = None
    latency_ms: float | None = None
    status: str = "ok"  # ok / timeout / pending / orphan

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "status": self.status,
            "request": _slim(self.request),
            "response": _slim(self.response),
            "latency_ms": None if self.latency_ms is None else round(self.latency_ms, 1),
            "label": (self.request or self.response or {}).get("label", "?"),
        }


def _slim(record: dict[str, Any] | None) -> dict[str, Any] | None:
    if record is None:
        return None
    return {
        "seq": record.get("seq"),
        "ts": record.get("ts"),
        "ts_ms": record.get("ts_ms"),
        "dir": record.get("dir"),
        "label": record.get("label"),
        "body_brief": record.get("body_brief"),
    }


def decode_body(record: dict[str, Any]) -> Item | None:
    body_hex = record.get("body_hex") or ""
    if not body_hex:
        return None
    try:
        return Item.decode(bytes.fromhex(body_hex))[0]
    except (SecsDecodeError, ValueError):
        return None


def percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(ratio * (len(ordered) - 1)))))
    return ordered[index]


def build_timeline(frames: list[dict[str, Any]], timers: dict[str, float] | None = None) -> dict[str, Any]:
    timers = timers or {"t3": 45.0, "t6": 5.0}
    t3_ms = float(timers.get("t3", 45.0)) * 1000
    frames = sorted(frames, key=lambda f: (f.get("ts_ms") or 0, f.get("seq") or 0))
    end_ms = frames[-1]["ts_ms"] if frames else 0.0

    transactions = _pair_transactions(frames, t3_ms, end_ms)
    stats = _compute_stats(frames, transactions)
    control_states = _control_state_series(frames)
    process_states, ceids = _process_state_series(frames)
    events = _gem_events(frames)
    alarms = _alarm_events(frames)
    trace = _trace_data(frames)
    bands = _state_bands(process_states, end_ms)

    return {
        "frames": frames,
        "transactions": [t.to_dict() for t in transactions],
        "stats": stats,
        "states": {
            "control": control_states,
            "process": process_states,
            "bands": bands,
        },
        "ceids": ceids,
        "events": events,
        "alarms": alarms,
        "trace": trace,
        "timers": timers,
        "end_ms": end_ms,
    }


def _gem_events(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """所有 S6F11 事件的时间线（CEID 级别），用于算节拍与统计。"""
    events: list[dict[str, Any]] = []
    for frame in frames:
        if frame.get("label") != "S6F11":
            continue
        body = decode_body(frame)
        if body is None or len(body) < 3:
            continue
        ceid = body.child(1).as_int
        definition = CEID_BY_ID.get(ceid)
        events.append(
            {
                "ts_ms": frame["ts_ms"],
                "seq": frame["seq"],
                "ceid": ceid,
                "name": definition.name if definition else f"CEID{ceid}",
                "rptids": [entry.child(0).as_int for entry in body.child(2).children],
            }
        )
    return events


# ---------------------------------------------------------------------- 事务配对
def _pair_transactions(
    frames: list[dict[str, Any]], t3_ms: float, end_ms: float
) -> list[Transaction]:
    open_txns: dict[str, Transaction] = {}
    ordered: list[Transaction] = []
    # Select.req 出现的时刻 = 链路被（重新）建立的时刻。用来区分
    # "机台不回"（T3 超时）与 "事务随旧连接一起丢了"（链路中断）。
    select_req_times = [frame["ts_ms"] for frame in frames if (frame.get("stype") or 0) == 1]

    for frame in frames:
        stype = frame.get("stype") or 0
        if stype:
            if stype in _CONTROL_REQUESTS:
                key = f"C:{frame['system_bytes']}"
                txn = Transaction(key=key, request=frame, status="pending")
                open_txns[key] = txn
                ordered.append(txn)
            elif stype in _CONTROL_REPLIES:
                key = f"C:{frame['system_bytes']}"
                txn = open_txns.pop(key, None)
                if txn is None:
                    txn = Transaction(key=key, response=frame, status="orphan")
                    ordered.append(txn)
                else:
                    txn.response = frame
                    txn.status = "ok"
                    txn.latency_ms = (frame["ts_ms"] - txn.request["ts_ms"]) if txn.request else None
            continue

        function = frame.get("function") or 0
        # 注意：请求与回复的 Session ID 不同（各自等于发送方的 Device ID），
        # 因此配对只能用 system bytes。按 (session_id, system_bytes) 配对是
        # 自己写 HSMS 分析器时最常犯的错，会让所有事务都"失配"。
        key = f"D:{frame['system_bytes']}"
        if frame.get("wbit") and function % 2 == 1:
            existing = open_txns.get(key)
            if existing is not None and existing.status == "pending":
                existing.status = "duplicate"
            txn = Transaction(key=key, request=frame, status="pending")
            open_txns[key] = txn
            ordered.append(txn)
        elif function % 2 == 0:
            txn = open_txns.pop(key, None)
            if txn is None:
                txn = Transaction(key=key, response=frame, status="orphan")
                ordered.append(txn)
            else:
                txn.response = frame
                txn.status = "ok"
                txn.latency_ms = frame["ts_ms"] - txn.request["ts_ms"]

    for txn in open_txns.values():
        request = txn.request
        if request is None:
            continue
        if any(moment > request["ts_ms"] for moment in select_req_times):
            txn.status = "lost"
        elif (end_ms - request["ts_ms"]) >= t3_ms:
            txn.status = "timeout"
    return ordered


# ---------------------------------------------------------------------- 统计
def _compute_stats(frames: list[dict[str, Any]], transactions: list[Transaction]) -> dict[str, Any]:
    labels: dict[str, int] = {}
    directions = {"H2E": 0, "E2H": 0}
    total_bytes = 0
    decode_errors = 0
    for frame in frames:
        labels[frame.get("label", "?")] = labels.get(frame.get("label", "?"), 0) + 1
        directions[frame.get("dir", "H2E")] = directions.get(frame.get("dir", "H2E"), 0) + 1
        total_bytes += len(frame.get("raw", "")) // 2
        if frame.get("decode_error"):
            decode_errors += 1

    latencies = [t.latency_ms for t in transactions if t.latency_ms is not None]
    timeouts = [t for t in transactions if t.status == "timeout"]
    orphans = [t for t in transactions if t.status == "orphan"]
    lost = [t for t in transactions if t.status == "lost"]
    duration = (frames[-1]["ts_ms"] - frames[0]["ts_ms"]) / 1000 if len(frames) > 1 else 0.0

    return {
        "frames": len(frames),
        "duration_s": round(duration, 2),
        "directions": directions,
        "labels": dict(sorted(labels.items(), key=lambda kv: -kv[1])),
        "total_bytes": total_bytes,
        "decode_errors": decode_errors,
        "transactions": len(transactions),
        "timeouts": len(timeouts),
        "lost": len(lost),
        "orphans": len(orphans),
        "latency_ms": {
            "p50": round(percentile(latencies, 0.5), 1),
            "p95": round(percentile(latencies, 0.95), 1),
            "max": round(max(latencies), 1) if latencies else 0.0,
            "count": len(latencies),
        },
    }


# ---------------------------------------------------------------------- 状态
def _control_state_series(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    series: list[dict[str, Any]] = []
    for frame in frames:
        label = frame.get("label")
        if label in ("S1F17 W", "S1F15 W"):
            state = "ONLINE_REMOTE" if label == "S1F17 W" else "EQUIPMENT_OFFLINE"
            series.append({"ts_ms": frame["ts_ms"], "seq": frame["seq"], "state": state, "source": label})
        elif label == "S6F11":
            body = decode_body(frame)
            if body is None or len(body) < 3:
                continue
            ceid = body.child(1).as_int
            if ceid != 1:
                continue
            for entry in body.child(2).children:
                for value in entry.child(1).children:
                    if value.fmt in ("A", "J") and value.as_str in (
                        "ONLINE_REMOTE",
                        "ONLINE_LOCAL",
                        "EQUIPMENT_OFFLINE",
                        "ATTEMPT_ONLINE",
                    ):
                        series.append(
                            {"ts_ms": frame["ts_ms"], "seq": frame["seq"], "state": value.as_str, "source": "S6F11/CEID1"}
                        )
    series.sort(key=lambda item: item["ts_ms"])
    return _dedupe_states(series)


def _process_state_series(frames: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[int, int]]:
    series: list[dict[str, Any]] = []
    ceid_counts: dict[int, int] = {}
    for frame in frames:
        if frame.get("label") != "S6F11":
            continue
        body = decode_body(frame)
        if body is None or len(body) < 3:
            continue
        ceid = body.child(1).as_int
        ceid_counts[ceid] = ceid_counts.get(ceid, 0) + 1
        state: str | None = None
        for entry in body.child(2).children:
            for value in entry.child(1).children:
                if value.fmt in ("A", "J") and value.as_str in {s.value for s in E79State}:
                    state = value.as_str
                    break
            if state:
                break
        if state is None and ceid == 10:
            state = E79State.EXECUTING.value
        if state is None and ceid == 11:
            state = E79State.IDLE.value
        if state is None:
            continue
        series.append(
            {
                "ts_ms": frame["ts_ms"],
                "seq": frame["seq"],
                "state": state,
                "source": f"S6F11/CEID{ceid}",
                "ceid": ceid,
            }
        )
    series.sort(key=lambda item: item["ts_ms"])
    return _dedupe_states(series), ceid_counts


def _dedupe_states(series: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in series:
        if result and result[-1]["state"] == item["state"]:
            result[-1]["ts_ms_last"] = item["ts_ms"]
            continue
        result.append(dict(item))
    return result


def _state_bands(series: list[dict[str, Any]], end_ms: float) -> list[dict[str, Any]]:
    bands: list[dict[str, Any]] = []
    for index, item in enumerate(series):
        start = item["ts_ms"]
        end = series[index + 1]["ts_ms"] if index + 1 < len(series) else end_ms
        if end <= start:
            continue
        state = item["state"]
        e79 = E79State(state) if state in {s.value for s in E79State} else None
        bands.append(
            {
                "start_ms": start,
                "end_ms": end,
                "duration_s": round((end - start) / 1000, 2),
                "state": state,
                "e10": E79_TO_E10[e79].value if e79 else "UNKNOWN",
                "source": item.get("source", ""),
            }
        )
    return bands


# ---------------------------------------------------------------------- 报警
def _alarm_events(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for frame in frames:
        if frame.get("label") != "S5F1":
            continue
        body = decode_body(frame)
        if body is None or len(body) < 3:
            continue
        alcd_item = body.child(0)
        raw = 0
        if isinstance(alcd_item.value, (bytes, bytearray)) and alcd_item.value:
            raw = alcd_item.value[0]
        alid = body.child(1).as_int
        definition = ALID_BY_ID.get(alid)
        events.append(
            {
                "ts_ms": frame["ts_ms"],
                "seq": frame["seq"],
                "alid": alid,
                "set": bool(raw & 0x80),
                "personal_safety": bool(raw & 0x40),
                "text": body.child(2).as_str,
                "name": definition.name if definition else "",
                "severity": definition.severity if definition else "UNKNOWN",
                "cause": definition.cause if definition else "",
                "action": definition.action if definition else "",
            }
        )
    return events


# ---------------------------------------------------------------------- Trace
def _trace_data(frames: list[dict[str, Any]]) -> dict[str, Any]:
    config: dict[str, Any] = {}
    samples: list[dict[str, Any]] = []
    for frame in frames:
        label = frame.get("label")
        if label == "S2F23 W":
            body = decode_body(frame)
            if body is not None and len(body) >= 5:
                config = {
                    "trid": body.child(0).as_int,
                    "dspers": body.child(1).as_str,
                    "totsmp": body.child(2).as_int,
                    "repgsz": body.child(3).as_int,
                    "svids": [item.as_int for item in body.child(4).children],
                    "ts_ms": frame["ts_ms"],
                }
        elif label == "S6F1":
            body = decode_body(frame)
            if body is None or len(body) < 4:
                continue
            values: dict[str, float] = {}
            for group in body.children[4:]:
                if len(group) >= 2:
                    values[group.child(0).as_str] = _as_number(group.child(1))
            samples.append(
                {
                    "ts_ms": frame["ts_ms"],
                    "seq": frame["seq"],
                    "smpln": body.child(2).as_int,
                    "trid": body.child(1).as_int,
                    "values": values,
                }
            )

    dspers_s = _dspers_seconds(config.get("dspers", "")) if config else 0.0
    gaps = _trace_gaps(samples, dspers_s)
    duplicates = _trace_duplicates(samples)
    jitter = _trace_jitter(samples)

    series: dict[str, list[dict[str, float]]] = {}
    for sample in samples:
        for name, value in sample["values"].items():
            series.setdefault(name, []).append({"ts_ms": sample["ts_ms"], "value": value})

    return {
        "config": config,
        "samples": samples,
        "series": series,
        "gaps": gaps,
        "duplicates": duplicates,
        "jitter": jitter,
        "dspers_s": dspers_s,
    }


def _trace_duplicates(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """采样序号不再递增：重复上报或乱序到达。"""
    duplicates: list[dict[str, Any]] = []
    for previous, current in zip(samples, samples[1:]):
        delta = current["smpln"] - previous["smpln"]
        if delta <= 0:
            duplicates.append(
                {
                    "from_seq": previous["seq"],
                    "to_seq": current["seq"],
                    "from_ts_ms": previous["ts_ms"],
                    "to_ts_ms": current["ts_ms"],
                    "smpln": current["smpln"],
                    "reason": f"采样序号未递增（{previous['smpln']}→{current['smpln']}）",
                }
            )
    return duplicates


def _trace_jitter(samples: list[dict[str, Any]]) -> dict[str, float]:
    """采样间隔统计。DSPER 是承诺值，实际间隔的抖动反映机台采样线程的稳定性。"""
    intervals = [(later["ts_ms"] - earlier["ts_ms"]) / 1000 for earlier, later in zip(samples, samples[1:])]
    if not intervals:
        return {"count": 0, "mean_s": 0.0, "max_s": 0.0, "stdev_s": 0.0}
    return {
        "count": len(intervals),
        "mean_s": round(sum(intervals) / len(intervals), 3),
        "max_s": round(max(intervals), 3),
        "stdev_s": round(statistics.pstdev(intervals), 3) if len(intervals) > 1 else 0.0,
    }


def _trace_gaps(samples: list[dict[str, Any]], dspers_s: float) -> list[dict[str, Any]]:
    gaps: list[dict[str, Any]] = []
    for previous, current in zip(samples, samples[1:]):
        delta = current["smpln"] - previous["smpln"]
        interval = (current["ts_ms"] - previous["ts_ms"]) / 1000
        reasons = []
        if delta > 1:
            reasons.append(f"采样序号跳变 {previous['smpln']}→{current['smpln']}（缺 {delta - 1} 个样本）")
        if dspers_s and interval > dspers_s * 1.6:
            reasons.append(f"采样间隔 {interval:.1f}s 超过 DSPER {dspers_s:.0f}s 的 1.6 倍")
        if reasons:
            gaps.append(
                {
                    "from_seq": previous["seq"],
                    "to_seq": current["seq"],
                    "from_ts_ms": previous["ts_ms"],
                    "to_ts_ms": current["ts_ms"],
                    "missing": max(0, delta - 1),
                    "reasons": reasons,
                }
            )
    return gaps


def _dspers_seconds(text: str) -> float:
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) < 6:
        return 0.0
    return float(int(digits[0:2]) * 3600 + int(digits[2:4]) * 60 + int(digits[4:6]))


def _as_number(item: Item) -> float:
    value = item.scalar
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0
