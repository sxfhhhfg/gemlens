"""取证规则引擎。

每条规则都只依赖**报文字面证据**，不做猜测。这是刻意的设计取向：
一条结论如果无法在抓包里指到具体某条报文，就不该写进报告——
否则工具会变成"又一个会误报的监控系统"。

规则命名约定：``协议层-现象``。编号不参与逻辑，只做排序与索引，
方便在 docs/rules.md 里逐条对照处置手册。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from ..gem.model import ALID_BY_ID, CEID_BY_ID, RPTID_DEFS, SVID_BY_ID, SVID_BY_NAME
from .timeline import decode_body

__all__ = ["RULES", "evaluate"]

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}

#: 回复报文 → 应答码字段名
_ACK_LABELS: dict[str, str] = {
    "S1F14": "COMMACK",
    "S1F16": "OFLACK",
    "S1F18": "ONLACK",
    "S2F24": "TIAACK",
    "S2F32": "TIACK",
    "S2F34": "DRACK",
    "S2F36": "LRACK",
    "S2F38": "ERACK",
    "S2F42": "HCACK",
    "S5F4": "ACKC5",
    "S6F2": "ACKC6",
    "S6F12": "ACKC6",
}

#: 慢回复阈值（毫秒）
SLOW_REPLY_MS = 1000.0
#: 报警风暴窗口（毫秒）与次数阈值
FLOOD_WINDOW_MS = 15_000.0
FLOOD_MIN_EVENTS = 3


@dataclass
class _Context:
    timeline: dict[str, Any]
    frames: list[dict[str, Any]] = field(default_factory=list)
    reports: dict[int, list[str]] = field(default_factory=dict)
    links: dict[int, list[int]] = field(default_factory=dict)
    enabled: set[int] = field(default_factory=set)
    enabled_all: bool = False

    def __post_init__(self) -> None:
        self.frames = self.timeline["frames"]
        self._parse_gem_config()

    def _parse_gem_config(self) -> None:
        known_ceids = {d.ceid for d in CEID_BY_ID.values()}
        for frame in self.frames:
            body = decode_body(frame)
            if body is None:
                continue
            label = frame.get("label")
            if label == "S2F33 W" and len(body) >= 2:
                definitions = body.child(1).children
                if not definitions:
                    self.reports.clear()
                for entry in definitions:
                    if len(entry) >= 2:
                        self.reports[entry.child(0).as_int] = [item.as_str for item in entry.child(1).children]
            elif label == "S2F35 W" and len(body) >= 2:
                links = body.child(1).children
                if not links:
                    self.links.clear()
                for entry in links:
                    if len(entry) >= 2:
                        self.links[entry.child(0).as_int] = [item.as_int for item in entry.child(1).children]
            elif label == "S2F37 W" and len(body) >= 2:
                enable_item = body.child(0)
                enable = bool(enable_item.value[0]) if isinstance(enable_item.value, list) and enable_item.value else False
                ceids = [item.as_int for item in body.child(1).children]
                if not ceids:
                    ceids = sorted(known_ceids)
                    self.enabled_all = enable
                if enable:
                    self.enabled.update(ceids)
                else:
                    self.enabled.difference_update(ceids)


def _finding(
    code: str,
    severity: str,
    title: str,
    detail: str,
    evidence: Iterable[dict[str, Any]] = (),
    remediation: str = "",
    metric: str | None = None,
) -> dict[str, Any]:
    items = []
    for frame in list(evidence)[:8]:
        items.append(
            {
                "seq": frame.get("seq"),
                "ts": frame.get("ts"),
                "ts_ms": frame.get("ts_ms"),
                "dir": frame.get("dir"),
                "label": frame.get("label"),
                "brief": (frame.get("body_brief") or "")[:120],
            }
        )
    return {
        "code": code,
        "severity": severity,
        "title": title,
        "detail": detail,
        "evidence": items,
        "remediation": remediation,
        "metric": metric,
    }


# ---------------------------------------------------------------------- 链路层
def _rule_t3_timeout(ctx: _Context) -> list[dict[str, Any]]:
    t3_ms = float(ctx.timeline["timers"].get("t3", 45.0)) * 1000
    timeouts = [t for t in ctx.timeline["transactions"] if t["status"] == "timeout"]
    if not timeouts:
        return []
    labels: dict[str, int] = {}
    for txn in timeouts:
        labels[txn["label"]] = labels.get(txn["label"], 0) + 1
    summary = "、".join(f"{label}×{count}" for label, count in labels.items())
    return [
        _finding(
            "HSMS-T3-TIMEOUT",
            "critical",
            f"{len(timeouts)} 个请求在 T3（{t3_ms / 1000:g}s）内没有收到回复",
            f"未闭合事务：{summary}。注意区分三种成因：①链路丢包/设备未送达；"
            "②机台收到但处理超时；③回复发了但被中间设备丢弃。抓包点决定结论方向——"
            "本采集点位于 Host 侧，因此\"没有回复\"等价于\"Host 网卡上没看到\"。"
            "因链路重建而丢失的事务单独归类为 `HSMS-TXN-LOST-ON-DISCONNECT`，不在此列。",
            evidence=[{"seq": t["request"]["seq"], "ts": t["request"]["ts"], "dir": t["request"]["dir"], "label": t["request"]["label"], "body_brief": t["request"].get("body_brief")} for t in timeouts],
            remediation=(
                "1) 用同 system bytes 的请求在机台侧抓包，确认是否收到；"
                "2) 收到未回 → 查机台 GEM 实现/线程阻塞；未收到 → 查交换机、防火墙空闲断链、VLAN；"
                "3) 核对两端 T3 配置是否一致（Host 45s / 机台 45s 是常见默认值）。"
            ),
            metric=f"{len(timeouts)} timeouts",
        )
    ]


def _rule_orphan_reply(ctx: _Context) -> list[dict[str, Any]]:
    orphans = [t for t in ctx.timeline["transactions"] if t["status"] == "orphan"]
    if not orphans:
        return []
    return [
        _finding(
            "HSMS-ORPHAN-REPLY",
            "warning",
            f"{len(orphans)} 个回复找不到对应的请求",
            "回复的 system bytes 在抓包中没有对应的 primary。常见于：Host 重启后重发、"
            "机台重复回复、或抓包起点晚于事务起点（采集窗口被截断）。",
            evidence=[t["response"] for t in orphans if t.get("response")],
            remediation="确认抓包是否从连接建立开始；若抓包完整，检查机台是否对同一 system bytes 重复应答。",
        )
    ]


def _rule_duplicate_sysbytes(ctx: _Context) -> list[dict[str, Any]]:
    duplicates = [t for t in ctx.timeline["transactions"] if t["status"] == "duplicate"]
    if not duplicates:
        return []
    return [
        _finding(
            "HSMS-SYSBYTES-REUSE",
            "critical",
            "同一 system bytes 在上一个事务未完成时被复用",
            "两端的 system bytes 生成器发生了碰撞。后果是请求与回复错配——"
            "现象上看是\"机台回了但内容是上一次的\"，极难排查。",
            evidence=[t["request"] for t in duplicates if t.get("request")],
            remediation="检查 Host 侧 system bytes 分配逻辑是否线程安全、是否在重连后被重置。",
        )
    ]


def _rule_not_selected_data(ctx: _Context) -> list[dict[str, Any]]:
    selected = False
    offenders = []
    for frame in ctx.frames:
        stype = frame.get("stype") or 0
        if stype == 2 and frame.get("status") == 0:
            selected = True
        elif stype == 9:
            selected = False
        elif stype == 0 and not selected:
            offenders.append(frame)
    if not offenders:
        return []
    return [
        _finding(
            "HSMS-NOT-SELECTED-DATA",
            "critical",
            "在 Select 完成前收到了数据报文",
            "HSMS-SS 规定未 Select 不得收发数据报文，接收方应回 Reject.req。"
            "这类报文会被对端丢弃，表现为\"机台一直在发但 Host 什么都收不到\"。",
            evidence=offenders,
            remediation="检查两端会话状态机；机台侧在链路重建后应立即停止上报，等 Host 重新 Select。",
        )
    ]


def _rule_select_reject(ctx: _Context) -> list[dict[str, Any]]:
    bad = [f for f in ctx.frames if f.get("stype") == 2 and (f.get("status") or 0) != 0]
    if not bad:
        return []
    return [
        _finding(
            "HSMS-SELECT-REJECT",
            "critical",
            "Select 被拒绝，链路无法进入 Selected 状态",
            "状态码含义：1=Not Ready（机台未就绪）、2=Already Active（已有会话）、3=Not Supported。",
            evidence=bad,
            remediation="1/2 通常是机台侧已有 Host 会话未释放，重启 EAP 或清机台会话；3 需确认设备是否支持该 SType。",
        )
    ]


# ---------------------------------------------------------------------- SECS 层
def _rule_decode_error(ctx: _Context) -> list[dict[str, Any]]:
    bad = [f for f in ctx.frames if f.get("decode_error")]
    if not bad:
        return []
    return [
        _finding(
            "SECS-DECODE-ERROR",
            "critical",
            f"{len(bad)} 条报文的消息体无法按 E5 解析",
            "消息体字节不符合 SECS-II 数据项语法。常见原因：链路错帧、厂商扩展了非标准格式、"
            "或长度字段写错。机台侧通常会回 S9F7（Illegal Data）。",
            evidence=bad,
            remediation="展开该条报文的 hex 逐字节比对 E5 头部（format code + length），确认是否为错帧。",
        )
    ]


def _rule_negative_ack(ctx: _Context) -> list[dict[str, Any]]:
    findings = []
    for frame in ctx.frames:
        label = frame.get("label", "")
        if label not in _ACK_LABELS:
            continue
        body = decode_body(frame)
        if body is None:
            continue
        value = _ack_value(body)
        if value == 0:
            continue
        findings.append(
            _finding(
                "SECS-NEGATIVE-ACK",
                "warning",
                f"{label} 返回非 0 应答码（{_ACK_LABELS[label]}={value}）",
                "机台明确拒绝了 Host 的请求，后续所有依赖该配置的行为都不会生效。"
                "这是\"配置命令发出去了但没生效\"的第一现场。",
                evidence=[frame],
                remediation="按应答码语义排查：参数越界、VID/RPTID 未定义、当前状态不允许该操作。",
            )
        )
    return findings


def _rule_slow_reply(ctx: _Context) -> list[dict[str, Any]]:
    slow = [t for t in ctx.timeline["transactions"] if (t.get("latency_ms") or 0) > SLOW_REPLY_MS]
    if not slow:
        return []
    worst = max(slow, key=lambda t: t["latency_ms"] or 0)
    return [
        _finding(
            "SECS-SLOW-REPLY",
            "warning",
            f"{len(slow)} 个事务回复超过 {SLOW_REPLY_MS / 1000:g}s",
            f"最慢一次 {worst['latency_ms'] / 1000:.2f}s（{worst['label']}）。"
            "慢回复会挤占 T3 预算，是\"偶发超时\"的常见前兆。",
            evidence=[t["request"] for t in slow if t.get("request")],
            remediation="观察慢回复是否集中在特定功能（如 S1F3 大列表、S2F33 全量下发），并检查机台 CPU/线程占用。",
            metric=f"max {worst['latency_ms']:.0f}ms",
        )
    ]


# ---------------------------------------------------------------------- GEM 层
def _rule_event_link_missing(ctx: _Context) -> list[dict[str, Any]]:
    if not ctx.enabled:
        return []
    unlinked = [ceid for ceid in sorted(ctx.enabled) if ceid not in ctx.links]
    if not unlinked:
        return []
    names = "、".join(f"CEID {ceid}({CEID_BY_ID[ceid].name})" if ceid in CEID_BY_ID else f"CEID {ceid}" for ceid in unlinked)
    enable_frames = [f for f in ctx.frames if f.get("label") == "S2F37 W"]
    return [
        _finding(
            "GEM-EVENT-LINK-MISSING",
            "critical",
            "事件已使能，但没有关联到任何报告（缺 S2F35）",
            f"{names} 出现在 S2F37 的使能列表里，但抓包中不存在把它们关联到 RPTID 的 S2F35。"
            "GEM 的规则是：**报告要有定义（S2F33）、事件要关联报告（S2F35）、事件要使能（S2F37）**，"
            "三者缺一，机台都不会上报。Host 侧看到的现象就是\"机台不发事件\"。",
            evidence=enable_frames,
            remediation="补发 S2F35，把每个使能的 CEID 关联到已定义的 RPTID；下发后必须检查 LRACK=0。",
        )
    ]


def _rule_event_pair_mismatch(ctx: _Context) -> list[dict[str, Any]]:
    """事件的"成对性"：有 Start 没 End 说明末尾事件丢了。

    这比"某事件从未上报"可靠得多——它给出的是**确切的丢失**，而不是猜测。
    """
    counts = ctx.timeline["ceids"]
    pairs = ((10, 11), (20, 21))
    findings = []
    for start_ceid, end_ceid in pairs:
        started = counts.get(start_ceid, 0)
        ended = counts.get(end_ceid, 0)
        if started > ended:
            start_name = CEID_BY_ID[start_ceid].name if start_ceid in CEID_BY_ID else str(start_ceid)
            end_name = CEID_BY_ID[end_ceid].name if end_ceid in CEID_BY_ID else str(end_ceid)
            findings.append(
                _finding(
                    "GEM-EVENT-PAIR-MISMATCH",
                    "warning",
                    f"事件不成对：{start_name} {started} 次，{end_name} 仅 {ended} 次",
                    "GEM 事件是成对语义（Start/End、Set/Cleared）。只收到前半段会让 Host 侧的"
                    "状态机永远停在\"进行中\"：晶圆计数虚高、可用率虚低、批次永远不结束。"
                    "成因通常是链路在临界时刻断链，或机台尾事件的上报条件被提前关闭。",
                    evidence=[f for f in ctx.frames if f.get("label") == "S6F11"][-4:],
                    remediation="核对机台尾事件的触发条件；对关键事件启用 W-bit 或增加 Host 侧超时补偿逻辑。",
                )
            )
    return findings


def _rule_poll_empty(ctx: _Context) -> list[dict[str, Any]]:
    """S6F15 点播返回空报告 —— 事件没有关联任何报告。"""
    offenders = []
    for frame in ctx.frames:
        if frame.get("label") != "S6F16":
            continue
        body = decode_body(frame)
        if body is None or len(body) < 3:
            continue
        if not body.child(2).children:
            offenders.append(frame)
    if not offenders:
        return []
    return [
        _finding(
            "GEM-EVENT-POLL-EMPTY",
            "critical",
            "S6F15 主动点播事件，机台返回空报告",
            "Host 点播事件（S6F15）时，机台应即时回送该事件关联的所有报告。返回空列表说明"
            "该 CEID 在机台侧没有关联任何 RPTID——这与\"机台不发事件\"是同一个根因的不同表现。",
            evidence=offenders,
            remediation="下发 S2F35 把该 CEID 关联到已定义的 RPTID，并确认 LRACK=0。",
        )
    ]


def _rule_rpt_undefined(ctx: _Context) -> list[dict[str, Any]]:
    offenders = []
    for frame in ctx.frames:
        if frame.get("label") != "S6F11":
            continue
        body = decode_body(frame)
        if body is None or len(body) < 3:
            continue
        for entry in body.child(2).children:
            rptid = entry.child(0).as_int
            if rptid not in ctx.reports:
                offenders.append(frame)
                break
    if not offenders:
        return []
    return [
        _finding(
            "GEM-RPT-UNDEFINED",
            "warning",
            "事件上报引用了未定义的 RPTID",
            "机台上报的 S6F11 里包含 Host 从未通过 S2F33 定义的 RPTID。两端报告定义不一致，"
            "Host 侧解析必然错位（常见表现：值全空、字段错行）。",
            evidence=offenders,
            remediation="对比两端报告定义表；机台重启后应重新下发 S2F33/S2F35/S2F37。",
        )
    ]


def _rule_reconnect_no_comms(ctx: _Context) -> list[dict[str, Any]]:
    selects = [f for f in ctx.frames if f.get("stype") == 2 and (f.get("status") or 0) == 0]
    if len(selects) < 2:
        return []
    last_select = selects[-1]
    afterwards = [f for f in ctx.frames if f["ts_ms"] > last_select["ts_ms"]]
    if any(f.get("label") == "S1F13 W" for f in afterwards):
        return []
    return [
        _finding(
            "GEM-RECONNECT-NO-COMMS",
            "critical",
            "链路重建后没有重新建立通讯（缺 S1F13/S1F14）",
            f"抓包中共有 {len(selects)} 次成功的 Select，最后一次之后没有任何 S1F13。"
            "GEM 要求通讯中断后必须重新走 Establish Communications；否则 Host 侧的"
            "状态视图（在线/离线、报警、事件订阅）与实际机台状态不一致，后续所有事件都可能丢失。",
            evidence=selects[-2:],
            remediation="在 Host 的重连逻辑里补 S1F13 与 S1F17，并在机台侧断链时把控制状态复位为 Offline。",
        )
    ]


# ---------------------------------------------------------------------- E30 / E5
def _rule_trace_gap(ctx: _Context) -> list[dict[str, Any]]:
    gaps = ctx.timeline["trace"]["gaps"]
    if not gaps:
        return []
    missing = sum(gap["missing"] for gap in gaps)
    frames = [f for f in ctx.frames if f.get("seq") in {gap["to_seq"] for gap in gaps}]
    return [
        _finding(
            "E30-TRACE-GAP",
            "critical",
            f"E30 Trace 出现 {len(gaps)} 处数据缺口（共缺 {missing} 个样本）",
            "采样序号（SMPLN）跳变说明中间样本没有到达 Host。SPC/APC 用的是这些数据，"
            "缺口不会报错，只会让后续分析静默失真——这是最贵的一类通讯问题。",
            evidence=frames,
            remediation="先确认丢帧方向（本例为 E2H）；若为机台侧采样线程丢拍，需查机台 CPU 与 trace 队列深度。",
            metric=f"{missing} samples missing",
        )
    ]


def _rule_trace_no_data(ctx: _Context) -> list[dict[str, Any]]:
    config = ctx.timeline["trace"]["config"]
    if not config:
        return []
    samples = ctx.timeline["trace"]["samples"]
    if samples:
        return []
    return [
        _finding(
            "E30-TRACE-NO-DATA",
            "critical",
            "Trace 已启动但没有任何 S6F1 数据上报",
            "S2F23 被接受（TIAACK=0），却收不到采样。常见原因：SVID 未定义、"
            "机台局部变量不可采样、或机台在 Trace 启动后进入离线。",
            evidence=[f for f in ctx.frames if f.get("label") in ("S2F23 W", "S2F24")],
            remediation="先用 S1F11 校验 SVID 是否存在，再用 S6F19 直接点播对应 RPTID 验证取值链路。",
        )
    ]


def _rule_alarm_flood(ctx: _Context) -> list[dict[str, Any]]:
    sets = [alarm for alarm in ctx.timeline["alarms"] if alarm["set"]]
    if len(sets) < FLOOD_MIN_EVENTS:
        return []
    best: list[dict[str, Any]] = []
    for index, alarm in enumerate(sets):
        window = [a for a in sets[index:] if a["ts_ms"] - alarm["ts_ms"] <= FLOOD_WINDOW_MS]
        if len(window) > len(best):
            best = window
    if len(best) < FLOOD_MIN_EVENTS:
        return []
    codes = sorted({a["alid"] for a in best})
    return [
        _finding(
            "E5-ALARM-FLOOD",
            "warning",
            f"{FLOOD_WINDOW_MS / 1000:g}s 内触发 {len(best)} 次报警（涉及 {len(codes)} 个 ALID）",
            "报警风暴会让操作员失去对报警的信任（报警疲劳/Alarm Fatigue），"
            "进而习惯性静音，真正致命的报警被淹没。工程上应先做报警去抖与根因合并，"
            "而不是让每片、每分钟都单独上抛。",
            evidence=[f for f in ctx.frames if f.get("label") == "S5F1"][:8],
            remediation="对同一 ALID 设置触发/复位滞环与最小间隔；对同一根因（如气源压力）合并为主报警+子报警。",
            metric=f"{len(best)} alarms / {FLOOD_WINDOW_MS / 1000:g}s",
        )
    ]


def _rule_alarm_stuck(ctx: _Context) -> list[dict[str, Any]]:
    stuck = []
    active: dict[int, dict[str, Any]] = {}
    for alarm in ctx.timeline["alarms"]:
        if alarm["set"]:
            active[alarm["alid"]] = alarm
        else:
            active.pop(alarm["alid"], None)
    end_ms = ctx.timeline["end_ms"]
    for alid, alarm in active.items():
        if end_ms - alarm["ts_ms"] > 10_000:
            stuck.append((alid, alarm))
    if not stuck:
        return []
    details = "、".join(f"ALID {alid}（{alarm['name'] or alarm['text']}）持续 {int((end_ms - alarm['ts_ms']) / 1000)}s" for alid, alarm in stuck)
    return [
        _finding(
            "E5-ALARM-STUCK",
            "warning",
            "报警触发后在采集结束前一直未解除",
            f"{details}。长时间不解除的报警通常意味着机台进入停机等待人工介入，"
            "或报警复位路径本身有缺陷。",
            evidence=[alarm for _alid, alarm in stuck],
            remediation="确认机台是否真的停线；若已恢复但报警未清，检查报警复位（S5F3/机台本地清除）流程。",
        )
    ]


def _rule_unknown_alid(ctx: _Context) -> list[dict[str, Any]]:
    offenders = [alarm for alarm in ctx.timeline["alarms"] if alarm["severity"] == "UNKNOWN"]
    if not offenders:
        return []
    return [
        _finding(
            "E5-ALARM-UNKNOWN-ALID",
            "info",
            "上报了模型外的 ALID",
            "这些 ALID 不在 GemLens 的报警字典里（通常是厂商私有报警），处置建议需要补充到字典中，"
            "否则报告的根因分析会缺失。",
            evidence=[f for f in ctx.frames if f.get("label") == "S5F1"],
            remediation="把该 ALID 的文本、严重度、处置动作补进 gemlens/gem/model.py 的 ALID_DEFS。",
        )
    ]


def _rule_drift_before_alarm(ctx: _Context) -> list[dict[str, Any]]:
    series = ctx.timeline["trace"]["series"].get("SV:RFReflectedPower") or []
    if len(series) < 5:
        return []
    findings = []
    for alarm in ctx.timeline["alarms"]:
        if not alarm["set"] or alarm["alid"] != 1001:
            continue
        window = [point for point in series if alarm["ts_ms"] - 120_000 <= point["ts_ms"] <= alarm["ts_ms"]]
        if len(window) < 5:
            continue
        mid = len(window) // 2
        peak_first = max(point["value"] for point in window[:mid])
        peak_last = max(point["value"] for point in window[mid:])
        if peak_first <= 0:
            continue
        growth = (peak_last - peak_first) / peak_first
        if growth < 0.5:
            continue
        window_samples = [
            sample
            for sample in ctx.timeline["trace"]["samples"]
            if alarm["ts_ms"] - 120_000 <= sample["ts_ms"] <= alarm["ts_ms"]
        ]
        seqs = {sample["seq"] for sample in window_samples}
        findings.append(
            _finding(
                "E5-ALARM-PRECEDED-BY-DRIFT",
                "critical",
                f"报警发生前反射功率峰值已上升 {growth * 100:.0f}%，属可预测的漂移型失效",
                f"报警时刻前 {len(window)} 个 Trace 样本显示 SV:RFReflectedPower 峰值由 "
                f"{peak_first:.1f}W 升至 {peak_last:.1f}W，且跨越了多次加工。"
                "这说明 ALID 1001 只是\"最后一根稻草\"，真正的失效在更早的片号上已经开始；"
                "只按报警时间点做复盘会漏掉根因。",
                evidence=[frame for frame in ctx.frames if frame.get("seq") in seqs][-8:],
                remediation=(
                    "把 SV:RFReflectedPower 的\"跨片峰值\"纳入 SPC 监控并设置预警线（如报警阈值的 60%），"
                    "在报警前触发匹配网络 PM，而不是等停线。"
                ),
                metric=f"+{growth * 100:.0f}%",
            )
        )
        break
    return findings


# ---------------------------------------------------------------------- 汇总
def _rule_txn_lost(ctx: _Context) -> list[dict[str, Any]]:
    """事务随链路中断丢失 —— 与 T3 超时是两回事。"""
    lost = [t for t in ctx.timeline["transactions"] if t["status"] == "lost"]
    if not lost:
        return []
    labels: dict[str, int] = {}
    for txn in lost:
        labels[txn["label"]] = labels.get(txn["label"], 0) + 1
    summary = "、".join(f"{label}×{count}" for label, count in labels.items())
    return [
        _finding(
            "HSMS-TXN-LOST-ON-DISCONNECT",
            "warning",
            f"{len(lost)} 个事务随链路中断一起丢失（不是 T3 超时）",
            f"未闭合事务：{summary}。判定依据：请求之后又出现了新的 Select.req，"
            "说明链路曾断开并重建，事务是随旧连接一起被丢弃的。"
            "这与\"机台收到但不回\"是两种不同的故障——前者查网络/交换机/网线，"
            "后者查机台 GEM 实现，处置方向完全相反。",
            evidence=[
                {
                    "seq": t["request"]["seq"],
                    "ts": t["request"]["ts"],
                    "ts_ms": t["request"].get("ts_ms"),
                    "dir": t["request"].get("dir"),
                    "label": t["request"]["label"],
                    "body_brief": t["request"].get("body_brief"),
                }
                for t in lost
            ],
            remediation=(
                "Host 重连后必须重建会话并按业务重要性重放未完成事务（例如未确认的 S2F41 START）；"
                "机台侧应在断链时把控制状态复位为 Offline，避免\"以为自己还在线\"。"
            ),
            metric=f"{len(lost)} lost",
        )
    ]


def _rule_trace_duplicate(ctx: _Context) -> list[dict[str, Any]]:
    duplicates = ctx.timeline["trace"].get("duplicates") or []
    if not duplicates:
        return []
    seqs = {item["to_seq"] for item in duplicates}
    return [
        _finding(
            "E30-TRACE-DUPLICATE",
            "warning",
            f"Trace 采样序号出现 {len(duplicates)} 次重复或倒退",
            "同一个 SMPLN 被重复上报，或样本乱序到达。重复数据等价于给某些时间点加权，"
            "会污染 SPC 的均值与标准差；乱序则让趋势分析出现回勾，误导漂移判断。"
            "常见成因：机台重发、中间网关重传、或两个 Trace 任务复用了同一个 TRID。",
            evidence=[frame for frame in ctx.frames if frame.get("seq") in seqs],
            remediation="检查机台 Trace 发送队列与网关重试策略；确认没有两个 Trace 任务使用同一 TRID。",
            metric=f"{len(duplicates)} duplicates",
        )
    ]


def _rule_alarm_chatter(ctx: _Context) -> list[dict[str, Any]]:
    by_alid: dict[int, list[dict[str, Any]]] = {}
    for alarm in ctx.timeline["alarms"]:
        by_alid.setdefault(alarm["alid"], []).append(alarm)

    offenders = []
    for alid, events in by_alid.items():
        sets = [event for event in events if event["set"]]
        clears = [event for event in events if not event["set"]]
        if len(sets) < 3:
            continue
        span = (sets[-1]["ts_ms"] - sets[0]["ts_ms"]) / 1000
        if span > 30:
            continue
        offenders.append((alid, len(sets), len(clears), span))
    if not offenders:
        return []

    detail_text = "；".join(
        f"ALID {alid}（{ALID_BY_ID[alid].name if alid in ALID_BY_ID else '未登记'}）"
        f"在 {span:.0f}s 内 SET {sets_count} 次/CLEAR {clears_count} 次"
        for alid, sets_count, clears_count, span in offenders
    )
    return [
        _finding(
            "E5-ALARM-CHATTER",
            "warning",
            f"{len(offenders)} 个报警在阈值附近反复抖动",
            f"{detail_text}。抖动说明触发条件正好落在工艺正常波动区间内："
            "阈值定得太紧，或缺少滞环（Hysteresis）与最小保持时间。"
            "它比\"报警多\"更危险——操作员很快会把这个 ALID 当噪声忽略。",
            evidence=[frame for frame in ctx.frames if frame.get("label") == "S5F1"][:8],
            remediation="给该 ALID 加触发/复位滞环与最小保持时间（例如 SET 后 30s 内不重复报），并复核阈值是否合理。",
            metric=f"{offenders[0][1]} sets",
        )
    ]


def _rule_control_state_unreported(ctx: _Context) -> list[dict[str, Any]]:
    """S1F17 被接受却没有控制状态事件：Host 只能自己猜机台在不在线。"""
    by_seq = {frame.get("seq"): frame for frame in ctx.frames}
    accepted: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for txn in ctx.timeline["transactions"]:
        request, response = txn.get("request"), txn.get("response")
        if not request or not response or request.get("label") != "S1F17 W":
            continue
        if txn["status"] != "ok":
            continue
        # 按事务配对拿回复，而不是按时间戳找"之后的第一条 S1F18"：
        # 同一事件循环 tick 内请求与回复的 ts_ms 可能完全相同，用 > 会漏配。
        request_frame = by_seq.get(request.get("seq"))
        reply_frame = by_seq.get(response.get("seq"))
        if request_frame is None or reply_frame is None:
            continue
        body = decode_body(reply_frame)
        if body is None or _ack_value(body) != 0:
            continue
        accepted.append((request_frame, reply_frame))
    if not accepted:
        return []

    events = ctx.timeline["events"]
    missing = [
        (request, reply)
        for request, reply in accepted
        # 状态事件可能先于 S1F18 应答发出（机台先改状态再回话），
        # 因此以"上线请求"为基准，并留 200ms 时钟偏斜余量。
        if not any(event["ceid"] == 1 and event["ts_ms"] >= request["ts_ms"] - 200 for event in events)
    ]
    if not missing:
        return []
    return [
        _finding(
            "GEM-CONTROL-STATE-UNREPORTED",
            "critical",
            "上线成功但机台没有上报控制状态变化（CEID 1）",
            "S1F17 已被接受（ONLACK=0），但采集窗口内没有对应的 ControlStateChange 事件。"
            "GEM 要求控制状态变化必须上报——Host 侧的\"在线/离线\"视图靠它驱动，"
            "而不是靠 S1F18 的应答码。缺了它，Host 只能把命令发出去却不知道机台是否真的进入 Remote。",
            evidence=[frame for pair in missing for frame in pair],
            remediation="机台侧在 Offline↔Online 切换后必须发 CEID 1（报告里带 DV:ControlState）；"
            "Host 侧不要用 S1F18 的 ONLACK 代替状态事件。",
        )
    ]


RULES: tuple[tuple[str, Any], ...] = (
    ("HSMS-T3-TIMEOUT", _rule_t3_timeout),
    ("HSMS-TXN-LOST-ON-DISCONNECT", _rule_txn_lost),
    ("HSMS-ORPHAN-REPLY", _rule_orphan_reply),
    ("HSMS-SYSBYTES-REUSE", _rule_duplicate_sysbytes),
    ("HSMS-NOT-SELECTED-DATA", _rule_not_selected_data),
    ("HSMS-SELECT-REJECT", _rule_select_reject),
    ("SECS-DECODE-ERROR", _rule_decode_error),
    ("SECS-NEGATIVE-ACK", _rule_negative_ack),
    ("SECS-SLOW-REPLY", _rule_slow_reply),
    ("GEM-CONTROL-STATE-UNREPORTED", _rule_control_state_unreported),
    ("GEM-EVENT-LINK-MISSING", _rule_event_link_missing),
    ("GEM-EVENT-PAIR-MISMATCH", _rule_event_pair_mismatch),
    ("GEM-EVENT-POLL-EMPTY", _rule_poll_empty),
    ("GEM-RPT-UNDEFINED", _rule_rpt_undefined),
    ("GEM-RECONNECT-NO-COMMS", _rule_reconnect_no_comms),
    ("E30-TRACE-GAP", _rule_trace_gap),
    ("E30-TRACE-DUPLICATE", _rule_trace_duplicate),
    ("E30-TRACE-NO-DATA", _rule_trace_no_data),
    ("E5-ALARM-FLOOD", _rule_alarm_flood),
    ("E5-ALARM-CHATTER", _rule_alarm_chatter),
    ("E5-ALARM-STUCK", _rule_alarm_stuck),
    ("E5-ALARM-UNKNOWN-ALID", _rule_unknown_alid),
    ("E5-ALARM-PRECEDED-BY-DRIFT", _rule_drift_before_alarm),
)


def evaluate(timeline: dict[str, Any]) -> list[dict[str, Any]]:
    ctx = _Context(timeline=timeline)
    findings: list[dict[str, Any]] = []
    for _code, rule in RULES:
        try:
            findings.extend(rule(ctx))
        except Exception as exc:  # noqa: BLE001 - 单条规则出错不应让整份报告失效
            findings.append(
                _finding(
                    "RULES-INTERNAL-ERROR",
                    "info",
                    f"规则 {_code} 执行异常",
                    f"{type(exc).__name__}: {exc}",
                    remediation="这是 GemLens 自身的缺陷，请附抓包提 issue。",
                )
            )
    findings.sort(
        key=lambda item: (
            SEVERITY_ORDER.get(item["severity"], 9),
            item["evidence"][0]["seq"] if item["evidence"] else 0,
        )
    )
    return findings


def _ack_value(body: Any) -> int:
    target = body
    if target.is_list:
        if not target.children:
            return 0
        target = target.children[0]
    if isinstance(target.value, (bytes, bytearray)):
        return int(target.value[0]) if target.value else 0
    if isinstance(target.value, list):
        if not target.value:
            return 0
        first = target.value[0]
        return int(first) if isinstance(first, (int, float, bool)) else 0
    if isinstance(target.value, bool):
        return 1 if target.value else 0
    return 0
