# SECS/GEM 通讯取证报告

> 由 [GemLens](https://github.com/) 生成 · 采集点 `host` · 剧本 `trace-gap` · 2026-12-30T18:34:46+08:00

**场景**：E30 Trace 断流

**结论**：发现 1 项通讯级故障，建议按报告顺序处理

## 快速处置顺序

按严重度与首次出现时间排序；判据与处置手册见 `docs/rules.md`。

1. 🔴 严重 `E30-TRACE-GAP` · E30 Trace 出现 2 处数据缺口（共缺 3 个样本）
   → 处置：先确认丢帧方向（本例为 E2H）；若为机台侧采样线程丢拍，需查机台 CPU 与 trace 队列深度。

## 1. 关键指标

| 指标 | 值 | 说明 |
| --- | --- | --- |
| 报文总数 | 40 | H2E 15 / E2H 25 |
| 事务数 | 15 | 超时 0，链路中断丢失 0，孤儿回复 0 |
| 采集时长 | 8.0s | 字节量 3439 B |
| 回复时延 | p50 1.0ms / p95 1.4ms | max 1.5ms，样本 15 条 |
| 异常 | 🔴 1 · 🟠 0 · 🔵 0 | 详见第 2 节 |
| 定时器 | T3=1.2s T5=0.3s T6=1.0s | SEMI 推荐 T3=45s，演示环境已压缩 |
| 生产 | 1 片 / 平均节拍 3.05s / 1180.3 WPH | 由 S6F11 ProcessStart/End 推算（演示节拍已压缩） |
| 可用率 | 38.1% | E10 生产时间 / 采集窗口 |

## 2. 异常清单

### 2.1 🔴 严重 · `E30-TRACE-GAP` · E30 Trace 出现 2 处数据缺口（共缺 3 个样本）

采样序号（SMPLN）跳变说明中间样本没有到达 Host。SPC/APC 用的是这些数据，缺口不会报错，只会让后续分析静默失真——这是最贵的一类通讯问题。

**证据**

| # | 时间 | 方向 | 报文 | 摘要 |
| --- | --- | --- | --- | --- |
| 41 | 00:06.0 | E2H | `S6F1` | [U4[0], U4[1], U4[6], A'2026123018344471', [A'SV:RFReflectedPower', F4[1.547]], [A'SV:ChamberPressure', F4[760.016]], …] |
| 43 | 00:08.0 | E2H | `S6F1` | [U4[0], U4[1], U4[8], A'2026123018344670', [A'SV:RFReflectedPower', F4[0.265]], [A'SV:ChamberPressure', F4[759.995]], …] |

**处置建议**：先确认丢帧方向（本例为 E2H）；若为机台侧采样线程丢拍，需查机台 CPU 与 trace 队列深度。

## 3. 设备状态时间轴

| 起始 | 时长 | E79 状态 | E10 时间桶 | 来源 |
| --- | --- | --- | --- | --- |
| 00:00.0 | 3.05s | EXECUTING | PRODUCTIVE | S6F11/CEID2 |
| 00:03.1 | 4.94s | IDLE | STANDBY | S6F11/CEID2 |

```
 00:00.0  █████████████████████                                     EXECUTING  (PRODUCTIVE)
 00:03.1  ███████████████████████████████████                       IDLE       (STANDBY)
```

## 4. 报警

无报警上报。

## 5. E30 Trace

- TRID `1`，DSPER `000001`，TOTSMP `0`，RepGSZ `0`
- 采样数 **5**，缺口 **2** 处，序号未递增 **0** 处
- 采样间隔：均值 1.75s / 最大 2.983s / 标准差 0.815s（DSPER 承诺 1s）

| 变量 | 样本 | 最小 | 最大 | 末值 |
| --- | --- | --- | --- | --- |
| `SV:RFReflectedPower` | 5 | 0.00 | 6.17 | 0.26 |
| `SV:ChamberPressure` | 5 | 11.91 | 760.13 | 759.99 |
| `SV:HeBacksidePressure` | 5 | 0.00 | 8.12 | 0.00 |
| `SV:EndpointSignal` | 5 | 0.00 | 0.70 | 0.00 |
| `SV:RFForwardPower` | 5 | 0.00 | 800.00 | 0.00 |

缺口明细：

- `#36 → #41`：采样序号跳变 3→6（缺 2 个样本）；采样间隔 3.0s 超过 DSPER 1s 的 1.6 倍
- `#41 → #43`：采样序号跳变 6→8（缺 1 个样本）；采样间隔 2.0s 超过 DSPER 1s 的 1.6 倍

## 6. 报文分布（Top 15）

| 报文 | 次数 |
| --- | --- |
| `S1F3 W` | 7 |
| `S1F4` | 7 |
| `S6F11` | 5 |
| `S6F1` | 5 |
| `Select.req` | 1 |
| `Select.rsp` | 1 |
| `S1F13 W` | 1 |
| `S1F14` | 1 |
| `S2F33 W` | 1 |
| `S2F34` | 1 |
| `S2F35 W` | 1 |
| `S2F36` | 1 |
| `S2F37 W` | 1 |
| `S2F38` | 1 |
| `S1F17 W` | 1 |

## 7. 本次采集的局限

- 采集窗口只有 8.0s：报警疲劳、匹配网络老化这类以小时乃至以天计的失效，不会被这个窗口覆盖，结论只对本次窗口负责。
- 采集时 T3 被压缩为 1.2s（演示环境）；真实产线通常为 45s，现场复核超时判定时应以该机台实际的 T3 配置为准。
- 规则只判定 SECS/GEM 通讯与配置层（E5/E30/E37）：不评估工艺配方与硬件是否正常，也不覆盖 E40/E94 作业管理、E87/E90 载具追踪与 E37 Block Transfer。
- 报文时间戳取自抓包点所在主机的时钟；若抓包点在交换机镜像口，毫秒级时延结论应以设备侧时间戳复核。

## 8. 附：事务明细（前 40 条）

状态含义：`ok` 已配对，`timeout` 等满 T3 无回复，`lost` 请求后链路重建（事务随旧连接丢失），`orphan` 只有回复没有请求，`duplicate` 同一 system bytes 被并发复用。

| # | 报文 | 状态 | 时延 | 请求时刻 | 摘要 |
| --- | --- | --- | --- | --- | --- |
| 1 | `Select.req` | ok | 1.1ms | 00:00.0 |  |
| 3 | `S1F13 W` | ok | 0.0ms | 00:00.0 | [A'GEMLENS-HOST', A'1.0.0'] |
| 5 | `S2F33 W` | ok | 1.0ms | 00:00.0 | [U4[0], [[U4[1000], [A'DV:ControlState']], [U4[1001], [A'DV: |
| 7 | `S2F35 W` | ok | 0.5ms | 00:00.0 | [U4[0], [[U4[1], [U4[1000]]], [U4[2], [U4[1001]]], [U4[10],  |
| 9 | `S2F37 W` | ok | 0.8ms | 00:00.0 | [[T], [U4[1], U4[2], U4[10], U4[11], U4[20], U4[21]]] |
| 11 | `S1F17 W` | ok | 0.0ms | 00:00.0 |  |
| 14 | `S2F23 W` | ok | 0.5ms | 00:00.0 | [U4[1], A'000001', U4[0], U4[0], [U4[1003], U4[1001], U4[100 |
| 16 | `S2F41 W` | ok | 1.0ms | 00:00.0 | [A'START', [[A'WAFERID', A'W-001'], [A'LOTID', A'LOT-DEMO-00 |
| 20 | `S1F3 W` | ok | 0.0ms | 00:00.0 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 22 | `S1F3 W` | ok | 1.1ms | 00:00.5 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 24 | `S1F3 W` | ok | 1.0ms | 00:00.9 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 27 | `S1F3 W` | ok | 0.0ms | 00:01.3 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 29 | `S1F3 W` | ok | 1.5ms | 00:01.8 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 32 | `S1F3 W` | ok | 1.4ms | 00:02.3 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 34 | `S1F3 W` | ok | 1.0ms | 00:02.7 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |

---

规则说明与处置手册见 `docs/rules.md`；复现命令：`python -m gemlens simulate --scenario trace-gap`。
