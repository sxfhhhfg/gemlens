"""GemLens 命令行入口。

设计原则：每个子命令都能单独用于现场，不要求装服务器、不要求联网——
产线 EAP 机器通常没有外网。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any

from . import __version__
from .capture import Recorder
from .forensics import Capture, analyze, load, render_markdown
from .gem.scenario import SCENARIOS, list_scenarios, run_scenario
from .hsms.frame import CONTROL_NAMES, HsmsFrameError, HsmsMessage
from .secs import Item, SecsDecodeError, SecsMessage, parse_message

__all__ = ["main"]


# ---------------------------------------------------------------------- decode
def _cmd_decode(args: argparse.Namespace) -> int:
    if args.sml:
        try:
            message = parse_message(args.sml)
        except Exception as exc:  # noqa: BLE001
            print(f"SML 解析失败：{exc}", file=sys.stderr)
            return 1
        print(f"报文: {message.label}")
        if message.body is not None:
            print(f"消息体: {message.body.encode().hex(' ')}")
        return 0

    text = args.hex or ""
    if not text:
        print("需要 --hex 或 --sml", file=sys.stderr)
        return 2
    try:
        raw = bytes.fromhex(text.replace(" ", "").replace("\n", "").replace("-", ""))
    except ValueError:
        print("hex 无法解析", file=sys.stderr)
        return 2

    if args.body:
        try:
            item = Item.decode(raw)[0]
        except SecsDecodeError as exc:
            print(f"消息体解析失败：{exc}", file=sys.stderr)
            return 1
        print(item.to_sml())
        return 0

    try:
        message, _ = HsmsMessage.decode(raw)
    except HsmsFrameError as exc:
        print(f"不是完整 HSMS 报文：{exc}", file=sys.stderr)
        return 1

    print(f"帧长度      : {len(raw)} bytes（头部 10 + 消息体 {len(message.body)}）")
    if message.is_control:
        name = CONTROL_NAMES.get(message.stype, f"Control.{message.stype}")
        print(f"控制报文    : {name}（SType={message.stype}）")
        if message.stype in (2, 4):
            print(f"状态码      : {message.status}")
    else:
        print(f"Session ID  : {message.session_id}")
        print(f"Stream/Func : S{message.stream}F{message.function}{'  (W-bit=1)' if message.wbit else ''}")
    print(f"System Bytes: 0x{message.system_bytes:08X} ({message.system_bytes})")
    print(f"PType/SType : {message.ptype}/{message.stype}")
    print(f"消息体 hex  : {message.body.hex(' ')}")
    if message.body and not message.is_control:
        try:
            print("\nSML:")
            print(message.to_secs().to_sml())
        except SecsDecodeError as exc:
            print(f"\n[!] 消息体解析失败：{exc}")
            return 1
    return 0


# ---------------------------------------------------------------------- simulate
def _cmd_scenarios(args: argparse.Namespace) -> int:
    rows = list_scenarios()
    width = max(len(row["key"]) for row in rows)
    for row in rows:
        print(f"{row['key']:<{width}}  {row['title']}")
        print(f"{'':<{width}}  {row['summary']}")
        print(f"{'':<{width}}  期望检出: {', '.join(row['expected']) or '（无，应保持零误报）'}")
        print()
    return 0


def _cmd_simulate(args: argparse.Namespace) -> int:
    logger = print if args.verbose else None
    started = time.time()
    print(f"运行剧本 {args.scenario} ...", file=sys.stderr)
    recorder = run_scenario(args.scenario, logger=logger)
    output = args.out or os.path.join("captures", f"{args.scenario}.jsonl")
    os.makedirs(os.path.dirname(os.path.abspath(output)), exist_ok=True)
    recorder.write(output)
    elapsed = time.time() - started
    print(
        f"完成：{len(recorder.frames)} 帧 / {len(recorder.faults)} 条注入真值 / "
        f"{recorder.duration_s}s 采集 / {elapsed:.1f}s 耗时",
        file=sys.stderr,
    )
    print(output)
    if args.report:
        analysis = analyze(Capture.from_recorder(recorder))
        _write_report(analysis, args.report)
        print(args.report, file=sys.stderr)
    return 0


# ---------------------------------------------------------------------- analyze
def _cmd_analyze(args: argparse.Namespace) -> int:
    capture = load(args.input)
    analysis = analyze(capture)
    summary = analysis["summary"]
    print(f"抓包      : {args.input}")
    print(f"报文/事务 : {summary['frames']} / {summary['transactions']}")
    print(f"时长      : {summary['duration_s']}s")
    print(f"结论      : {summary['verdict']}")
    for finding in analysis["findings"]:
        print(f"  [{finding['severity']:>8}] {finding['code']}  {finding['title']}")
    if args.json:
        with open(args.json, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(analysis, handle, ensure_ascii=False, indent=2)
        print(f"JSON 已写入 {args.json}", file=sys.stderr)
    if args.md:
        _write_report(analysis, args.md)
        print(f"报告已写入 {args.md}", file=sys.stderr)
    return 0


def _write_report(analysis: dict[str, Any], path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(render_markdown(analysis))


# ---------------------------------------------------------------------- serve
def _cmd_serve(args: argparse.Namespace) -> int:
    from .api.server import serve

    serve(host=args.host, port=args.port, preload=args.preload)
    return 0


# ---------------------------------------------------------------------- selftest
def _cmd_selftest(args: argparse.Namespace) -> int:
    keys = list(SCENARIOS) if not args.only else args.only
    print(f"GemLens {__version__} 自检：{len(keys)} 个剧本\n")
    header = f"{'剧本':<16}{'帧数':>6}{'期望':>6}{'检出':>6}{'漏检':>6}{'附带':>6}  结果"
    print(header)
    print("-" * len(header))
    failures = 0
    total_expected = 0
    total_hit = 0
    started = time.time()
    for key in keys:
        scenario = SCENARIOS[key]
        recorder = run_scenario(key)
        analysis = analyze(Capture.from_recorder(recorder))
        detected = {finding["code"] for finding in analysis["findings"]}
        expected = set(scenario.expected)
        missing = expected - detected
        extra = detected - expected
        total_expected += len(expected)
        total_hit += len(expected & detected)
        # 基线剧本的额外发现即为误报，视为失败
        false_positive = bool(extra) and not expected
        ok = not missing and not false_positive
        failures += 0 if ok else 1
        print(
            f"{key:<16}{len(recorder.frames):>6}{len(expected):>6}{len(expected & detected):>6}"
            f"{len(missing):>6}{len(extra):>6}  {'PASS' if ok else 'FAIL'}"
        )
        if args.verbose or not ok:
            for code in sorted(missing):
                print(f"    ! 漏检 {code}")
            for code in sorted(extra):
                print(f"    ~ 附带 {code}")
        if args.save:
            os.makedirs(args.save, exist_ok=True)
            recorder.write(os.path.join(args.save, f"{key}.jsonl"))
            _write_report(analysis, os.path.join(args.save, f"{key}.md"))
    elapsed = time.time() - started
    print("-" * len(header))
    recall = (total_hit / total_expected * 100) if total_expected else 100.0
    print(f"检出率 {total_hit}/{total_expected} = {recall:.1f}%   用时 {elapsed:.1f}s")
    if args.save:
        print(f"抓包与报告已写入 {args.save}")
    if failures:
        print(f"{failures} 个剧本未通过", file=sys.stderr)
        return 1
    print("全部通过")
    return 0


# ---------------------------------------------------------------------- 入口
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gemlens",
        description="GemLens —— 半导体设备 SECS/GEM 通讯取证与可观测性工具包",
    )
    parser.add_argument("--version", action="version", version=f"gemlens {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_decode = sub.add_parser("decode", help="解码一条 HSMS 报文或 SML 片段")
    p_decode.add_argument("--hex", help="完整帧 hex（含 4 字节长度前缀）")
    p_decode.add_argument("--sml", help="SML 文本（S1F13 W + 数据项）")
    p_decode.add_argument("--body", action="store_true", help="把 --hex 当作纯消息体解析")
    p_decode.set_defaults(func=_cmd_decode)

    p_list = sub.add_parser("scenarios", help="列出内置取证剧本")
    p_list.set_defaults(func=_cmd_scenarios)

    p_sim = sub.add_parser("simulate", help="运行剧本并保存抓包")
    p_sim.add_argument("--scenario", required=True, choices=list(SCENARIOS))
    p_sim.add_argument("--out", help="输出 jsonl 路径（默认 captures/<scenario>.jsonl）")
    p_sim.add_argument("--report", help="同时输出 Markdown 报告")
    p_sim.add_argument("-v", "--verbose", action="store_true", help="打印会话日志")
    p_sim.set_defaults(func=_cmd_simulate)

    p_analyze = sub.add_parser("analyze", help="分析抓包文件")
    p_analyze.add_argument("input", help="jsonl 或 text 抓包")
    p_analyze.add_argument("--md", help="输出 Markdown 报告")
    p_analyze.add_argument("--json", help="输出分析 JSON")
    p_analyze.set_defaults(func=_cmd_analyze)

    p_serve = sub.add_parser("serve", help="启动 Web 取证分析台")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8770)
    p_serve.add_argument("--preload", help="预生成指定剧本的数据（逗号分隔）")
    p_serve.set_defaults(func=_cmd_serve)

    p_test = sub.add_parser("selftest", help="跑全部剧本并校验检出率")
    p_test.add_argument("--only", nargs="*", help="只跑指定剧本")
    p_test.add_argument("--save", help="把抓包与报告写入目录")
    p_test.add_argument("-v", "--verbose", action="store_true")
    p_test.set_defaults(func=_cmd_selftest)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
