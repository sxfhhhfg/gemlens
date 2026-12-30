# SECS/GEM 通讯取证报告

> 由 [GemLens](https://github.com/) 生成 · 采集点 `host` · 剧本 `t3-timeout` · 2026-12-30T18:34:38+08:00

**场景**：链路丢包导致 T3 超时

**结论**：发现 1 项通讯级故障，建议按报告顺序处理

## 快速处置顺序

按严重度与首次出现时间排序；判据与处置手册见 `docs/rules.md`。

1. 🔴 严重 `HSMS-T3-TIMEOUT` · 2 个请求在 T3（1.2s）内没有收到回复
   → 处置：1) 用同 system bytes 的请求在机台侧抓包，确认是否收到；2) 收到未回 → 查机台 GEM 实现/线程阻塞；未收到 → 查交换机、防火墙空闲断链、VLAN；3) 核对两端 T3 配置是否一致（Host 45s / 机台 45s 是常见默认值）。

## 1. 关键指标

| 指标 | 值 | 说明 |
| --- | --- | --- |
| 报文总数 | 38 | H2E 18 / E2H 20 |
| 事务数 | 18 | 超时 2，链路中断丢失 0，孤儿回复 0 |
| 采集时长 | 6.59s | 字节量 2725 B |
| 回复时延 | p50 1.0ms / p95 1.2ms | max 1.5ms，样本 15 条 |
| 异常 | 🔴 1 · 🟠 0 · 🔵 0 | 详见第 2 节 |
| 定时器 | T3=1.2s T5=0.3s T6=1.0s | SEMI 推荐 T3=45s，演示环境已压缩 |
| 生产 | 1 片 / 平均节拍 3.2s / 1125.0 WPH | 由 S6F11 ProcessStart/End 推算（演示节拍已压缩） |
| 可用率 | 48.6% | E10 生产时间 / 采集窗口 |

## 2. 异常清单

### 2.1 🔴 严重 · `HSMS-T3-TIMEOUT` · 2 个请求在 T3（1.2s）内没有收到回复

未闭合事务：S1F3 W×2。注意区分三种成因：①链路丢包/设备未送达；②机台收到但处理超时；③回复发了但被中间设备丢弃。抓包点决定结论方向——本采集点位于 Host 侧，因此"没有回复"等价于"Host 网卡上没看到"。因链路重建而丢失的事务单独归类为 `HSMS-TXN-LOST-ON-DISCONNECT`，不在此列。

**证据**

| # | 时间 | 方向 | 报文 | 摘要 |
| --- | --- | --- | --- | --- |
| 36 | 2026-12-30T18:34:33.953+08:00 | H2E | `S1F3 W` | [A'SV:RFReflectedPower', A'SV:ChamberPressure'] |
| 38 | 2026-12-30T18:34:35.392+08:00 | H2E | `S1F3 W` | [A'SV:RFReflectedPower', A'SV:ChamberPressure'] |

**处置建议**：1) 用同 system bytes 的请求在机台侧抓包，确认是否收到；2) 收到未回 → 查机台 GEM 实现/线程阻塞；未收到 → 查交换机、防火墙空闲断链、VLAN；3) 核对两端 T3 配置是否一致（Host 45s / 机台 45s 是常见默认值）。

## 3. 设备状态时间轴

| 起始 | 时长 | E79 状态 | E10 时间桶 | 来源 |
| --- | --- | --- | --- | --- |
| 00:00.0 | 3.2s | EXECUTING | PRODUCTIVE | S6F11/CEID2 |
| 00:03.2 | 3.39s | IDLE | STANDBY | S6F11/CEID2 |

```
 00:00.0  ███████████████████████████                               EXECUTING  (PRODUCTIVE)
 00:03.2  █████████████████████████████                             IDLE       (STANDBY)
```

## 4. 报警

无报警上报。

## 5. E30 Trace

