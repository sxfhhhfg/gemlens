"""取证层测试：事务配对、规则命中、报告与日志摄取。"""

from __future__ import annotations

import os

import pytest

from gemlens.capture import record_from_message
from gemlens.forensics import Capture, analyze, load, loads, render_markdown
from gemlens.hsms.frame import HsmsMessage, select_req, select_rsp
from gemlens.secs import A, B, L, U4, SecsMessage

EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples")


def make_capture(entries, timers=None) -> Capture:
    """``entries`` 为 ``[(ts_ms, dir, HsmsMessage)]``。"""
    records = []
    for index, (ts_ms, direction, message) in enumerate(entries, start=1):
        records.append(
            record_from_message(direction, message, message.encode(), seq=index, epoch_ms=ts_ms)
        )
    meta = {"type": "meta", "schema": 1, "timers": timers or {"t3": 1.0, "t5": 0.3, "t6": 1.0}}
    return Capture(meta=meta, records=records)


def data(stream: int, function: int, body=None, wbit: bool = False, system_bytes: int = 1) -> HsmsMessage:
    message = SecsMessage(stream, function, wbit=wbit, body=body)
    return HsmsMessage.from_secs(message, system_bytes, session_id=1)


def codes(analysis) -> set[str]:
    return {finding["code"] for finding in analysis["findings"]}


# ---------------------------------------------------------------------- 事务
def test_request_reply_pairing_ignores_session_id() -> None:
    """请求与回复的 Session ID 不同（各自是发送方 Device ID），配对只能靠 system bytes。"""
    capture = make_capture(
        [
            (0, "H2E", select_req(1)),
            (5, "E2H", select_rsp(1)),
            (10, "H2E", data(1, 1, wbit=True, system_bytes=7)),
            (18, "E2H", data(1, 2, body=L(A("MDLN")), system_bytes=7)),
        ]
    )
    analysis = analyze(capture)
    txn = [t for t in analysis["transactions"] if t["label"] == "S1F1 W"][0]
    assert txn["status"] == "ok"
    assert txn["latency_ms"] == pytest.approx(8.0, abs=0.5)
    assert analysis["summary"]["timeouts"] == 0
    assert analysis["summary"]["orphans"] == 0


def test_unanswered_primary_becomes_timeout() -> None:
    capture = make_capture(
        [
            (0, "H2E", data(1, 3, body=L(A("SV:RFReflectedPower")), wbit=True, system_bytes=9)),
            (3000, "E2H", select_rsp(1)),
        ]
    )
    analysis = analyze(capture)
    assert "HSMS-T3-TIMEOUT" in codes(analysis)
    assert analysis["summary"]["timeouts"] == 1


def test_negative_ack_is_reported() -> None:
    capture = make_capture(
        [
            (0, "H2E", data(2, 33, body=L(U4(0), L()), wbit=True, system_bytes=3)),
            (6, "E2H", data(2, 34, body=B([1]), system_bytes=3)),
        ]
    )
    analysis = analyze(capture)
    assert "SECS-NEGATIVE-ACK" in codes(analysis)


def test_trace_sequence_gap_is_detected() -> None:
    def sample(smpln: int) -> HsmsMessage:
        body = L(U4(0), U4(1), U4(smpln), A("20261229120000" + "00"), L(A("SV:RFReflectedPower"), U4(smpln)))
        return data(6, 1, body=body, system_bytes=100 + smpln)

    capture = make_capture(
        [
            (0, "H2E", data(2, 23, body=L(U4(1), A("000001"), U4(0), U4(0), L(U4(1003))), wbit=True, system_bytes=2)),
            (50, "E2H", data(2, 24, body=B([0]), system_bytes=2)),
            (1000, "E2H", sample(1)),
            (2000, "E2H", sample(2)),
            (4000, "E2H", sample(4)),
        ]
    )
    analysis = analyze(capture)
    assert "E30-TRACE-GAP" in codes(analysis)
    assert analysis["trace"]["gaps"][0]["missing"] == 1


def test_alarm_flood_threshold() -> None:
    entries = [(0, "H2E", select_req(1)), (5, "E2H", select_rsp(1))]
    for index in range(4):
        entries.append(
            (100 + index * 500, "E2H", data(5, 1, body=L(B([0x80]), U4(1003), A("He Backside Leak")), system_bytes=10 + index))
        )
    analysis = analyze(make_capture(entries))
    assert "E5-ALARM-FLOOD" in codes(analysis)


