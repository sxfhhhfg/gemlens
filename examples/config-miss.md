# SECS/GEM 通讯取证报告

> 由 [GemLens](https://github.com/) 生成 · 采集点 `host` · 剧本 `config-miss` · 2026-12-30T18:34:58+08:00

**场景**：事件使能但未关联报告

**结论**：发现 2 项通讯级故障，建议按报告顺序处理

## 快速处置顺序

按严重度与首次出现时间排序；判据与处置手册见 `docs/rules.md`。

1. 🔴 严重 `GEM-EVENT-LINK-MISSING` · 事件已使能，但没有关联到任何报告（缺 S2F35）
   → 处置：补发 S2F35，把每个使能的 CEID 关联到已定义的 RPTID；下发后必须检查 LRACK=0。
2. 🔴 严重 `GEM-EVENT-POLL-EMPTY` · S6F15 主动点播事件，机台返回空报告
   → 处置：下发 S2F35 把该 CEID 关联到已定义的 RPTID，并确认 LRACK=0。

## 1. 关键指标

| 指标 | 值 | 说明 |
| --- | --- | --- |
| 报文总数 | 33 | H2E 14 / E2H 19 |
| 事务数 | 14 | 超时 0，链路中断丢失 0，孤儿回复 0 |
| 采集时长 | 3.3s | 字节量 2064 B |
| 回复时延 | p50 1.0ms / p95 1.2ms | max 1.4ms，样本 14 条 |
| 异常 | 🔴 2 · 🟠 0 · 🔵 0 | 详见第 2 节 |
| 定时器 | T3=1.2s T5=0.3s T6=1.0s | SEMI 推荐 T3=45s，演示环境已压缩 |
| 生产 | 1 片 / 平均节拍 2.92s / 1232.9 WPH | 由 S6F11 ProcessStart/End 推算（演示节拍已压缩） |
| 可用率 | 88.6% | E10 生产时间 / 采集窗口 |

## 2. 异常清单

### 2.1 🔴 严重 · `GEM-EVENT-LINK-MISSING` · 事件已使能，但没有关联到任何报告（缺 S2F35）

CEID 1(ControlStateChange)、CEID 2(ProcessStateChange)、CEID 10(ProcessStart)、CEID 11(ProcessEnd)、CEID 20(AlarmSet)、CEID 21(AlarmCleared) 出现在 S2F37 的使能列表里，但抓包中不存在把它们关联到 RPTID 的 S2F35。GEM 的规则是：**报告要有定义（S2F33）、事件要关联报告（S2F35）、事件要使能（S2F37）**，三者缺一，机台都不会上报。Host 侧看到的现象就是"机台不发事件"。

**证据**

| # | 时间 | 方向 | 报文 | 摘要 |
| --- | --- | --- | --- | --- |
| 7 | 00:00.0 | H2E | `S2F37 W` | [[T], [U4[1], U4[2], U4[10], U4[11], U4[20], U4[21]]] |

**处置建议**：补发 S2F35，把每个使能的 CEID 关联到已定义的 RPTID；下发后必须检查 LRACK=0。

### 2.2 🔴 严重 · `GEM-EVENT-POLL-EMPTY` · S6F15 主动点播事件，机台返回空报告

Host 点播事件（S6F15）时，机台应即时回送该事件关联的所有报告。返回空列表说明该 CEID 在机台侧没有关联任何 RPTID——这与"机台不发事件"是同一个根因的不同表现。

**证据**

| # | 时间 | 方向 | 报文 | 摘要 |
| --- | --- | --- | --- | --- |
| 33 | 00:03.3 | E2H | `S6F16` | [U4[0], U4[10], []] |

**处置建议**：下发 S2F35 把该 CEID 关联到已定义的 RPTID，并确认 LRACK=0。

## 3. 设备状态时间轴

| 起始 | 时长 | E79 状态 | E10 时间桶 | 来源 |
| --- | --- | --- | --- | --- |
| 00:00.0 | 2.92s | EXECUTING | PRODUCTIVE | S6F11/CEID10 |
| 00:02.9 | 0.37s | IDLE | STANDBY | S6F11/CEID11 |

```
 00:00.0  ██████████████████████████████████████████████████        EXECUTING  (PRODUCTIVE)
 00:02.9  ██████                                                    IDLE       (STANDBY)
```

## 4. 报警

无报警上报。

## 5. E30 Trace

本次采集未启动 Trace（无 S2F23）。

## 6. 报文分布（Top 15）

| 报文 | 次数 |
| --- | --- |
| `S1F3 W` | 7 |
| `S1F4` | 7 |
| `S6F11` | 5 |
| `Select.req` | 1 |
| `Select.rsp` | 1 |
| `S1F13 W` | 1 |
| `S1F14` | 1 |
| `S2F33 W` | 1 |
| `S2F34` | 1 |
| `S2F37 W` | 1 |
| `S2F38` | 1 |
| `S1F17 W` | 1 |
| `S1F18` | 1 |
| `S2F41 W` | 1 |
| `S2F42` | 1 |

## 7. 本次采集的局限

- 采集窗口只有 3.3s：报警疲劳、匹配网络老化这类以小时乃至以天计的失效，不会被这个窗口覆盖，结论只对本次窗口负责。
- 采集时 T3 被压缩为 1.2s（演示环境）；真实产线通常为 45s，现场复核超时判定时应以该机台实际的 T3 配置为准。
- 本次未启动 E30 Trace（无 S2F23）：没有过程数据，因此"参数是否已经在报警前漂移"这类判断不可用，需先让 Host 下发 Trace 再复测。
- 规则只判定 SECS/GEM 通讯与配置层（E5/E30/E37）：不评估工艺配方与硬件是否正常，也不覆盖 E40/E94 作业管理、E87/E90 载具追踪与 E37 Block Transfer。
- 报文时间戳取自抓包点所在主机的时钟；若抓包点在交换机镜像口，毫秒级时延结论应以设备侧时间戳复核。

## 8. 附：事务明细（前 40 条）

状态含义：`ok` 已配对，`timeout` 等满 T3 无回复，`lost` 请求后链路重建（事务随旧连接丢失），`orphan` 只有回复没有请求，`duplicate` 同一 system bytes 被并发复用。

| # | 报文 | 状态 | 时延 | 请求时刻 | 摘要 |
| --- | --- | --- | --- | --- | --- |
| 1 | `Select.req` | ok | 1.0ms | 00:00.0 |  |
| 3 | `S1F13 W` | ok | 1.0ms | 00:00.0 | [A'GEMLENS-HOST', A'1.0.0'] |
| 5 | `S2F33 W` | ok | 0.0ms | 00:00.0 | [U4[0], [[U4[1000], [A'DV:ControlState']], [U4[1001], [A'DV: |
| 7 | `S2F37 W` | ok | 1.4ms | 00:00.0 | [[T], [U4[1], U4[2], U4[10], U4[11], U4[20], U4[21]]] |
| 9 | `S1F17 W` | ok | 0.0ms | 00:00.0 |  |
| 12 | `S2F41 W` | ok | 1.1ms | 00:00.0 | [A'START', [[A'WAFERID', A'W-001'], [A'LOTID', A'LOT-DEMO-00 |
| 16 | `S1F3 W` | ok | 1.0ms | 00:00.0 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 18 | `S1F3 W` | ok | 1.2ms | 00:00.5 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 20 | `S1F3 W` | ok | 1.1ms | 00:00.9 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 22 | `S1F3 W` | ok | 0.5ms | 00:01.4 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 24 | `S1F3 W` | ok | 1.1ms | 00:01.8 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 26 | `S1F3 W` | ok | 1.2ms | 00:02.2 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 28 | `S1F3 W` | ok | 0.0ms | 00:02.7 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 32 | `S6F15 W` | ok | 1.1ms | 00:03.3 | U4[10] |

---

规则说明与处置手册见 `docs/rules.md`；复现命令：`python -m gemlens simulate --scenario config-miss`。
