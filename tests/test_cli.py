"""CLI 冒烟测试：命令的对外行为（退出码、输出、落盘文件）是对外契约。"""

from __future__ import annotations

import json
import os

import pytest

from gemlens.cli import main
from gemlens.secs import A, L, SecsMessage
from gemlens.hsms.frame import HsmsMessage

EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples")


def frame_hex() -> str:
    message = HsmsMessage.from_secs(SecsMessage(1, 13, wbit=True, body=L(A("HOST"), A("1.0.0"))), 1)
    return message.encode().hex()


def test_scenarios_lists_every_builtin(capsys) -> None:
    assert main(["scenarios"]) == 0
    out = capsys.readouterr().out
    for key in ("baseline", "t3-timeout", "link-flap", "state-silent"):
        assert key in out
    assert "期望检出" in out


def test_decode_hex_prints_header_and_sml(capsys) -> None:
    assert main(["decode", "--hex", frame_hex()]) == 0
    out = capsys.readouterr().out
    assert "S1F13" in out
    assert "W-bit=1" in out
    assert "0x00000001" in out
    assert "SML" in out


def test_decode_body_only(capsys) -> None:
    body = L(A("SV:RFReflectedPower")).encode().hex()
    assert main(["decode", "--hex", body, "--body"]) == 0
    assert "SV:RFReflectedPower" in capsys.readouterr().out


def test_decode_without_input_is_usage_error(capsys) -> None:
    assert main(["decode"]) == 2
    assert "需要 --hex 或 --sml" in capsys.readouterr().err


def test_decode_rejects_broken_hex(capsys) -> None:
    assert main(["decode", "--hex", "zz"]) == 2
    assert "hex 无法解析" in capsys.readouterr().err


@pytest.mark.skipif(not os.path.exists(os.path.join(EXAMPLES, "t3-timeout.jsonl")), reason="缺少示例抓包")
def test_analyze_writes_report_and_json(tmp_path, capsys) -> None:
    report = tmp_path / "report.md"
    payload = tmp_path / "analysis.json"
    code = main(
        ["analyze", os.path.join(EXAMPLES, "t3-timeout.jsonl"), "--md", str(report), "--json", str(payload)]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "HSMS-T3-TIMEOUT" in out
    assert "# SECS/GEM 通讯取证报告" in report.read_text(encoding="utf-8")
    data = json.loads(payload.read_text(encoding="utf-8"))
    # Web 分析台与 Markdown 报告共用同一份结构，字段名是对外契约
    for key in ("meta", "summary", "timeline", "transactions", "states", "alarms", "trace", "findings"):
        assert key in data