# ---------------------------------------------------------------------- 链路中断与 T3 的区分
def test_transaction_lost_on_reconnect_is_not_counted_as_timeout() -> None:
    """请求之后出现新的 Select.req：事务随旧连接丢失，不能算"机台不回"。"""
    capture = make_capture(
        [
            (0, "H2E", select_req(1)),
            (5, "E2H", select_rsp(1)),
            (10, "H2E", data(2, 41, body=L(A("START"), L()), wbit=True, system_bytes=20)),
            (400, "H2E", select_req(2)),
            (405, "E2H", select_rsp(2)),
        ]
    )
    analysis = analyze(capture)
    assert analysis["summary"]["lost"] == 1
    assert analysis["summary"]["timeouts"] == 0
    assert "HSMS-TXN-LOST-ON-DISCONNECT" in codes(analysis)
    assert "HSMS-T3-TIMEOUT" not in codes(analysis)


def test_unanswered_request_without_reconnect_stays_timeout() -> None:
    capture = make_capture(
        [
            (0, "H2E", data(1, 3, body=L(A("SV:RFReflectedPower")), wbit=True, system_bytes=9)),
            (3000, "E2H", select_rsp(1)),
        ]
    )
    analysis = analyze(capture)
    assert analysis["summary"]["lost"] == 0
    assert "HSMS-TXN-LOST-ON-DISCONNECT" not in codes(analysis)


# ---------------------------------------------------------------------- Trace 重复
def test_trace_duplicate_sample_is_detected() -> None:
    def sample(smpln: int, system_bytes: int) -> HsmsMessage:
        body = L(U4(0), U4(1), U4(smpln), A("2026122912000000"), L(A("SV:RFReflectedPower"), U4(smpln)))
        return data(6, 1, body=body, system_bytes=system_bytes)

    capture = make_capture(
        [
            (0, "H2E", data(2, 23, body=L(U4(1), A("000001"), U4(0), U4(0), L(U4(1001))), wbit=True, system_bytes=2)),
            (50, "E2H", data(2, 24, body=B([0]), system_bytes=2)),
            (1000, "E2H", sample(1, 101)),
            (2000, "E2H", sample(2, 102)),
            (3000, "E2H", sample(2, 103)),
        ]
    )
    analysis = analyze(capture)
    assert "E30-TRACE-DUPLICATE" in codes(analysis)
    assert len(analysis["trace"]["duplicates"]) == 1
    # 序号未递增不等于缺口，两条规则不能互相冒充
    assert "E30-TRACE-GAP" not in codes(analysis)


# ---------------------------------------------------------------------- 报警抖动
def _alarm(ts_ms: int, alid: int, set_: bool, system_bytes: int) -> tuple[int, str, HsmsMessage]:
    return (
        ts_ms,
        "E2H",
        data(5, 1, body=L(B([0x80 if set_ else 0x00]), U4(alid), A("RF Reflected Power High")), system_bytes=system_bytes),
    )


def test_alarm_chatter_is_detected() -> None:
    entries = [(0, "H2E", select_req(1)), (5, "E2H", select_rsp(1))]
    for index in range(3):
        entries.append(_alarm(100 + index * 500, 1001, True, 40 + index))
    entries.append(_alarm(1700, 1001, False, 49))
    assert "E5-ALARM-CHATTER" in codes(analyze(make_capture(entries)))


def test_alarm_chatter_ignores_wide_spread() -> None:
    """同样 3 次 SET 但横跨 40s：这是正常的多片加工，不是抖动。"""
    entries = [(0, "H2E", select_req(1)), (5, "E2H", select_rsp(1))]
    for index in range(3):
        entries.append(_alarm(100 + index * 20_000, 1001, True, 60 + index))
    assert "E5-ALARM-CHATTER" not in codes(analyze(make_capture(entries)))


# ---------------------------------------------------------------------- 控制状态事件
def _control_state_event(ts_ms: int, state: str, system_bytes: int) -> tuple[int, str, HsmsMessage]:
    body = L(U4(0), U4(1), L(L(U4(1000), L(A(state)))))
    return (ts_ms, "E2H", data(6, 11, body=body, system_bytes=system_bytes))


