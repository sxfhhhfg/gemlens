# SECS/GEM 通讯取证报告

> 由 [GemLens](https://github.com/) 生成 · 采集点 `host` · 剧本 `rf-drift` · 2026-12-30T18:34:30+08:00

**场景**：射频匹配网络慢漂移

**结论**：发现 1 项通讯级故障，建议按报告顺序处理

## 快速处置顺序

按严重度与首次出现时间排序；判据与处置手册见 `docs/rules.md`。

1. 🔴 严重 `E5-ALARM-PRECEDED-BY-DRIFT` · 报警发生前反射功率峰值已上升 422%，属可预测的漂移型失效
   → 处置：把 SV:RFReflectedPower 的"跨片峰值"纳入 SPC 监控并设置预警线（如报警阈值的 60%），在报警前触发匹配网络 PM，而不是等停线。

## 1. 关键指标

| 指标 | 值 | 说明 |
| --- | --- | --- |
| 报文总数 | 91 | H2E 32 / E2H 59 |
| 事务数 | 32 | 超时 0，链路中断丢失 0，孤儿回复 0 |
| 采集时长 | 10.02s | 字节量 8035 B |
| 回复时延 | p50 1.0ms / p95 1.4ms | max 1.5ms，样本 32 条 |
| 异常 | 🔴 1 · 🟠 0 · 🔵 0 | 详见第 2 节 |
| 定时器 | T3=1.2s T5=0.3s T6=1.0s | SEMI 推荐 T3=45s，演示环境已压缩 |
| 生产 | 3 片 / 平均节拍 3.05s / 1181.6 WPH | 由 S6F11 ProcessStart/End 推算（演示节拍已压缩） |
| 可用率 | 91.2% | E10 生产时间 / 采集窗口 |

## 2. 异常清单

### 2.1 🔴 严重 · `E5-ALARM-PRECEDED-BY-DRIFT` · 报警发生前反射功率峰值已上升 422%，属可预测的漂移型失效

报警时刻前 7 个 Trace 样本显示 SV:RFReflectedPower 峰值由 6.2W 升至 32.3W，且跨越了多次加工。这说明 ALID 1001 只是"最后一根稻草"，真正的失效在更早的片号上已经开始；只按报警时间点做复盘会漏掉根因。

**证据**

| # | 时间 | 方向 | 报文 | 摘要 |
| --- | --- | --- | --- | --- |
| 26 | 00:01.0 | E2H | `S6F1` | [U4[0], U4[1], U4[1], A'2026123018342060', [A'SV:RFReflectedPower', F4[6.192]], [A'SV:ChamberPressure', F4[12.173]], …] |
| 31 | 00:02.0 | E2H | `S6F1` | [U4[0], U4[1], U4[2], A'2026123018342161', [A'SV:RFReflectedPower', F4[6.167]], [A'SV:ChamberPressure', F4[11.906]], …] |
| 36 | 00:03.0 | E2H | `S6F1` | [U4[0], U4[1], U4[3], A'2026123018342261', [A'SV:RFReflectedPower', F4[0]], [A'SV:ChamberPressure', F4[760.126]], …] |
| 47 | 00:04.0 | E2H | `S6F1` | [U4[0], U4[1], U4[4], A'2026123018342359', [A'SV:RFReflectedPower', F4[0.962]], [A'SV:ChamberPressure', F4[11.764]], …] |
| 52 | 00:05.0 | E2H | `S6F1` | [U4[0], U4[1], U4[5], A'2026123018342458', [A'SV:RFReflectedPower', F4[32.344]], [A'SV:ChamberPressure', F4[12.067]], …] |
| 59 | 00:06.0 | E2H | `S6F1` | [U4[0], U4[1], U4[6], A'2026123018342560', [A'SV:RFReflectedPower', F4[0.158]], [A'SV:ChamberPressure', F4[760]], …] |
| 70 | 00:07.0 | E2H | `S6F1` | [U4[0], U4[1], U4[7], A'2026123018342661', [A'SV:RFReflectedPower', F4[0.464]], [A'SV:ChamberPressure', F4[6.219]], …] |

**处置建议**：把 SV:RFReflectedPower 的"跨片峰值"纳入 SPC 监控并设置预警线（如报警阈值的 60%），在报警前触发匹配网络 PM，而不是等停线。

## 3. 设备状态时间轴

| 起始 | 时长 | E79 状态 | E10 时间桶 | 来源 |
| --- | --- | --- | --- | --- |
| 00:00.0 | 3.07s | EXECUTING | PRODUCTIVE | S6F11/CEID2 |
| 00:03.1 | 0.2s | IDLE | STANDBY | S6F11/CEID2 |
| 00:03.3 | 2.88s | EXECUTING | PRODUCTIVE | S6F11/CEID2 |
| 00:06.2 | 0.37s | IDLE | STANDBY | S6F11/CEID2 |
| 00:06.5 | 3.19s | EXECUTING | PRODUCTIVE | S6F11/CEID2 |
| 00:09.7 | 0.29s | IDLE | STANDBY | S6F11/CEID2 |

```
 00:00.0  █████████████████                                         EXECUTING  (PRODUCTIVE)
 00:03.1  █                                                         IDLE       (STANDBY)
 00:03.3  ████████████████                                          EXECUTING  (PRODUCTIVE)
 00:06.2  ██                                                        IDLE       (STANDBY)
 00:06.5  ██████████████████                                        EXECUTING  (PRODUCTIVE)
 00:09.7  ██                                                        IDLE       (STANDBY)
```

## 4. 报警

| 时间 | ALID | 动作 | 文本 | 严重度 |
| --- | --- | --- | --- | --- |
| 00:07.5 | 1001 (RF_REFLECTED_HIGH) | SET | RF Reflected Power High | CRITICAL |
| 00:09.5 | 1001 (RF_REFLECTED_HIGH) | CLEAR | RF Reflected Power High | CRITICAL |

**根因与处置**

- `ALID 1001` RF Reflected Power High：匹配网络（Match Box）电容老化、腔体内壁积垢导致阻抗偏移；建议：检查反射功率趋势与匹配网络调谐曲线；连续多片上升通常预示需 PM 或更换匹配网络电容

## 5. E30 Trace

- TRID `1`，DSPER `000001`，TOTSMP `0`，RepGSZ `0`
- 采样数 **10**，缺口 **0** 处，序号未递增 **0** 处
- 采样间隔：均值 1.001s / 最大 1.013s / 标准差 0.01s（DSPER 承诺 1s）

| 变量 | 样本 | 最小 | 最大 | 末值 |
| --- | --- | --- | --- | --- |
| `SV:RFReflectedPower` | 10 | 0.00 | 58.15 | 0.94 |
| `SV:ChamberPressure` | 10 | 6.22 | 760.13 | 760.13 |
| `SV:HeBacksidePressure` | 10 | 0.00 | 8.12 | 0.00 |
| `SV:EndpointSignal` | 10 | 0.00 | 0.97 | 0.00 |
| `SV:RFForwardPower` | 10 | 0.00 | 800.00 | 0.00 |

## 6. 报文分布（Top 15）

| 报文 | 次数 |
| --- | --- |
| `S1F3 W` | 22 |
| `S1F4` | 22 |
| `S6F11` | 15 |
| `S6F1` | 10 |
| `S2F41 W` | 3 |
| `S2F42` | 3 |
| `S5F1` | 2 |
| `Select.req` | 1 |
| `Select.rsp` | 1 |
| `S1F13 W` | 1 |
| `S1F14` | 1 |
| `S2F33 W` | 1 |
| `S2F34` | 1 |
| `S2F35 W` | 1 |
| `S2F36` | 1 |

## 7. 本次采集的局限

- 采集窗口只有 10.02s：报警疲劳、匹配网络老化这类以小时乃至以天计的失效，不会被这个窗口覆盖，结论只对本次窗口负责。
- 采集时 T3 被压缩为 1.2s（演示环境）；真实产线通常为 45s，现场复核超时判定时应以该机台实际的 T3 配置为准。
- 规则只判定 SECS/GEM 通讯与配置层（E5/E30/E37）：不评估工艺配方与硬件是否正常，也不覆盖 E40/E94 作业管理、E87/E90 载具追踪与 E37 Block Transfer。
- 报文时间戳取自抓包点所在主机的时钟；若抓包点在交换机镜像口，毫秒级时延结论应以设备侧时间戳复核。

## 8. 附：事务明细（前 40 条）

状态含义：`ok` 已配对，`timeout` 等满 T3 无回复，`lost` 请求后链路重建（事务随旧连接丢失），`orphan` 只有回复没有请求，`duplicate` 同一 system bytes 被并发复用。

| # | 报文 | 状态 | 时延 | 请求时刻 | 摘要 |
| --- | --- | --- | --- | --- | --- |
| 1 | `Select.req` | ok | 1.0ms | 00:00.0 |  |
| 3 | `S1F13 W` | ok | 0.0ms | 00:00.0 | [A'GEMLENS-HOST', A'1.0.0'] |
| 5 | `S2F33 W` | ok | 0.0ms | 00:00.0 | [U4[0], [[U4[1000], [A'DV:ControlState']], [U4[1001], [A'DV: |
| 7 | `S2F35 W` | ok | 0.0ms | 00:00.0 | [U4[0], [[U4[1], [U4[1000]]], [U4[2], [U4[1001]]], [U4[10],  |
| 9 | `S2F37 W` | ok | 0.5ms | 00:00.0 | [[T], [U4[1], U4[2], U4[10], U4[11], U4[20], U4[21]]] |
| 11 | `S1F17 W` | ok | 1.0ms | 00:00.0 |  |
| 14 | `S2F23 W` | ok | 1.0ms | 00:00.0 | [U4[1], A'000001', U4[0], U4[0], [U4[1003], U4[1001], U4[100 |
| 16 | `S2F41 W` | ok | 1.0ms | 00:00.0 | [A'START', [[A'WAFERID', A'W-001'], [A'LOTID', A'LOT-DEMO-00 |
| 20 | `S1F3 W` | ok | 0.0ms | 00:00.0 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 22 | `S1F3 W` | ok | 1.0ms | 00:00.5 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 24 | `S1F3 W` | ok | 0.0ms | 00:00.9 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 27 | `S1F3 W` | ok | 0.0ms | 00:01.3 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 29 | `S1F3 W` | ok | 1.0ms | 00:01.8 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 32 | `S1F3 W` | ok | 1.2ms | 00:02.2 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 34 | `S1F3 W` | ok | 1.1ms | 00:02.7 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 39 | `S2F41 W` | ok | 1.5ms | 00:03.3 | [A'START', [[A'WAFERID', A'W-002'], [A'LOTID', A'LOT-DEMO-00 |
| 43 | `S1F3 W` | ok | 0.0ms | 00:03.3 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 45 | `S1F3 W` | ok | 1.0ms | 00:03.7 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 48 | `S1F3 W` | ok | 0.0ms | 00:04.2 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 50 | `S1F3 W` | ok | 0.5ms | 00:04.6 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 53 | `S1F3 W` | ok | 1.3ms | 00:05.0 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 55 | `S1F3 W` | ok | 1.4ms | 00:05.5 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 57 | `S1F3 W` | ok | 1.0ms | 00:05.9 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 62 | `S2F41 W` | ok | 1.0ms | 00:06.5 | [A'START', [[A'WAFERID', A'W-003'], [A'LOTID', A'LOT-DEMO-00 |
| 66 | `S1F3 W` | ok | 0.5ms | 00:06.5 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 68 | `S1F3 W` | ok | 0.6ms | 00:07.0 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 71 | `S1F3 W` | ok | 0.5ms | 00:07.4 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 75 | `S1F3 W` | ok | 1.3ms | 00:07.9 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 78 | `S1F3 W` | ok | 1.0ms | 00:08.3 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 80 | `S1F3 W` | ok | 1.3ms | 00:08.8 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 83 | `S1F3 W` | ok | 1.4ms | 00:09.2 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 87 | `S1F3 W` | ok | 1.3ms | 00:09.6 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |

---

规则说明与处置手册见 `docs/rules.md`；复现命令：`python -m gemlens simulate --scenario rf-drift`。