本次采集未启动 Trace（无 S2F23）。

## 6. 报文分布（Top 15）

| 报文 | 次数 |
| --- | --- |
| `S1F3 W` | 11 |
| `S1F4` | 8 |
| `S6F11` | 5 |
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
| `S1F18` | 1 |

## 7. 本次采集的局限

- 采集窗口只有 6.59s：报警疲劳、匹配网络老化这类以小时乃至以天计的失效，不会被这个窗口覆盖，结论只对本次窗口负责。
- 采集时 T3 被压缩为 1.2s（演示环境）；真实产线通常为 45s，现场复核超时判定时应以该机台实际的 T3 配置为准。
- 本次未启动 E30 Trace（无 S2F23）：没有过程数据，因此"参数是否已经在报警前漂移"这类判断不可用，需先让 Host 下发 Trace 再复测。
- 规则只判定 SECS/GEM 通讯与配置层（E5/E30/E37）：不评估工艺配方与硬件是否正常，也不覆盖 E40/E94 作业管理、E87/E90 载具追踪与 E37 Block Transfer。
- 报文时间戳取自抓包点所在主机的时钟；若抓包点在交换机镜像口，毫秒级时延结论应以设备侧时间戳复核。

## 8. 附：事务明细（前 40 条）

状态含义：`ok` 已配对，`timeout` 等满 T3 无回复，`lost` 请求后链路重建（事务随旧连接丢失），`orphan` 只有回复没有请求，`duplicate` 同一 system bytes 被并发复用。

| # | 报文 | 状态 | 时延 | 请求时刻 | 摘要 |
| --- | --- | --- | --- | --- | --- |
| 1 | `Select.req` | ok | 1.2ms | 00:00.0 |  |
| 3 | `S1F13 W` | ok | 0.0ms | 00:00.0 | [A'GEMLENS-HOST', A'1.0.0'] |
| 5 | `S2F33 W` | ok | 1.0ms | 00:00.0 | [U4[0], [[U4[1000], [A'DV:ControlState']], [U4[1001], [A'DV: |
| 7 | `S2F35 W` | ok | 1.5ms | 00:00.0 | [U4[0], [[U4[1], [U4[1000]]], [U4[2], [U4[1001]]], [U4[10],  |
| 9 | `S2F37 W` | ok | 0.5ms | 00:00.0 | [[T], [U4[1], U4[2], U4[10], U4[11], U4[20], U4[21]]] |
| 11 | `S1F17 W` | ok | 1.0ms | 00:00.0 |  |
| 14 | `S2F41 W` | ok | 1.0ms | 00:00.0 | [A'START', [[A'WAFERID', A'W-001'], [A'LOTID', A'LOT-DEMO-00 |
| 18 | `S1F3 W` | ok | 0.0ms | 00:00.0 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 20 | `S1F3 W` | ok | 1.0ms | 00:00.5 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 22 | `S1F3 W` | ok | 1.1ms | 00:00.9 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 24 | `S1F3 W` | ok | 0.0ms | 00:01.4 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 26 | `S1F3 W` | ok | 1.0ms | 00:01.8 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 28 | `S1F3 W` | ok | 1.0ms | 00:02.2 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 30 | `S1F3 W` | ok | 1.1ms | 00:02.7 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 32 | `S1F3 W` | ok | 1.2ms | 00:03.1 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 36 | `S1F3 W` | timeout | - | 00:03.7 | [A'SV:RFReflectedPower', A'SV:ChamberPressure'] |
| 38 | `S1F3 W` | timeout | - | 00:05.2 | [A'SV:RFReflectedPower', A'SV:ChamberPressure'] |
| 40 | `S1F3 W` | pending | - | 00:06.6 | [A'SV:RFReflectedPower', A'SV:ChamberPressure'] |

---

规则说明与处置手册见 `docs/rules.md`；复现命令：`python -m gemlens simulate --scenario t3-timeout`。
