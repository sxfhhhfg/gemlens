"""分析流水线：摄取 → 重建时间轴 → 跑规则 → 出指标。

对外只有 :func:`analyze` 一个入口，返回值就是 Web 分析台与 Markdown 报告
共用的数据结构。这种"单一数据结构"的设计让\"命令行看到的\"和\"网页看到的\"
永远一致，不会出现两套口径。
"""

from __future__ import annotations

from typing import Any

from ..gem.model import E10State
from .ingest import Capture
from .rules import evaluate
from .timeline import build_timeline

__all__ = ["analyze", "analyze_capture"]


def analyze(capture: Capture) -> dict[str, Any]:
    frames = capture.frames
    timers = capture.timers
    timeline = build_timeline(frames, timers)
    findings = evaluate(timeline)
    insights = _insights(timeline)

    severity_count = {"critical": 0, "warning": 0, "info": 0}
    for finding in findings:
        severity_count[finding["severity"]] = severity_count.get(finding["severity"], 0) + 1

    summary = dict(timeline["stats"])
    summary["findings"] = len(findings)
    summary["severity"] = severity_count
    summary["verdict"] = _verdict(findings, timeline)

    return {
        "meta": capture.meta,
        "summary": summary,
        "timeline": frames,
        "transactions": timeline["transactions"],
        "states": timeline["states"],
        "ceids": timeline["ceids"],
        "events": timeline["events"],
        "alarms": timeline["alarms"],
        "trace": timeline["trace"],
        "findings": findings,
        "insights": insights,
        # 注入真值只在演示剧本里存在，用于对照（详见 docs/rules.md）
        "faults": capture.faults,
        "timers": timers,
    }


def analyze_capture(capture: Capture) -> dict[str, Any]:
    """``analyze`` 的别名，保留给外部调用方。"""
    return analyze(capture)


def _verdict(findings: list[dict[str, Any]], timeline: dict[str, Any]) -> str:
    critical = [f for f in findings if f["severity"] == "critical"]
    warning = [f for f in findings if f["severity"] == "warning"]
    if critical:
        return f"发现 {len(critical)} 项通讯级故障，建议按报告顺序处理"
    if warning:
        return f"无致命故障，但有 {len(warning)} 项需要关注"
    if not timeline["frames"]:
        return "抓包为空"
    return "未发现规则覆盖范围内的异常"


def _insights(timeline: dict[str, Any]) -> dict[str, Any]:
    frames = timeline["frames"]
    if not frames:
        return {}
    start_ms = frames[0]["ts_ms"]
    total_ms = max(1.0, timeline["end_ms"] - start_ms)

    # E10 时间桶
    buckets: dict[str, float] = {state.value: 0.0 for state in E10State}
    for band in timeline["states"]["bands"]:
        key = band["e10"]
        if key in buckets:
            buckets[key] += band["duration_s"]
    productive = buckets.get(E10State.PRODUCTIVE.value, 0.0)
    availability = productive / (total_ms / 1000) if total_ms else 0.0

    # 节拍：ProcessStart → ProcessEnd
    starts = [e for e in timeline["events"] if e["ceid"] == 10]
    ends = [e for e in timeline["events"] if e["ceid"] == 11]
    cycles: list[float] = []
    for start_event in starts:
        for end_event in ends:
            if end_event["ts_ms"] > start_event["ts_ms"]:
                cycles.append(round((end_event["ts_ms"] - start_event["ts_ms"]) / 1000, 2))
                break

    alarms = timeline["alarms"]
    by_alid: dict[str, int] = {}
    for alarm in alarms:
        if alarm["set"]:
            key = f"ALID {alarm['alid']}"
            by_alid[key] = by_alid.get(key, 0) + 1

    trace = timeline["trace"]
    return {
        "wafers": len(starts),
        "cycle_times_s": cycles,
        "avg_cycle_s": round(sum(cycles) / len(cycles), 2) if cycles else 0.0,
        "throughput_wph": round(3600 / (sum(cycles) / len(cycles)), 1) if cycles else 0.0,
        "availability": round(availability, 3),
        "e10_seconds": {key: round(value, 2) for key, value in buckets.items() if value > 0},
        "alarm_sets": len([a for a in alarms if a["set"]]),
        "alarm_clears": len([a for a in alarms if not a["set"]]),
        "alarm_by_alid": dict(sorted(by_alid.items(), key=lambda kv: -kv[1])),
        "trace_samples": len(trace["samples"]),
        "trace_gaps": len(trace["gaps"]),
        "trace_duplicates": len(trace.get("duplicates", [])),
        "trace_jitter_s": (trace.get("jitter") or {}).get("stdev_s", 0.0),
        "trace_interval_s": (trace.get("jitter") or {}).get("mean_s", 0.0),
        "trace_svids": [SVID_NAME(svid) for svid in trace["config"].get("svids", [])] if trace["config"] else [],
    }


def SVID_NAME(svid: int) -> str:
    from ..gem.model import SVID_BY_ID

    definition = SVID_BY_ID.get(svid)
    return definition.name if definition else f"SVID:{svid}"
