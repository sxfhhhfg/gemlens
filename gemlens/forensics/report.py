"""Markdown 取证报告。

报告的读者是产线工程师与设备厂商，所以每一节都按"结论 → 证据 → 处置"排：
他们不需要看懂 SML，只需要知道**现在该动哪一颗螺丝**。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

__all__ = ["render_markdown"]

_SEVERITY_BADGE = {"critical": "🔴 严重", "warning": "🟠 警告", "info": "🔵 提示"}


def render_markdown(analysis: dict[str, Any]) -> str:
    meta = analysis["meta"]
    summary = analysis["summary"]
    findings = analysis["findings"]
    insights = analysis.get("insights", {})
    timers = analysis.get("timers", {})
    start_ms = analysis["timeline"][0]["ts_ms"] if analysis["timeline"] else 0

    lines: list[str] = []
    lines.append("# SECS/GEM 通讯取证报告")
    lines.append("")
    lines.append(
        "> 由 [GemLens](https://github.com/) 生成 · "
        f"采集点 `{meta.get('capture_point', 'host')}` · "
        f"剧本 `{meta.get('scenario', 'n/a')}` · "
        f"{datetime.now().astimezone().isoformat(timespec='seconds')}"
    )
    lines.append("")
    if meta.get("title"):
        lines.append(f"**场景**：{meta['title']}")
        lines.append("")
    lines.append(f"**结论**：{summary['verdict']}")
    lines.append("")

    # ---------------------------------------------------------------- 速览
    # 工程师打开报告只会看前 20 行，所以把"先动哪颗螺丝"提到最前面。
    lines.append("## 快速处置顺序")
    lines.append("")
    if findings:
        lines.append("按严重度与首次出现时间排序；判据与处置手册见 `docs/rules.md`。")
        lines.append("")
        for index, finding in enumerate(findings, start=1):
            badge = _SEVERITY_BADGE.get(finding["severity"], finding["severity"])
            lines.append(f"{index}. {badge} `{finding['code']}` · {finding['title']}")
            if finding.get("remediation"):
                lines.append(f"   → 处置：{finding['remediation']}")
        lines.append("")
    else:
        lines.append("本次采集未命中任何规则：通讯时序、事件/报告配置、报警与 Trace 上报在规则覆盖范围内均正常。")
        lines.append("")

    # ---------------------------------------------------------------- 概览
    severity = summary.get("severity", {})
    lines.append("## 1. 关键指标")
    lines.append("")
    lines.append("| 指标 | 值 | 说明 |")
    lines.append("| --- | --- | --- |")
    lines.append(f"| 报文总数 | {summary['frames']} | H2E {summary['directions'].get('H2E', 0)} / E2H {summary['directions'].get('E2H', 0)} |")
    lines.append(f"| 事务数 | {summary['transactions']} | 超时 {summary['timeouts']}，链路中断丢失 {summary.get('lost', 0)}，孤儿回复 {summary['orphans']} |")
    lines.append(f"| 采集时长 | {summary['duration_s']}s | 字节量 {summary['total_bytes']} B |")
    latency = summary.get("latency_ms", {})
    lines.append(f"| 回复时延 | p50 {latency.get('p50', 0)}ms / p95 {latency.get('p95', 0)}ms | max {latency.get('max', 0)}ms，样本 {latency.get('count', 0)} 条 |")
    lines.append(f"| 异常 | 🔴 {severity.get('critical', 0)} · 🟠 {severity.get('warning', 0)} · 🔵 {severity.get('info', 0)} | 详见第 2 节 |")
    if summary.get("decode_errors"):
        lines.append(f"| 解码失败 | {summary['decode_errors']} | 消息体无法按 E5 解析（现场常见于字节序或长度字段错误） |")
    lines.append(
        f"| 定时器 | T3={timers.get('t3')}s T5={timers.get('t5')}s T6={timers.get('t6')}s | "
        "SEMI 推荐 T3=45s，演示环境已压缩 |"
    )
    if insights:
        lines.append(
            f"| 生产 | {insights.get('wafers', 0)} 片 / 平均节拍 {insights.get('avg_cycle_s', 0)}s "
            f"/ {insights.get('throughput_wph', 0)} WPH | 由 S6F11 ProcessStart/End 推算（演示节拍已压缩） |"
        )
        lines.append(
            f"| 可用率 | {insights.get('availability', 0) * 100:.1f}% | "
            f"E10 生产时间 / 采集窗口 |"
        )
    lines.append("")

    # ---------------------------------------------------------------- 异常
    lines.append("## 2. 异常清单")
    lines.append("")
    if not findings:
        lines.append("未发现规则覆盖范围内的异常。")
        lines.append("")
    for index, finding in enumerate(findings, start=1):
        badge = _SEVERITY_BADGE.get(finding["severity"], finding["severity"])
        lines.append(f"### 2.{index} {badge} · `{finding['code']}` · {finding['title']}")
        lines.append("")
        lines.append(finding["detail"])
        lines.append("")
        if finding.get("evidence"):
            lines.append("**证据**")
            lines.append("")
            lines.append("| # | 时间 | 方向 | 报文 | 摘要 |")
            lines.append("| --- | --- | --- | --- | --- |")
            for item in finding["evidence"]:
                lines.append(
                    f"| {item.get('seq')} | {_rel(item.get('ts_ms'), start_ms, item.get('ts'))} | "
                    f"{item.get('dir')} | `{item.get('label')}` | {_escape(item.get('brief') or '')} |"
                )
            lines.append("")
        if finding.get("remediation"):
            lines.append(f"**处置建议**：{finding['remediation']}")
            lines.append("")

    # ---------------------------------------------------------------- 状态
    lines.append("## 3. 设备状态时间轴")
    lines.append("")
    bands = analysis["states"]["bands"]
    if bands:
        lines.append("| 起始 | 时长 | E79 状态 | E10 时间桶 | 来源 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for band in bands[:40]:
            lines.append(
                f"| {_rel(band['start_ms'], start_ms, None)} | {band['duration_s']}s | "
                f"{band['state']} | {band['e10']} | {band['source']} |"
            )
        lines.append("")
        lines.append("```")
        lines.extend(_ascii_bands(bands, start_ms))
        lines.append("```")
        lines.append("")
    else:
        lines.append("采集窗口内没有可重建的工艺状态事件（未使能 CEID 2/10/11，或事件未上报）。")
        lines.append("")

    # ---------------------------------------------------------------- 报警
    lines.append("## 4. 报警")
    lines.append("")
    alarms = analysis["alarms"]
    if alarms:
        lines.append("| 时间 | ALID | 动作 | 文本 | 严重度 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for alarm in alarms[:40]:
            lines.append(
                f"| {_rel(alarm['ts_ms'], start_ms, None)} | {alarm['alid']} "
                f"({alarm.get('name') or '-'}) | {'SET' if alarm['set'] else 'CLEAR'} | "
                f"{_escape(alarm['text'])} | {alarm.get('severity', '')} |"
            )
        lines.append("")
        causes = {}
        for alarm in alarms:
            if alarm["set"] and alarm.get("cause"):
                causes.setdefault(alarm["alid"], alarm)
        if causes:
            lines.append("**根因与处置**")
            lines.append("")
            for alid, alarm in causes.items():
                lines.append(f"- `ALID {alid}` {alarm['text']}：{alarm['cause']}；建议：{alarm['action']}")
            lines.append("")
    else:
        lines.append("无报警上报。")
        lines.append("")

    # ---------------------------------------------------------------- Trace
    lines.append("## 5. E30 Trace")
    lines.append("")
    trace = analysis["trace"]
    if trace["config"]:
        config = trace["config"]
        lines.append(
            f"- TRID `{config.get('trid')}`，DSPER `{config.get('dspers')}`，"
            f"TOTSMP `{config.get('totsmp')}`，RepGSZ `{config.get('repgsz')}`"
        )
        lines.append(f"- 采样数 **{len(trace['samples'])}**，缺口 **{len(trace['gaps'])}** 处，"
                     f"序号未递增 **{len(trace.get('duplicates', []))}** 处")
        jitter = trace.get("jitter") or {}
        if jitter.get("count"):
            lines.append(
                f"- 采样间隔：均值 {jitter['mean_s']}s / 最大 {jitter['max_s']}s / "
                f"标准差 {jitter['stdev_s']}s（DSPER 承诺 {trace.get('dspers_s', 0):.0f}s）"
            )
        if trace["series"]:
            lines.append("")
            lines.append("| 变量 | 样本 | 最小 | 最大 | 末值 |")
            lines.append("| --- | --- | --- | --- | --- |")
            for name, points in trace["series"].items():
                values = [point["value"] for point in points]
                lines.append(
                    f"| `{name}` | {len(values)} | {min(values):.2f} | {max(values):.2f} | {values[-1]:.2f} |"
                )
        if trace["gaps"]:
            lines.append("")
            lines.append("缺口明细：")
            lines.append("")
            for gap in trace["gaps"][:10]:
                lines.append(f"- `#{gap['from_seq']} → #{gap['to_seq']}`：{'；'.join(gap['reasons'])}")
        if trace.get("duplicates"):
            lines.append("")
            lines.append("序号未递增明细（重复或乱序上报）：")
            lines.append("")
            for duplicate in trace["duplicates"][:10]:
                lines.append(f"- `#{duplicate['from_seq']} → #{duplicate['to_seq']}`：{duplicate['reason']}")
        lines.append("")
    else:
        lines.append("本次采集未启动 Trace（无 S2F23）。")
        lines.append("")

    # ---------------------------------------------------------------- 报文分布
    lines.append("## 6. 报文分布（Top 15）")
    lines.append("")
    lines.append("| 报文 | 次数 |")
    lines.append("| --- | --- |")
    for label, count in list(summary["labels"].items())[:15]:
        lines.append(f"| `{label}` | {count} |")
    lines.append("")

    # ---------------------------------------------------------------- 局限
    # 一份只讲"发现了什么"的报告容易让人高估结论。把"这份报告证明不了什么"
    # 写清楚，比多写三条建议更能避免误判。
    lines.append("## 7. 本次采集的局限")
    lines.append("")
    for item in _limitations(analysis):
        lines.append(f"- {item}")
    lines.append("")

    # ---------------------------------------------------------------- 事务明细
    lines.append("## 8. 附：事务明细（前 40 条）")
    lines.append("")
    lines.append("状态含义：`ok` 已配对，`timeout` 等满 T3 无回复，`lost` 请求后链路重建（事务随旧连接丢失），"
                 "`orphan` 只有回复没有请求，`duplicate` 同一 system bytes 被并发复用。")
    lines.append("")
    lines.append("| # | 报文 | 状态 | 时延 | 请求时刻 | 摘要 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for txn in analysis["transactions"][:40]:
        request = txn.get("request") or {}
        response = txn.get("response") or {}
        latency = txn.get("latency_ms")
        lines.append(
            f"| {request.get('seq') or response.get('seq')} | `{txn['label']}` | {txn['status']} | "
            f"{'-' if latency is None else f'{latency}ms'} | "
            f"{_rel(request.get('ts_ms'), start_ms, request.get('ts'))} | "
            f"{_escape((request.get('body_brief') or '')[:60])} |"
        )
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(
        "规则说明与处置手册见 `docs/rules.md`；"
        "复现命令：`python -m gemlens simulate --scenario "
        f"{meta.get('scenario', '<name>')}`。"
    )
    lines.append("")
    return "\n".join(lines)


def _limitations(analysis: dict[str, Any]) -> list[str]:
    """按实际抓包内容生成"这份报告证明不了什么"。"""
    summary = analysis["summary"]
    timers = analysis.get("timers", {})
    trace = analysis["trace"]
    items: list[str] = []

    if summary["duration_s"] < 60:
        items.append(
            f"采集窗口只有 {summary['duration_s']}s：报警疲劳、匹配网络老化这类以小时乃至以天计的失效，"
            "不会被这个窗口覆盖，结论只对本次窗口负责。"
        )
    directions = summary.get("directions", {})
    if not directions.get("H2E"):
        items.append("只抓到 E2H 方向报文：无法测量回复时延，事务配对与超时判定全部失效。")
    elif not directions.get("E2H"):
        items.append("只抓到 H2E 方向报文：机台是否回复、回了什么均不可知。")
    t3 = timers.get("t3")
    if isinstance(t3, (int, float)) and t3 < 5:
        items.append(
            f"采集时 T3 被压缩为 {t3:g}s（演示环境）；真实产线通常为 45s，"
            "现场复核超时判定时应以该机台实际的 T3 配置为准。"
        )
    if not trace["config"]:
        items.append(
            "本次未启动 E30 Trace（无 S2F23）：没有过程数据，因此"
            "\"参数是否已经在报警前漂移\"这类判断不可用，需先让 Host 下发 Trace 再复测。"
        )
    if not analysis["states"]["bands"]:
        items.append(
            "窗口内没有可重建的工艺状态（无 S6F11 或 CEID 未使能）："
            "E10/E79 时间桶与节拍推算不可用。"
        )
    items.append(
        "规则只判定 SECS/GEM 通讯与配置层（E5/E30/E37）：不评估工艺配方与硬件是否正常，"
        "也不覆盖 E40/E94 作业管理、E87/E90 载具追踪与 E37 Block Transfer。"
    )
    items.append(
        "报文时间戳取自抓包点所在主机的时钟；若抓包点在交换机镜像口，"
        "毫秒级时延结论应以设备侧时间戳复核。"
    )
    return items


def _ascii_bands(bands: list[dict[str, Any]], start_ms: float) -> list[str]:
    total = max(1.0, bands[-1]["end_ms"] - start_ms)
    width = 56
    lines = []
    for band in bands[:30]:
        length = max(1, int(round(width * (band["duration_s"] * 1000) / total)))
        lines.append(
            f"{_rel(band['start_ms'], start_ms, None):>8}  {'█' * length:<{width}}  {band['state']:<10} ({band['e10']})"
        )
    return lines


def _rel(ts_ms: float | None, start_ms: float, fallback: str | None) -> str:
    if ts_ms is None:
        return fallback or "-"
    delta = (ts_ms - start_ms) / 1000
    minutes = int(delta // 60)
    seconds = delta - minutes * 60
    return f"{minutes:02d}:{seconds:04.1f}"


def _escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")
