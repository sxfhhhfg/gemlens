# GemLens

[![ci](https://github.com/sxfhhhfg/gemlens/actions/workflows/ci.yml/badge.svg)](https://github.com/sxfhhhfg/gemlens/actions/workflows/ci.yml)

SECS/GEM 通讯取证工具。输入是机台与 EAP 之间的报文日志，输出是一份能指到具体报文和时刻的报告，以及一个打开就能看的网页分析台。仓库里带一台可注入故障的虚拟机台，用来复现故障现场、验证规则。

英文版（仓库首页）：[README.md](README.md)

要求 Python ≥ 3.10，只用标准库。产线 EAP 机器上不去外网，`pip install` 走不通的工具在 fab 里等于不存在，所以这里没有第三方依赖，也不联网。

```bash
python -m gemlens selftest      # 跑 9 个故障剧本，验证 11 处期望检出全部命中、健康基线零误报
python -m gemlens serve         # 打开 Web 取证分析台（http://127.0.0.1:8770）
```

## 1. 要解决的问题

半导体机台与 MES/EAP 之间的交互都走 SECS-II / HSMS-SS（SEMI E5 / E37）和 GEM（SEMI E30）。标准几十年没变，排障手段却基本停在原地：

- 手上只有 hex dump，或者厂商自己定义的日志格式，换一家机台就得重学一遍；
- 出问题时是几万行报文，找 `S6F11` 靠 `Ctrl+F`；
- "机台不回消息"这句话没法定责：是交换机丢包、机台线程卡死，还是 EAP 自己的逻辑写错了？这三种结论对应三个不同的责任方；
- E30 Trace 断流不报错，SPC/APC 的数据静默失真，等良率异常时已经过了几个批次；
- 报警太密，操作员习惯性静音，真正致命的那条被淹掉。

这些现象都属于通讯层，代价落在良率和产能上。GemLens 做的是把报文翻译成业务语言这一层，不绑定特定厂商：只要对端说 SECS/GEM，抓包就能分析。

## 2. 它具体回答什么

| 现场问题 | GemLens 的答案 |
| --- | --- |
| "T3 超时了，到底怪谁？" | 事务级证据：哪个 system bytes、什么时刻发出、多久没回，并区分"没送达 / 送了没回 / 回了没收到"三种成因 |
| "Host 收不到事件，机台说它发了" | 检查 S2F33 定义 → S2F35 关联 → S2F37 使能这条链路上到底断在哪一步 |
| "SPC 数据有缺口，谁丢的？" | 用 E30 的 SMPLN 序列号与 DSPER 间隔算出缺口位置和缺失样本数 |
| "报警太多，操作员不看了" | 识别报警风暴窗口与重复报警，给出根因合并建议 |
| "为什么这次停线是必然的？" | 把报警与 Trace 趋势关联：报警前反射功率峰值已上升 382%，属于可预测的漂移型失效 |
| "链路闪断恢复后，状态对得上吗？" | 检查重连后是否重新走 S1F13/S1F17，并把"随链路一起丢失的事务"与"机台收到不回"分开定责 |
| "命令发出去了，机台到底动没动？" | 用 S1F17 请求 + CEID 1 事件核对控制状态，而不是只看 S1F18 的应答码 |
| "这段日志到底是哪台机、哪一片、什么状态？" | 重建 E79 工艺状态带与 E10 时间桶，算出可用率与节拍 |

## 3. 快速开始

```bash
git clone https://github.com/sxfhhhfg/gemlens.git && cd gemlens

# 1) 自检：跑 9 个剧本（每个都会现场起一台虚拟机台 + 一条可注入故障的链路）
python -m gemlens selftest

# 2) Web 取证分析台
python -m gemlens serve --port 8770

# 3) 命令行跑单个剧本，落一份抓包
python -m gemlens simulate --scenario rf-drift --out captures/rf-drift.jsonl --report reports/rf-drift.md

# 4) 分析任意抓包（GemLens jsonl 或现场导出的文本日志）
python -m gemlens analyze captures/rf-drift.jsonl --md reports/out.md

# 5) 单条报文解码（排查现场最常用的功能）
python -m gemlens decode --hex "00000026ffff810d0000000200000102410d5649525455414c2d45544348314105312e302e30"
```

`selftest` 的真实输出：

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

第一行是 baseline：健康场景必须零误报。排障工具乱报警两次，工程师就会卸载它，这个门槛比多检出几条更重要。

帧数每次跑都会浮动几十帧——剧本用的是真实时间和真实 TCP，不是 mock 时钟；检出集合是稳定的。

## 4. 输出长什么样

`examples/rf-drift.md` 节选（完整报告见 [examples/](examples)；采集是真实时间跑的，峰值与百分比每次略有不同）：

```markdown
## 快速处置顺序

1. 🔴 严重 · `E5-ALARM-PRECEDED-BY-DRIFT` · 报警发生前反射功率峰值已上升 422%
   → 处置：把 SV:RFReflectedPower 的"跨片峰值"纳入 SPC 监控并设置预警线（如报警阈值的 60%），
     在报警前触发匹配网络 PM，而不是等停线。

### 2.1 🔴 严重 · `E5-ALARM-PRECEDED-BY-DRIFT` · 报警发生前反射功率峰值已上升 422%

报警时刻前 7 个 Trace 样本显示 SV:RFReflectedPower 峰值由 6.2W 升至 32.3W，且跨越了多次加工。
这说明 ALID 1001 只是"最后一根稻草"，真正的失效在更早的片号上已经开始；只按报警时间点做复盘会漏掉根因。
```

Web 分析台（`python -m gemlens serve`）有五个视图：概览、消息序列图、报文列表（hex + SML 双栏）、状态与趋势、异常清单。前端是原生 JS + SVG，没有构建步骤，也没有 CDN 依赖。

概览：KPI 一行给出报文量、未闭合事务、异常数、采集时长、E10 可用率与 Trace 采样情况，下面直接排异常摘要和 E10 时间桶。

![GemLens 分析台 · 概览](docs/screenshots/overview.png)

消息序列图：红色虚线是 T3 超时未闭合的事务，橙色虚线是链路重建后丢失的事务，点击任意一行直接跳到该条报文的 hex 与 SML。

![GemLens 分析台 · 消息序列图](docs/screenshots/sequence.png)

报文详情：原始字节（含 4 字节长度前缀）、SML 解码树、所属事务的应答与往返时延并排显示。

![GemLens 分析台 · 报文详情](docs/screenshots/packet-detail.png)

异常清单：按严重度排序，每条都能指到具体报文，并给出处置动作而不是一句告警。

![GemLens 分析台 · 异常清单](docs/screenshots/findings.png)

报告的组织顺序是故意的：开头是快速处置顺序，按严重度排，每条给出具体动作；结尾是本次采集的局限，写清窗口多长、T3 是否被压缩、没启动 Trace 时哪些结论不成立。排障报告如果不写"这份数据证明不了什么"，很容易被读成"没检出就是没问题"。

## 5. 架构

```text
                 ┌──────────────────────────────────────────────────────┐
                 │                     GemLens                          │
                 └──────────────────────────────────────────────────────┘
   ┌────────────┐   ┌───────────────┐   ┌──────────────┐   ┌─────────────┐
   │  secs      │   │  hsms         │   │  gem         │   │  forensics  │
   │  E5 编解码 │──▶│  E37 会话     │──▶│  E30 语义    │──▶│  取证分析   │
   │  SML 解析  │   │  定时器/控制  │   │  虚拟机台    │   │  事务/规则  │
   └────────────┘   │  链路故障代理 │   │  GEM Host    │   │  报告       │
                    └───────────────┘   │  故障剧本    │   └──────┬──────┘
                                        └──────────────┘          │
                                                                  ▼
                                                     ┌───────────────────────┐
                                                     │ CLI / Web / Markdown  │
                                                     └───────────────────────┘
```

数据流是单向的，中间只有一种格式（`capture`）：

```text
实时抓包 ─┐                                   ┌─▶ Markdown 报告
          ├─▶ capture(jsonl) ─▶ timeline ─▶ rules ─┤
历史日志 ─┘    单一格式          事务/状态/趋势     └─▶ Web 分析台 / JSON
```

实时抓包和离线导入汇合在同一个 `Capture` 上，下游代码完全共用。这样"先抓后分析"和"在线看"不会给出两套口径——两套口径是排障工具最容易失去信任的方式。

分层的职责边界和取舍写在 [docs/architecture.md](docs/architecture.md)。

## 6. 内置剧本

每个剧本起一台虚拟刻蚀机台（HSMS 被动端）、一条可编程的 TCP 链路代理和一个 GEM Host，跑完产出一份抓包。剧本里的"期望检出"和规则实现不共享任何代码路径，所以 selftest 能客观核对，而不是自己证明自己对。

| 剧本 | 注入的现场故障 | 期望检出 |
| --- | --- | --- |
| `baseline` | 无（健康基线） | 无（零误报） |
| `rf-drift` | 射频反射功率每片抬升，最终越过报警阈值 | `E5-ALARM-PRECEDED-BY-DRIFT` |
| `t3-timeout` | 链路丢弃 E2H 帧，S1F3 得不到回复 | `HSMS-T3-TIMEOUT` |
| `trace-gap` | 随机丢帧导致 Trace 采样序号跳变 | `E30-TRACE-GAP` |
| `link-flap` | TCP 闪断，Host 重连后未重新 S1F13 | `HSMS-TXN-LOST-ON-DISCONNECT`、`GEM-RECONNECT-NO-COMMS` |
| `config-miss` | 使能了事件但漏做 S2F35 关联 | `GEM-EVENT-LINK-MISSING`、`GEM-EVENT-POLL-EMPTY` |
| `alarm-storm` | He 泄漏叠加颗粒与气源异常，短时连续报警 | `E5-ALARM-FLOOD` |
| `alarm-chatter` | 反射功率落在报警阈值附近反复越限 | `E5-ALARM-CHATTER`、`E5-ALARM-FLOOD` |
| `state-silent` | S1F17 被接受但机台不上报控制状态事件 | `GEM-CONTROL-STATE-UNREPORTED` |

## 7. 规则目录

| 编号 | 严重度 | 现象 |
| --- | --- | --- |
| `HSMS-T3-TIMEOUT` | 严重 | primary 在 T3 内没有回复 |
| `HSMS-TXN-LOST-ON-DISCONNECT` | 警告 | 事务随链路中断丢失（与 T3 超时分列） |
| `HSMS-ORPHAN-REPLY` | 警告 | 回复找不到对应请求 |
| `HSMS-SYSBYTES-REUSE` | 严重 | 事务未闭合时 system bytes 被复用 |
| `HSMS-NOT-SELECTED-DATA` | 严重 | Select 完成前收发数据报文 |
| `HSMS-SELECT-REJECT` | 严重 | Select 被拒绝，链路进不了 Selected |
| `SECS-DECODE-ERROR` | 严重 | 消息体不符合 E5 语法 |
| `SECS-NEGATIVE-ACK` | 警告 | 应答码非 0（COMMACK/DRACK/LRACK/HCACK…） |
| `SECS-SLOW-REPLY` | 警告 | 回复时延挤占 T3 预算 |
| `GEM-CONTROL-STATE-UNREPORTED` | 严重 | 上线成功但没上报 CEID 1 控制状态事件 |
| `GEM-EVENT-LINK-MISSING` | 严重 | 事件已使能但未关联报告（缺 S2F35） |
| `GEM-EVENT-POLL-EMPTY` | 严重 | S6F15 点播返回空报告 |
| `GEM-EVENT-PAIR-MISMATCH` | 警告 | Start/End、Set/Cleared 事件不成对 |
| `GEM-RPT-UNDEFINED` | 警告 | 上报引用了未定义的 RPTID |
| `GEM-RECONNECT-NO-COMMS` | 严重 | 链路重建后未重新 S1F13 |
| `E30-TRACE-GAP` | 严重 | Trace 采样序号跳变 / 间隔超限 |
| `E30-TRACE-DUPLICATE` | 警告 | Trace 采样序号重复或倒序 |
| `E30-TRACE-NO-DATA` | 严重 | Trace 已启动但无数据 |
| `E5-ALARM-FLOOD` | 警告 | 短窗口内报警风暴 |
| `E5-ALARM-CHATTER` | 警告 | 同一报警在阈值附近反复抖动 |
| `E5-ALARM-STUCK` | 警告 | 报警长时间未解除 |
| `E5-ALARM-UNKNOWN-ALID` | 提示 | 出现字典外的私有 ALID |
| `E5-ALARM-PRECEDED-BY-DRIFT` | 严重 | 报警前 Trace 已呈单调漂移 |

每条规则的判定依据、误报边界和处置动作见 [docs/rules.md](docs/rules.md)。

## 8. 几个刻意的取舍

**不用第三方库，包括 Web 框架。**
代价是 `http.server` 的接口比 Flask 啰嗦，前端得手写 DOM 和 SVG。换来的是拷一个目录到产线机器上就能跑，`python -m gemlens serve` 不用先解决依赖。这条取舍对现场部署是决定性的，对代码洁癖不是。

**证据与真值分开。**
链路代理注入的故障只写进 capture 的 `fault` 记录，规则引擎不读它。规则看到的永远是接收端实际收到的东西。如果规则能读到真值，selftest 的检出率就没有意义了——那只是在验证答案抄得对不对。

**没有证据就不下结论。**
每条 finding 必须能指到具体报文（`evidence` 里的 seq）。做不到的猜测不写进报告。宁可少报几条，也不要变成"又一个会误报的监控"。

**把标准里的坑显式化。**
`List` 的长度是元素个数不是字节数；请求与回复的 Session ID 不同，配对只能靠 system bytes；控制报文的 Header Byte 3/4 各家填法不一样；S9Fx 的 function 是奇数，但它其实是回复；两端各自从 1 开始分配 system bytes，机台上抛的 S5F1/S6F11 会和 Host 的在途请求撞号——"收到不相干的回复"多半是这么来的。这些在代码注释和 [docs/secs-gem-primer.md](docs/secs-gem-primer.md) 里都写了，因为它们恰好是现场最容易判错的地方。

## 9. 适用范围与明确的非目标

**适用**：任何说 SECS-II / HSMS-SS / GEM 的设备与 EAP；单会话（HSMS-SS）拓扑。

**不实现**（不是遗漏，是和通讯取证正交，写出来免得被误用）：

- E37 Block Transfer（>16MB 的巨型消息，实际产线极少使用）；
- HSMS-GS（General Session，多会话）；
- E40/E94 作业管理、E87/E90 载具与基板追踪（通常由 MES 侧承担）；
- 配方管理（E42/E139）。

## 10. 作为库使用

不装 CLI 也能用，编解码和会话都是普通库接口：

```python
import asyncio
from gemlens.hsms import HsmsSession, Timers
from gemlens.secs import SecsMessage, L, A

async def main():
    host = HsmsSession("active", "10.1.2.3", 5000, device_id=0,
                       timers=Timers(t3=45), max_connect_attempts=3)
    await host.start()
    await host.wait_ready(10)                       # 连接 + Select

    reply = await host.request(SecsMessage(1, 13, wbit=True,
                  body=L(A("EAP"), A("1.0.0"))))    # S1F13 → S1F14
    print(reply.body.to_sml())
    await host.close()

asyncio.run(main())
```

分析侧同样可以直接调用：

```python
from gemlens.forensics import load, analyze, render_markdown

analysis = analyze(load("captures/t3-timeout.jsonl"))
print(analysis["summary"]["verdict"])
print(render_markdown(analysis)[:400])
```

## 11. 接入真实机台

1. **抓包**：在 Host 侧镜像或抓取 HSMS 端口（常见 TCP 5000），或者让 EAP 把收发报文落成 `<时间> <方向> <hex>` 的文本日志。前者省事，后者最准——那是 Host 自己看到的字节。
2. **导入**：`python -m gemlens analyze your.log --md report.md`
3. **校准**：把 capture 的 `meta.timers` 改成现场实际的 T3/T6。T3 不对，超时判定就会偏，这是最容易忽略也最容易踩的一步。

格式说明见 [docs/log-formats.md](docs/log-formats.md)。

## 12. 目录结构

```text
gemlens/
├── gemlens/
│   ├── secs/         E5 数据项编解码 + SML 解析
│   ├── hsms/         E37 组帧、会话、链路故障代理
│   ├── gem/          E30 语义模型、虚拟机台、Host、故障剧本
│   ├── forensics/    摄取、时间轴重建、规则引擎、报告
│   ├── api/          零依赖 HTTP 服务
│   ├── web/          单页分析台（原生 JS + SVG）
│   └── cli.py        命令行入口
├── tests/            81 个单测（编解码/组帧/会话/规则/工艺模型/CLI）
├── examples/         9 份示例抓包 + 示例报告
└── docs/             架构、规则手册、SECS/GEM 速通、日志格式
```

## 13. 测试

```bash
python -m pytest -q          # 81 passed
python -m gemlens selftest   # 检出率 11/11，基线零误报
```

CI（GitHub Actions）在 Python 3.10 / 3.11 / 3.12 上跑这两步。

单测覆盖编解码、组帧、会话、规则、工艺模型和 CLI。除此之外，`tests/test_forensics.py` 对 `examples/` 里每份抓包做参数化回归，期望值直接写在测试文件里，不复用剧本定义中的 `expected`——共用一份数据的话，测试就退化成用答案验证答案。

## 14. 变更记录

见 [CHANGELOG.md](CHANGELOG.md)。1.1.0 的主要变化：把"随链路中断丢失的事务"从 T3 超时里拆出来；新增 4 条规则（共 23 条）和 2 个剧本（共 9 个）；报告加了快速处置顺序和本次采集的局限；分析台补上事务丢失与 Trace 重复/抖动的可视化；修掉了机台上抛消息与在途请求 system bytes 撞号时被误当回复的会话层缺陷。

## 15. 参考资料

- SEMI E5 —— SECS-II Message Content
- SEMI E30 —— GEM（Generic Model for Communications and Control of Manufacturing Equipment）
- SEMI E37 —— HSMS（High-Speed SECS Message Services）
- SEMI E10 —— Definition and Measurement of Equipment Reliability, Availability, and Maintainability
- SEMI E79 —— Definition and Measurement of Equipment Productivity
- SEMI E5/E30 的 Stream/Function 语义表（见 [docs/secs-gem-primer.md](docs/secs-gem-primer.md)）

## License

[MIT](LICENSE)