def test_control_state_unreported_is_detected() -> None:
    """请求与回复落在同一毫秒（同一事件循环 tick）也必须能配对成功。"""
    capture = make_capture(
        [
            (0, "H2E", select_req(1)),
            (5, "E2H", select_rsp(1)),
            (10, "H2E", data(1, 17, wbit=True, system_bytes=30)),
            (10, "E2H", data(1, 18, body=B([0]), system_bytes=30)),
        ]
    )
    assert "GEM-CONTROL-STATE-UNREPORTED" in codes(analyze(capture))


def test_control_state_event_before_reply_is_accepted() -> None:
    """机台先改状态再回 S1F18 是常见实现，不能算"没上报"。"""
    capture = make_capture(
        [
            (0, "H2E", select_req(1)),
            (5, "E2H", select_rsp(1)),
            (10, "H2E", data(1, 17, wbit=True, system_bytes=30)),
            (12, "E2H", _control_state_event(12, "ONLINE_REMOTE", 31)[2]),
            (20, "E2H", data(1, 18, body=B([0]), system_bytes=30)),
        ]
    )
    assert "GEM-CONTROL-STATE-UNREPORTED" not in codes(analyze(capture))


# ---------------------------------------------------------------------- 端到端
#: 示例抓包的期望检出结果——刻意**独立**于 ``gemlens.gem.scenario`` 里的
#: ``expected``：如果两边共用一份数据，测试就退化成"自己证明自己对"。
EXAMPLE_EXPECTED: dict[str, set[str]] = {
    "baseline": set(),
    "rf-drift": {"E5-ALARM-PRECEDED-BY-DRIFT"},
    "t3-timeout": {"HSMS-T3-TIMEOUT"},
    "trace-gap": {"E30-TRACE-GAP"},
    "link-flap": {"HSMS-TXN-LOST-ON-DISCONNECT", "GEM-RECONNECT-NO-COMMS"},
    "config-miss": {"GEM-EVENT-LINK-MISSING", "GEM-EVENT-POLL-EMPTY"},
    "alarm-storm": {"E5-ALARM-FLOOD"},
    "alarm-chatter": {"E5-ALARM-CHATTER", "E5-ALARM-FLOOD"},
    "state-silent": {"GEM-CONTROL-STATE-UNREPORTED"},
}


@pytest.mark.parametrize("name,expected", sorted(EXAMPLE_EXPECTED.items()))
def test_example_capture_matches_expected_findings(name: str, expected: set[str]) -> None:
    path = os.path.join(EXAMPLES, f"{name}.jsonl")
    if not os.path.exists(path):
        pytest.skip(f"缺少示例抓包 {name}.jsonl")
    analysis = analyze(load(path))
    assert codes(analysis) == expected


@pytest.mark.parametrize("name", sorted(EXAMPLE_EXPECTED))
def test_example_report_exists(name: str) -> None:
    """示例报告必须与抓包成对出现，README 里的链接才不会是死链。"""
    assert os.path.exists(os.path.join(EXAMPLES, f"{name}.md")), f"缺少示例报告 {name}.md"


# ---------------------------------------------------------------------- 报告与摄取
def test_report_renders_key_sections() -> None:
    analysis = analyze(load(os.path.join(EXAMPLES, "t3-timeout.jsonl"))) if os.path.exists(
        os.path.join(EXAMPLES, "t3-timeout.jsonl")
    ) else analyze(make_capture([(0, "H2E", select_req(1)), (10, "E2H", select_rsp(1))]))
    markdown = render_markdown(analysis)
    assert "# SECS/GEM 通讯取证报告" in markdown
    assert "## 快速处置顺序" in markdown
    assert "## 1. 关键指标" in markdown
    assert "## 2. 异常清单" in markdown
    # 报告的"局限"章节是这份工具可信度的一部分，不能被删掉
    assert "## 7. 本次采集的局限" in markdown
    assert "链路中断丢失" in markdown


def test_text_log_ingest() -> None:
    raw = select_req(1).encode().hex()
    text = f"# 现场导出\n2026-12-29T10:00:00.000+08:00 H2E {raw}\n"
    capture = loads(text)
    assert len(capture.frames) == 1
    assert capture.frames[0]["label"] == "Select.req"


def test_invalid_text_log_raises() -> None:
    with pytest.raises(ValueError):
        loads("2026-12-29T10:00:00+08:00 H2E zz")
