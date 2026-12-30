# SECS/GEM 通讯取证报告

> 由 [GemLens](https://github.com/) 生成 · 采集点 `host` · 剧本 `baseline` · 2026-12-30T18:34:19+08:00

**场景**：健康基线

**结论**：未发现规则覆盖范围内的异常

## 快速处置顺序

本次采集未命中任何规则：通讯时序、事件/报告配置、报警与 Trace 上报在规则覆盖范围内均正常。

## 1. 关键指标

| 指标 | 值 | 说明 |
| --- | --- | --- |
| 报文总数 | 65 | H2E 25 / E2H 40 |
| 事务数 | 25 | 超时 0，链路中断丢失 0，孤儿回复 0 |
| 采集时长 | 6.53s | 字节量 5583 B |
| 回复时延 | p50 1.0ms / p95 1.5ms | max 1.5ms，样本 25 条 |
| 异常 | 🔴 0 · 🟠 0 · 🔵 0 | 详见第 2 节 |
| 定时器 | T3=1.2s T5=0.3s T6=1.0s | SEMI 推荐 T3=45s，演示环境已压缩 |
| 生产 | 2 片 / 平均节拍 2.92s / 1235.0 WPH | 由 S6F11 ProcessStart/End 推算（演示节拍已压缩） |
| 可用率 | 89.2% | E10 生产时间 / 采集窗口 |

## 2. 异常清单

未发现规则覆盖范围内的异常。

## 3. 设备状态时间轴

| 起始 | 时长 | E79 状态 | E10 时间桶 | 来源 |
| --- | --- | --- | --- | --- |
| 00:00.0 | 3.06s | EXECUTING | PRODUCTIVE | S6F11/CEID2 |
| 00:03.1 | 0.2s | IDLE | STANDBY | S6F11/CEID2 |
| 00:03.3 | 2.77s | EXECUTING | PRODUCTIVE | S6F11/CEID2 |
| 00:06.0 | 0.5s | IDLE | STANDBY | S6F11/CEID2 |

```
 00:00.0  ██████████████████████████                                EXECUTING  (PRODUCTIVE)
 00:03.1  ██                                                        IDLE       (STANDBY)
 00:03.3  ████████████████████████                                  EXECUTING  (PRODUCTIVE)
 00:06.0  ████                                                      IDLE       (STANDBY)
```

## 4. 报警

无报警上报。

## 5. E30 Trace

- TRID `1`，DSPER `000001`，TOTSMP `0`，RepGSZ `0`
- 采样数 **6**，缺口 **0** 处，序号未递增 **0** 处
- 采样间隔：均值 0.997s / 最大 1.023s / 标准差 0.015s（DSPER 承诺 1s）

| 变量 | 样本 | 最小 | 最大 | 末值 |
| --- | --- | --- | --- | --- |
| `SV:RFReflectedPower` | 6 | 0.00 | 6.31 | 0.16 |
| `SV:ChamberPressure` | 6 | 11.76 | 760.13 | 760.00 |
| `SV:HeBacksidePressure` | 6 | 0.00 | 8.12 | 0.00 |
| `SV:EndpointSignal` | 6 | 0.00 | 0.71 | 0.00 |
| `SV:RFForwardPower` | 6 | 0.00 | 800.00 | 0.00 |

## 6. 报文分布（Top 15）

| 报文 | 次数 |
| --- | --- |
| `S1F3 W` | 15 |
| `S1F4` | 15 |
| `S6F11` | 9 |
| `S6F1` | 6 |
| `S2F41 W` | 2 |
| `S2F42` | 2 |
| `Select.req` | 1 |
| `Select.rsp` | 1 |
| `S1F13 W` | 1 |
| `S1F14` | 1 |
| `S2F33 W` | 1 |
| `S2F34` | 1 |
| `S2F35 W` | 1 |
| `S2F36` | 1 |
| `S2F37 W` | 1 |

## 7. 本次采集的局限

- 采集窗口只有 6.53s：报警疲劳、匹配网络老化这类以小时乃至以天计的失效，不会被这个窗口覆盖，结论只对本次窗口负责。
- 采集时 T3 被压缩为 1.2s（演示环境）；真实产线通常为 45s，现场复核超时判定时应以该机台实际的 T3 配置为准。
- 规则只判定 SECS/GEM 通讯与配置层（E5/E30/E37）：不评估工艺配方与硬件是否正常，也不覆盖 E40/E94 作业管理、E87/E90 载具追踪与 E37 Block Transfer。
- 报文时间戳取自抓包点所在主机的时钟；若抓包点在交换机镜像口，毫秒级时延结论应以设备侧时间戳复核。

## 8. 附：事务明细（前 40 条）

状态含义：`ok` 已配对，`timeout` 等满 T3 无回复，`lost` 请求后链路重建（事务随旧连接丢失），`orphan` 只有回复没有请求，`duplicate` 同一 system bytes 被并发复用。

| # | 报文 | 状态 | 时延 | 请求时刻 | 摘要 |
| --- | --- | --- | --- | --- | --- |
| 1 | `Select.req` | ok | 1.4ms | 00:00.0 |  |
| 3 | `S1F13 W` | ok | 1.0ms | 00:00.0 | [A'GEMLENS-HOST', A'1.0.0'] |
| 5 | `S2F33 W` | ok | 1.0ms | 00:00.0 | [U4[0], [[U4[1000], [A'DV:ControlState']], [U4[1001], [A'DV: |
| 7 | `S2F35 W` | ok | 0.0ms | 00:00.0 | [U4[0], [[U4[1], [U4[1000]]], [U4[2], [U4[1001]]], [U4[10],  |
| 9 | `S2F37 W` | ok | 1.5ms | 00:00.0 | [[T], [U4[1], U4[2], U4[10], U4[11], U4[20], U4[21]]] |
| 11 | `S1F17 W` | ok | 1.0ms | 00:00.0 |  |
| 14 | `S2F23 W` | ok | 0.0ms | 00:00.0 | [U4[1], A'000001', U4[0], U4[0], [U4[1003], U4[1001], U4[100 |
| 16 | `S2F41 W` | ok | 1.5ms | 00:00.0 | [A'START', [[A'WAFERID', A'W-001'], [A'LOTID', A'LOT-DEMO-00 |
| 20 | `S1F3 W` | ok | 0.0ms | 00:00.0 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 22 | `S1F3 W` | ok | 1.2ms | 00:00.5 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 24 | `S1F3 W` | ok | 1.0ms | 00:00.9 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 27 | `S1F3 W` | ok | 1.2ms | 00:01.3 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 29 | `S1F3 W` | ok | 1.0ms | 00:01.8 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 32 | `S1F3 W` | ok | 1.0ms | 00:02.2 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 34 | `S1F3 W` | ok | 1.2ms | 00:02.7 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 39 | `S2F41 W` | ok | 1.0ms | 00:03.3 | [A'START', [[A'WAFERID', A'W-002'], [A'LOTID', A'LOT-DEMO-00 |
| 43 | `S1F3 W` | ok | 0.5ms | 00:03.3 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 45 | `S1F3 W` | ok | 1.2ms | 00:03.7 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 48 | `S1F3 W` | ok | 1.1ms | 00:04.1 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 50 | `S1F3 W` | ok | 1.2ms | 00:04.6 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 52 | `S1F3 W` | ok | 1.0ms | 00:05.0 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 55 | `S1F3 W` | ok | 1.0ms | 00:05.5 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 57 | `S1F3 W` | ok | 0.0ms | 00:05.9 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 62 | `S1F3 W` | ok | 0.0ms | 00:06.5 | [A'SV:RFReflectedPower'] |
| 64 | `S5F5 W` | ok | 0.0ms | 00:06.5 | [] |

---

规则说明与处置手册见 `docs/rules.md`；复现命令：`python -m gemlens simulate --scenario baseline`。
