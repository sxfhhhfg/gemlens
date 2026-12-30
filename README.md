# GemLens

[![ci](https://github.com/sxfhhhfg/gemlens/actions/workflows/ci.yml/badge.svg)](https://github.com/sxfhhhfg/gemlens/actions/workflows/ci.yml)
[![python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](#quick-start)
[![license](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**Communications forensics for SECS/GEM.** GemLens takes the message log between a semiconductor tool and its MES/EAP and turns it into a report that points at a specific frame at a specific moment — plus a browser console you can just open and read. A fault-injecting virtual tool ships in the repo, so every rule can be reproduced and re-verified.

Chinese version: [README.zh-CN.md](README.zh-CN.md).

Python ≥ 3.10, standard library only. `pip install` does not work on an EAP machine in the fab, and a tool that cannot be installed is a tool that does not exist there — so there are no third-party dependencies and no network access.

```bash
python -m gemlens selftest      # run 9 fault scenarios, verify 11/11 expected findings, zero false positives on the healthy baseline
python -m gemlens serve         # open the forensics console (http://127.0.0.1:8770)
```

![GemLens console — overview](docs/screenshots/overview.png)

## 1. The problem

Every interaction between a tool and MES/EAP goes through SECS-II / HSMS-SS (SEMI E5 / E37) and GEM (SEMI E30). The standards have not changed in decades; the debugging tooling around them barely moved:

- All you have is a hex dump, or a vendor-specific log format that has to be relearned per tool vendor;
- When something breaks it is tens of thousands of lines, and finding `S6F11` means `Ctrl+F`;
- "The tool didn't answer" assigns no responsibility: a switch dropping packets, a wedged thread on the tool, and a logic bug in the EAP are three different owners;
- An E30 trace that silently stops does not raise anything — SPC/APC data is quietly wrong until yield moves, several lots later;
- Alarms fire so often that operators mute them, and the one that mattered is buried.

All of these are link-layer problems whose cost lands on yield and throughput. GemLens is the translation layer from frames to process language; it is not tied to any vendor, only to the protocol.

## 2. What it actually answers

| Question on the floor | What GemLens returns |
| --- | --- |
| "T3 expired — whose fault is it?" | Transaction-level evidence: which system bytes, when it was sent, how long the reply never came, and whether it was *not delivered*, *delivered but unanswered*, or *answered but not received* |
| "Host sees no events; the tool says it sent them" | Checks the S2F33 define → S2F35 link → S2F37 enable chain and says exactly which step is broken |
| "There is a hole in the SPC data — who dropped it?" | Uses E30 `SMPLN` sequence numbers and `DSPER` intervals to locate the gap and count missing samples |
| "Too many alarms, operators stopped looking" | Detects alarm-storm windows and repeating alarms, and suggests root-cause consolidation |
| "Why was this downtime inevitable?" | Correlates alarms with trace trends: reflected power had already risen 382% before the alarm — a predictable drift-type failure |
| "The link flapped; is state consistent after reconnect?" | Checks whether S1F13/S1F17 are re-run, and separates "transactions lost with the link" from "tool received but never answered" |
| "The command was sent — did the tool actually move?" | Cross-checks the S1F17 request against CEID 1 control-state events instead of trusting the S1F18 ack code |
| "Which tool, which wafer, which state is this log?" | Rebuilds E79 process-state bands and E10 time buckets, then derives availability and cycle time |

## 3. Quick start

```bash
git clone https://github.com/sxfhhhfg/gemlens.git
cd gemlens

# 1) Self-test: 9 scenarios, each spinning up a virtual tool and a fault-injecting link
python -m gemlens selftest

# 2) Forensics console
python -m gemlens serve --port 8770

# 3) Run one scenario and write a capture plus a report
python -m gemlens simulate --scenario rf-drift --out captures/rf-drift.jsonl --report reports/rf-drift.md

# 4) Analyze any capture (GemLens jsonl, or a text log exported from the floor)
python -m gemlens analyze captures/rf-drift.jsonl --md reports/out.md

# 5) Decode a single message — the most used command on site
python -m gemlens decode --hex "00000026ffff810d0000000200000102410d5649525455414c2d45544348314105312e302e30"
```

Real `selftest` output (CLI strings are Chinese; frame counts vary by a few dozen per run):

```
GemLens 1.1.0 自检：9 个剧本

剧本                  帧数    期望    检出    漏检    附带  结果
--------------------------------------------------
baseline            65     0     0     0     0  PASS
rf-drift            91     1     1     0     0  PASS
t3-timeout          38     1     1     0     0  PASS
trace-gap           40     1     1     0     0  PASS
link-flap           42     2     2     0     0  PASS
config-miss         33     2     2     0     0  PASS
alarm-storm         79     1     1     0     0  PASS
alarm-chatter       75     2     2     0     0  PASS
state-silent        32     1     1     0     0  PASS
--------------------------------------------------
检出率 11/11 = 100.0%   用时 63.9s
全部通过
```

The first row is the baseline: a healthy scenario must produce zero findings. A troubleshooting tool that cries wolf twice gets uninstalled, and that threshold matters more than catching a few more cases.

Frame counts drift by a few dozen per run — the scenarios use real time and real TCP, not a mocked clock. The set of detected findings is stable.

## 4. The console

`python -m gemlens serve` gives five views: overview, message sequence, packet list (hex + SML side by side), state and trends, and findings. The front end is plain JavaScript and SVG — no build step, no CDN, so it also works on an isolated line. (The UI strings are Chinese; message names, stream/function and SML output are standard SEMI.)

**Message sequence** — the ladder is the whole conversation; red dashed rows are T3 timeouts that never closed, amber dashed rows are transactions lost when the link was rebuilt.

![GemLens console — HSMS message sequence](docs/screenshots/sequence.png)

**Packet detail** — raw bytes including the 4-byte length prefix, the decoded SML tree, transaction state and latency for the selected frame.

![GemLens console — packet detail with hex and SML](docs/screenshots/packet-detail.png)

**Findings** — severity-ordered, each linked to the frames that prove it, with a disposition advice line instead of a bare alert.

![GemLens console — findings](docs/screenshots/findings.png)

## 5. What the report looks like

Excerpt from `examples/rf-drift.md`, translated here — the generated report itself is in Chinese. Full reports are in [examples/](examples); captures run in real time, so peaks and percentages vary slightly per run:

```markdown
## Disposition order

1. 🔴 critical · `E5-ALARM-PRECEDED-BY-DRIFT` · reflected power peak rose 422% before the alarm
   → Do: put the "cross-wafer peak" of SV:RFReflectedPower under SPC with a warning line (e.g. 60% of the alarm
     threshold) and trigger match-network PM before the alarm, instead of waiting for the line to stop.

### 2.1 🔴 critical · `E5-ALARM-PRECEDED-BY-DRIFT` · reflected power peak rose 422% before the alarm

The 7 trace samples before the alarm show SV:RFReflectedPower peaking from 6.2 W to 32.3 W, across several
runs. ALID 1001 is only the last straw; the real failure started on earlier wafers, and a review anchored on the
alarm timestamp will miss the root cause.
```

The ordering is intentional: disposition order first, severity-sorted, each item with a concrete action; and the limitations of this capture at the end — how long the window was, whether T3 was compressed, which conclusions do not hold when trace was never started. A troubleshooting report that does not say "what this data cannot prove" is easily read as "no findings means no problems".

## 6. Architecture

```text
                 ┌──────────────────────────────────────────────────────┐
                 │                     GemLens                          │
                 └──────────────────────────────────────────────────────┘
   ┌────────────┐   ┌───────────────┐   ┌──────────────┐   ┌─────────────┐
   │  secs      │   │  hsms         │   │  gem         │   │  forensics  │
   │  E5 codec  │──▶│  E37 session  │──▶│  E30 model   │──▶│  analysis   │
   │  SML parse │   │  timers/ctrl  │   │  virtual tool│   │  txn/rules  │
   └────────────┘   │  fault proxy  │   │  GEM host    │   │  report     │
                    └───────────────┘   │  scenarios   │   └──────┬──────┘
                                        └──────────────┘          │
                                                                  ▼
                                                     ┌───────────────────────┐
                                                     │ CLI / Web / Markdown  │
                                                     └───────────────────────┘
```

Data flows one way through a single intermediate format (`capture`):

```text
live capture ─┐                                   ┌─▶ Markdown report
              ├─▶ capture (jsonl) ─▶ timeline ─▶ rules ─┤
imported log ─┘      one format        txn/state/trend  └─▶ console / JSON
```

Live capture and offline import meet at the same `Capture`, so downstream code is shared. "Capture first, analyze later" and "watch it live" can never disagree — two different answers is the fastest way for a troubleshooting tool to lose trust.

Layer boundaries and the trade-offs behind them are in [docs/architecture.md](docs/architecture.md).

## 7. Built-in scenarios

Each scenario starts a virtual etch tool (HSMS passive side), a programmable TCP link proxy and a GEM host, then produces one capture. The expected findings and the rule implementation share no code path, so `selftest` checks the rules objectively instead of proving itself right.

| Scenario | Injected fault | Expected finding |
| --- | --- | --- |
| `baseline` | none (healthy baseline) | none (zero false positives) |
| `rf-drift` | reflected power rises every wafer until it crosses the alarm threshold | `E5-ALARM-PRECEDED-BY-DRIFT` |
| `t3-timeout` | link drops an E2H frame; S1F3 never gets a reply | `HSMS-T3-TIMEOUT` |
| `trace-gap` | random frame loss makes trace sample sequence jump | `E30-TRACE-GAP` |
| `link-flap` | TCP flap; host reconnects without a new S1F13 | `HSMS-TXN-LOST-ON-DISCONNECT`, `GEM-RECONNECT-NO-COMMS` |
| `config-miss` | event enabled but the S2F35 link was never made | `GEM-EVENT-LINK-MISSING`, `GEM-EVENT-POLL-EMPTY` |
| `alarm-storm` | He leak plus particle and gas-supply faults, alarms in a burst | `E5-ALARM-FLOOD` |
| `alarm-chatter` | reflected power hovering at the threshold, crossing repeatedly | `E5-ALARM-CHATTER`, `E5-ALARM-FLOOD` |
| `state-silent` | S1F17 accepted but the tool never reports control-state events | `GEM-CONTROL-STATE-UNREPORTED` |

## 8. Rule catalogue (23 rules)

| ID | Severity | Symptom |
| --- | --- | --- |
| `HSMS-T3-TIMEOUT` | critical | primary got no reply within T3 |
| `HSMS-TXN-LOST-ON-DISCONNECT` | warning | transaction lost with the link (reported separately from T3 timeouts) |
| `HSMS-ORPHAN-REPLY` | warning | reply with no matching request |
| `HSMS-SYSBYTES-REUSE` | critical | system bytes reused while a transaction was still open |
| `HSMS-NOT-SELECTED-DATA` | critical | data messages exchanged before Select completed |
| `HSMS-SELECT-REJECT` | critical | Select rejected, link never reaches Selected |
| `SECS-DECODE-ERROR` | critical | message body violates E5 syntax |
| `SECS-NEGATIVE-ACK` | warning | non-zero ack code (COMMACK/DRACK/LRACK/HCACK…) |
| `SECS-SLOW-REPLY` | warning | reply latency eats the T3 budget |
| `GEM-CONTROL-STATE-UNREPORTED` | critical | online succeeded but no CEID 1 control-state event |
| `GEM-EVENT-LINK-MISSING` | critical | event enabled but not linked to a report (S2F35 missing) |
| `GEM-EVENT-POLL-EMPTY` | critical | S6F15 poll returns an empty report |
| `GEM-EVENT-PAIR-MISMATCH` | warning | Start/End, Set/Cleared events not paired |
| `GEM-RPT-UNDEFINED` | warning | report references an undefined RPTID |
| `GEM-RECONNECT-NO-COMMS` | critical | no new S1F13 after the link was rebuilt |
| `E30-TRACE-GAP` | critical | trace sample sequence jump / interval overrun |
| `E30-TRACE-DUPLICATE` | warning | trace sample sequence duplicated or going backwards |
| `E30-TRACE-NO-DATA` | critical | trace started but produced no data |
| `E5-ALARM-FLOOD` | warning | alarm storm within a short window |
| `E5-ALARM-CHATTER` | warning | same alarm oscillating around its threshold |
| `E5-ALARM-STUCK` | warning | alarm not cleared for a long time |
| `E5-ALARM-UNKNOWN-ALID` | info | private ALID outside the dictionary |
| `E5-ALARM-PRECEDED-BY-DRIFT` | critical | trace already drifting monotonically before the alarm |

Rationale, false-positive boundaries and disposition actions per rule: [docs/rules.md](docs/rules.md).

## 9. Deliberate trade-offs

**No third-party libraries, including web frameworks.**
The cost is that `http.server` is more verbose than Flask and the front end has to hand-write DOM and SVG. What it buys: copy a directory onto a line machine and it runs; `python -m gemlens serve` never has to resolve dependencies first. For on-site deployment that is decisive, even if it is not what code purists would pick.

**Evidence and ground truth are kept apart.**
Faults injected by the link proxy are only recorded as `fault` entries in the capture, and the rule engine never reads them. Rules only ever see what the receiving end actually got. If rules could read ground truth, the `selftest` detection rate would be meaningless — it would only verify that the answer was copied correctly.

**No finding without evidence.**
Every finding must point at specific frames (sequence numbers in `evidence`). Speculation that cannot do that is not written into the report. Better to report less than to become "yet another monitor that cries wolf".

**Make the standard's sharp edges explicit.**
A `List` length is an element count, not a byte count; request and reply use different session IDs, so pairing can only use system bytes; header bytes 3/4 of control messages are filled differently per vendor; `S9Fx` function numbers are odd but they are actually replies; both ends allocate system bytes from 1 independently, so an S5F1/S6F11 initiated by the tool will collide with an in-flight host request — "we received an unrelated reply" almost always comes from this. These are documented in code comments and in [docs/secs-gem-primer.md](docs/secs-gem-primer.md), because they are exactly the places where on-site judgement goes wrong.

## 10. Scope and explicit non-goals

**Supported**: any equipment and EAP speaking SECS-II / HSMS-SS / GEM; single-session (HSMS-SS) topology.

**Not implemented** — not an oversight, just orthogonal to communications forensics, listed so it is not misused:

- E37 Block Transfer (messages above 16 MB, very rare on a real line);
- HSMS-GS (general session, multiple sessions);
- E40/E94 job management, E87/E90 carrier and substrate tracking (usually the MES side);
- Recipe management (E42/E139).

## 11. Use as a library

The CLI is optional; codec and session are plain library interfaces:

```python
import asyncio
from gemlens.hsms import HsmsSession, Timers
from gemlens.secs import SecsMessage, L, A

async def main():
    host = HsmsSession("active", "10.1.2.3", 5000, device_id=0,
                       timers=Timers(t3=45), max_connect_attempts=3)
    await host.start()
    await host.wait_ready(10)                       # connect + Select

    reply = await host.request(SecsMessage(1, 13, wbit=True,
                  body=L(A("EAP"), A("1.0.0"))))    # S1F13 → S1F14
    print(reply.body.to_sml())
    await host.close()

asyncio.run(main())
```

The analysis side is equally direct:

```python
from gemlens.forensics import load, analyze, render_markdown

analysis = analyze(load("captures/t3-timeout.jsonl"))
print(analysis["summary"]["verdict"])
print(render_markdown(analysis)[:400])
```

## 12. Capturing from a real tool

1. **Capture**: mirror or tap the HSMS port on the host side (commonly TCP 5000), or have the EAP write frames as a `<time> <direction> <hex>` text log. The tap is easier; the EAP log is more exact — those are the bytes the host itself saw.
2. **Import**: `python -m gemlens analyze your.log --md report.md`
3. **Calibrate**: set `meta.timers` in the capture to the real T3/T6. Wrong T3 skews every timeout verdict — the easiest step to skip and the easiest to get bitten by.

Format details: [docs/log-formats.md](docs/log-formats.md).

## 13. Repository layout

```text
gemlens/
├── gemlens/
│   ├── secs/         E5 item codec + SML parser
│   ├── hsms/         E37 framing, session, link fault proxy
│   ├── gem/          E30 semantic model, virtual tool, host, scenarios
│   ├── forensics/    ingest, timeline rebuild, rule engine, report
│   ├── api/          zero-dependency HTTP server
│   ├── web/          single-page console (plain JS + SVG)
│   └── cli.py        command line entry point
├── tests/            81 unit tests (codec/framing/session/rules/process model/CLI)
├── examples/         9 sample captures + sample reports
└── docs/             architecture, rule manual, SECS/GEM primer, log formats
```

## 14. Tests

```bash
python -m pytest -q          # 81 passed
python -m gemlens selftest   # detection 11/11, zero false positives on baseline
```

CI (GitHub Actions) runs both on Python 3.10 / 3.11 / 3.12: [.github/workflows/ci.yml](.github/workflows/ci.yml).

Unit tests cover codec, framing, session, rules, process model and CLI. Beyond that, `tests/test_forensics.py` runs a parameterised regression over every capture in `examples/`, with expectations written in the test file rather than reused from the scenario definitions — sharing one source would degrade the tests into checking the answer against itself.

## 15. Changelog and references

See [CHANGELOG.md](CHANGELOG.md). Highlights of 1.1.0: transactions lost with the link are reported separately from T3 timeouts; four new rules (23 total) and two new scenarios (9 total); the report gained a disposition order and a limitations section; the console visualises lost transactions and trace duplication/jitter; and a session-layer defect was fixed where tool-initiated messages colliding with in-flight host requests were mistaken for replies.

- SEMI E5 — SECS-II Message Content
- SEMI E30 — GEM (Generic Model for Communications and Control of Manufacturing Equipment)
- SEMI E37 — HSMS (High-Speed SECS Message Services)
- SEMI E10 — Equipment Reliability, Availability and Maintainability
- SEMI E79 — Equipment Productivity
- Stream/Function semantics: [docs/secs-gem-primer.md](docs/secs-gem-primer.md)

## License

[MIT](LICENSE)
