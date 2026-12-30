# SECS/GEM 通讯取证报告

> 由 [GemLens](https://github.com/) 生成 · 采集点 `host` · 剧本 `link-flap` · 2026-12-30T18:34:54+08:00

**场景**：链路闪断后未重建通讯

**结论**：发现 1 项通讯级故障，建议按报告顺序处理

## 快速处置顺序

按严重度与首次出现时间排序；判据与处置手册见 `docs/rules.md`。

1. 🔴 严重 `GEM-RECONNECT-NO-COMMS` · 链路重建后没有重新建立通讯（缺 S1F13/S1F14）
   → 处置：在 Host 的重连逻辑里补 S1F13 与 S1F17，并在机台侧断链时把控制状态复位为 Offline。
2. 🟠 警告 `HSMS-TXN-LOST-ON-DISCONNECT` · 1 个事务随链路中断一起丢失（不是 T3 超时）
   → 处置：Host 重连后必须重建会话并按业务重要性重放未完成事务（例如未确认的 S2F41 START）；机台侧应在断链时把控制状态复位为 Offline，避免"以为自己还在线"。

## 1. 关键指标

| 指标 | 值 | 说明 |
| --- | --- | --- |
| 报文总数 | 42 | H2E 19 / E2H 23 |
| 事务数 | 19 | 超时 0，链路中断丢失 1，孤儿回复 0 |
| 采集时长 | 6.47s | 字节量 2682 B |
| 回复时延 | p50 1.0ms / p95 1.4ms | max 1.5ms，样本 18 条 |
| 异常 | 🔴 1 · 🟠 1 · 🔵 0 | 详见第 2 节 |
| 定时器 | T3=1.2s T5=0.3s T6=1.0s | SEMI 推荐 T3=45s，演示环境已压缩 |
| 生产 | 1 片 / 平均节拍 2.85s / 1263.2 WPH | 由 S6F11 ProcessStart/End 推算（演示节拍已压缩） |
| 可用率 | 44.0% | E10 生产时间 / 采集窗口 |

## 2. 异常清单

### 2.1 🔴 严重 · `GEM-RECONNECT-NO-COMMS` · 链路重建后没有重新建立通讯（缺 S1F13/S1F14）

抓包中共有 2 次成功的 Select，最后一次之后没有任何 S1F13。GEM 要求通讯中断后必须重新走 Establish Communications；否则 Host 侧的状态视图（在线/离线、报警、事件订阅）与实际机台状态不一致，后续所有事件都可能丢失。

**证据**

| # | 时间 | 方向 | 报文 | 摘要 |
| --- | --- | --- | --- | --- |
| 2 | 00:00.0 | E2H | `Select.rsp` |  |
| 37 | 00:03.8 | E2H | `Select.rsp` |  |

**处置建议**：在 Host 的重连逻辑里补 S1F13 与 S1F17，并在机台侧断链时把控制状态复位为 Offline。

### 2.2 🟠 警告 · `HSMS-TXN-LOST-ON-DISCONNECT` · 1 个事务随链路中断一起丢失（不是 T3 超时）

未闭合事务：S1F3 W×1。判定依据：请求之后又出现了新的 Select.req，说明链路曾断开并重建，事务是随旧连接一起被丢弃的。这与"机台收到但不回"是两种不同的故障——前者查网络/交换机/网线，后者查机台 GEM 实现，处置方向完全相反。

**证据**

| # | 时间 | 方向 | 报文 | 摘要 |
| --- | --- | --- | --- | --- |
| 34 | 00:03.5 | H2E | `S1F3 W` | [A'SV:ChamberPressure'] |

**处置建议**：Host 重连后必须重建会话并按业务重要性重放未完成事务（例如未确认的 S2F41 START）；机台侧应在断链时把控制状态复位为 Offline，避免"以为自己还在线"。

## 3. 设备状态时间轴

| 起始 | 时长 | E79 状态 | E10 时间桶 | 来源 |
| --- | --- | --- | --- | --- |
| 00:00.0 | 2.85s | EXECUTING | PRODUCTIVE | S6F11/CEID2 |
| 00:02.9 | 3.61s | IDLE | STANDBY | S6F11/CEID2 |

```
 00:00.0  █████████████████████████                                 EXECUTING  (PRODUCTIVE)
 00:02.9  ███████████████████████████████                           IDLE       (STANDBY)
```

## 4. 报警

无报警上报。

## 5. E30 Trace

本次采集未启动 Trace（无 S2F23）。

## 6. 报文分布（Top 15）

| 报文 | 次数 |
| --- | --- |
| `S1F3 W` | 11 |
| `S1F4` | 10 |
| `S6F11` | 5 |
| `Select.req` | 2 |
| `Select.rsp` | 2 |
| `S1F13 W` | 1 |
| `S1F14` | 1 |
| `S2F33 W` | 1 |
| `S2F34` | 1 |
| `S2F35 W` | 1 |
| `S2F36` | 1 |
| `S2F37 W` | 1 |
| `S2F38` | 1 |
| `S1F17 W` | 1 |
| `S1F18` | 1 |

## 7. 本次采集的局限

- 采集窗口只有 6.47s：报警疲劳、匹配网络老化这类以小时乃至以天计的失效，不会被这个窗口覆盖，结论只对本次窗口负责。
- 采集时 T3 被压缩为 1.2s（演示环境）；真实产线通常为 45s，现场复核超时判定时应以该机台实际的 T3 配置为准。
- 本次未启动 E30 Trace（无 S2F23）：没有过程数据，因此"参数是否已经在报警前漂移"这类判断不可用，需先让 Host 下发 Trace 再复测。
- 规则只判定 SECS/GEM 通讯与配置层（E5/E30/E37）：不评估工艺配方与硬件是否正常，也不覆盖 E40/E94 作业管理、E87/E90 载具追踪与 E37 Block Transfer。
- 报文时间戳取自抓包点所在主机的时钟；若抓包点在交换机镜像口，毫秒级时延结论应以设备侧时间戳复核。

## 8. 附：事务明细（前 40 条）

状态含义：`ok` 已配对，`timeout` 等满 T3 无回复，`lost` 请求后链路重建（事务随旧连接丢失），`orphan` 只有回复没有请求，`duplicate` 同一 system bytes 被并发复用。

| # | 报文 | 状态 | 时延 | 请求时刻 | 摘要 |
| --- | --- | --- | --- | --- | --- |
| 1 | `Select.req` | ok | 0.5ms | 00:00.0 |  |
| 3 | `S1F13 W` | ok | 1.0ms | 00:00.0 | [A'GEMLENS-HOST', A'1.0.0'] |
| 5 | `S2F33 W` | ok | 1.0ms | 00:00.0 | [U4[0], [[U4[1000], [A'DV:ControlState']], [U4[1001], [A'DV: |
| 7 | `S2F35 W` | ok | 0.0ms | 00:00.0 | [U4[0], [[U4[1], [U4[1000]]], [U4[2], [U4[1001]]], [U4[10],  |
| 9 | `S2F37 W` | ok | 1.5ms | 00:00.0 | [[T], [U4[1], U4[2], U4[10], U4[11], U4[20], U4[21]]] |
| 11 | `S1F17 W` | ok | 1.1ms | 00:00.0 |  |
| 14 | `S2F41 W` | ok | 1.0ms | 00:00.0 | [A'START', [[A'WAFERID', A'W-001'], [A'LOTID', A'LOT-DEMO-00 |
| 18 | `S1F3 W` | ok | 0.0ms | 00:00.0 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 20 | `S1F3 W` | ok | 1.0ms | 00:00.5 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 22 | `S1F3 W` | ok | 0.6ms | 00:00.9 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 24 | `S1F3 W` | ok | 0.0ms | 00:01.3 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 26 | `S1F3 W` | ok | 1.4ms | 00:01.8 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 28 | `S1F3 W` | ok | 1.0ms | 00:02.2 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 30 | `S1F3 W` | ok | 0.0ms | 00:02.6 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 34 | `S1F3 W` | lost | - | 00:03.5 | [A'SV:ChamberPressure'] |
| 36 | `Select.req` | ok | 0.0ms | 00:03.8 |  |
| 38 | `S1F3 W` | ok | 1.0ms | 00:05.3 | [A'SV:ChamberPressure'] |
| 40 | `S1F3 W` | ok | 1.0ms | 00:05.9 | [A'SV:ChamberPressure'] |
| 42 | `S1F3 W` | ok | 1.0ms | 00:06.5 | [A'SV:ChamberPressure'] |

---

规则说明与处置手册见 `docs/rules.md`；复现命令：`python -m gemlens simulate --scenario link-flap`。
