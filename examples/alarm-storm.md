# SECS/GEM 通讯取证报告

> 由 [GemLens](https://github.com/) 生成 · 采集点 `host` · 剧本 `alarm-storm` · 2026-12-30T18:35:05+08:00

**场景**：报警风暴

**结论**：无致命故障，但有 1 项需要关注

## 快速处置顺序

按严重度与首次出现时间排序；判据与处置手册见 `docs/rules.md`。

1. 🟠 警告 `E5-ALARM-FLOOD` · 15s 内触发 6 次报警（涉及 3 个 ALID）
   → 处置：对同一 ALID 设置触发/复位滞环与最小间隔；对同一根因（如气源压力）合并为主报警+子报警。

## 1. 关键指标

| 指标 | 值 | 说明 |
| --- | --- | --- |
| 报文总数 | 79 | H2E 23 / E2H 56 |
| 事务数 | 23 | 超时 0，链路中断丢失 0，孤儿回复 0 |
| 采集时长 | 6.59s | 字节量 5390 B |
| 回复时延 | p50 0.6ms / p95 1.5ms | max 1.6ms，样本 23 条 |
| 异常 | 🔴 0 · 🟠 1 · 🔵 0 | 详见第 2 节 |
| 定时器 | T3=1.2s T5=0.3s T6=1.0s | SEMI 推荐 T3=45s，演示环境已压缩 |
| 生产 | 2 片 / 平均节拍 3.0s / 1200.0 WPH | 由 S6F11 ProcessStart/End 推算（演示节拍已压缩） |
| 可用率 | 91.1% | E10 生产时间 / 采集窗口 |

## 2. 异常清单

### 2.1 🟠 警告 · `E5-ALARM-FLOOD` · 15s 内触发 6 次报警（涉及 3 个 ALID）

报警风暴会让操作员失去对报警的信任（报警疲劳/Alarm Fatigue），进而习惯性静音，真正致命的报警被淹没。工程上应先做报警去抖与根因合并，而不是让每片、每分钟都单独上抛。

**证据**

| # | 时间 | 方向 | 报文 | 摘要 |
| --- | --- | --- | --- | --- |
| 22 | 00:00.7 | E2H | `S5F1` | [B[1], U4[2001], A'Gas Supply Pressure Low'] |
| 26 | 00:01.0 | E2H | `S5F1` | [B[1], U4[1003], A'He Backside Leak'] |
| 30 | 00:01.6 | E2H | `S5F1` | [B[1], U4[1005], A'Particle Excursion'] |
| 34 | 00:02.0 | E2H | `S5F1` | [B[1], U4[1005], A'Particle Excursion'] |
| 40 | 00:02.7 | E2H | `S5F1` | [B[1], U4[1003], A'He Backside Leak'] |
| 42 | 00:02.7 | E2H | `S5F1` | [B[1], U4[2001], A'Gas Supply Pressure Low'] |
| 54 | 00:04.0 | E2H | `S5F1` | [B[1], U4[2001], A'Gas Supply Pressure Low'] |
| 58 | 00:04.3 | E2H | `S5F1` | [B[1], U4[1003], A'He Backside Leak'] |

**处置建议**：对同一 ALID 设置触发/复位滞环与最小间隔；对同一根因（如气源压力）合并为主报警+子报警。

## 3. 设备状态时间轴

| 起始 | 时长 | E79 状态 | E10 时间桶 | 来源 |
| --- | --- | --- | --- | --- |
| 00:00.0 | 2.94s | EXECUTING | PRODUCTIVE | S6F11/CEID2 |
| 00:03.0 | 0.34s | IDLE | STANDBY | S6F11/CEID2 |
| 00:03.3 | 3.06s | EXECUTING | PRODUCTIVE | S6F11/CEID2 |
| 00:06.4 | 0.24s | IDLE | STANDBY | S6F11/CEID2 |

```
 00:00.0  █████████████████████████                                 EXECUTING  (PRODUCTIVE)
 00:03.0  ███                                                       IDLE       (STANDBY)
 00:03.3  ██████████████████████████                                EXECUTING  (PRODUCTIVE)
 00:06.4  ██                                                        IDLE       (STANDBY)
```

## 4. 报警

| 时间 | ALID | 动作 | 文本 | 严重度 |
| --- | --- | --- | --- | --- |
| 00:00.7 | 2001 (GAS_SUPPLY_LOW) | SET | Gas Supply Pressure Low | MAJOR |
| 00:01.0 | 1003 (HE_BACKSIDE_LEAK) | SET | He Backside Leak | CRITICAL |
| 00:01.6 | 1005 (PARTICLE_EXCURSION) | SET | Particle Excursion | MINOR |
| 00:02.0 | 1005 (PARTICLE_EXCURSION) | CLEAR | Particle Excursion | MINOR |
| 00:02.7 | 1003 (HE_BACKSIDE_LEAK) | CLEAR | He Backside Leak | CRITICAL |
| 00:02.7 | 2001 (GAS_SUPPLY_LOW) | CLEAR | Gas Supply Pressure Low | MAJOR |
| 00:04.0 | 2001 (GAS_SUPPLY_LOW) | SET | Gas Supply Pressure Low | MAJOR |
| 00:04.3 | 1003 (HE_BACKSIDE_LEAK) | SET | He Backside Leak | CRITICAL |
| 00:05.1 | 1005 (PARTICLE_EXCURSION) | SET | Particle Excursion | MINOR |
| 00:05.4 | 1005 (PARTICLE_EXCURSION) | CLEAR | Particle Excursion | MINOR |
| 00:06.1 | 2001 (GAS_SUPPLY_LOW) | CLEAR | Gas Supply Pressure Low | MAJOR |
| 00:06.2 | 1003 (HE_BACKSIDE_LEAK) | CLEAR | He Backside Leak | CRITICAL |

**根因与处置**

- `ALID 2001` Gas Supply Pressure Low：厂务气源压力不足或气柜减压阀异常；建议：通知厂务确认气源压力，检查气柜减压阀与钢瓶余量
- `ALID 1003` He Backside Leak：静电吸盘（ESC）吸附不良或 He 管路泄漏，会导致晶圆翘曲与温度失控；建议：立即停止加工并检查 ESC 吸附电流与 He 泄漏率，避免整批晶圆报废
- `ALID 1005` Particle Excursion：腔体内壁/喷淋头颗粒脱落；建议：触发颗粒复检与腔体清洁（Clean Recipe），必要时做 wipe 测试

## 5. E30 Trace

本次采集未启动 Trace（无 S2F23）。

## 6. 报文分布（Top 15）

| 报文 | 次数 |
| --- | --- |
| `S6F11` | 21 |
| `S1F3 W` | 14 |
| `S1F4` | 14 |
| `S5F1` | 12 |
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

- 采集窗口只有 6.59s：报警疲劳、匹配网络老化这类以小时乃至以天计的失效，不会被这个窗口覆盖，结论只对本次窗口负责。
- 采集时 T3 被压缩为 1.2s（演示环境）；真实产线通常为 45s，现场复核超时判定时应以该机台实际的 T3 配置为准。
- 本次未启动 E30 Trace（无 S2F23）：没有过程数据，因此"参数是否已经在报警前漂移"这类判断不可用，需先让 Host 下发 Trace 再复测。
- 规则只判定 SECS/GEM 通讯与配置层（E5/E30/E37）：不评估工艺配方与硬件是否正常，也不覆盖 E40/E94 作业管理、E87/E90 载具追踪与 E37 Block Transfer。
- 报文时间戳取自抓包点所在主机的时钟；若抓包点在交换机镜像口，毫秒级时延结论应以设备侧时间戳复核。

## 8. 附：事务明细（前 40 条）

状态含义：`ok` 已配对，`timeout` 等满 T3 无回复，`lost` 请求后链路重建（事务随旧连接丢失），`orphan` 只有回复没有请求，`duplicate` 同一 system bytes 被并发复用。

| # | 报文 | 状态 | 时延 | 请求时刻 | 摘要 |
| --- | --- | --- | --- | --- | --- |
| 1 | `Select.req` | ok | 1.0ms | 00:00.0 |  |
| 3 | `S1F13 W` | ok | 1.4ms | 00:00.0 | [A'GEMLENS-HOST', A'1.0.0'] |
| 5 | `S2F33 W` | ok | 0.0ms | 00:00.0 | [U4[0], [[U4[1000], [A'DV:ControlState']], [U4[1001], [A'DV: |
| 7 | `S2F35 W` | ok | 0.5ms | 00:00.0 | [U4[0], [[U4[1], [U4[1000]]], [U4[2], [U4[1001]]], [U4[10],  |
| 9 | `S2F37 W` | ok | 0.0ms | 00:00.0 | [[T], [U4[1], U4[2], U4[10], U4[11], U4[20], U4[21]]] |
| 11 | `S1F17 W` | ok | 1.0ms | 00:00.0 |  |
| 14 | `S2F41 W` | ok | 1.0ms | 00:00.0 | [A'START', [[A'WAFERID', A'W-001'], [A'LOTID', A'LOT-DEMO-00 |
| 18 | `S1F3 W` | ok | 1.5ms | 00:00.0 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 20 | `S1F3 W` | ok | 0.6ms | 00:00.5 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 24 | `S1F3 W` | ok | 1.3ms | 00:00.9 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 28 | `S1F3 W` | ok | 1.0ms | 00:01.3 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 32 | `S1F3 W` | ok | 1.1ms | 00:01.8 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 36 | `S1F3 W` | ok | 0.5ms | 00:02.2 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 38 | `S1F3 W` | ok | 0.0ms | 00:02.7 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 46 | `S2F41 W` | ok | 1.6ms | 00:03.3 | [A'START', [[A'WAFERID', A'W-002'], [A'LOTID', A'LOT-DEMO-00 |
| 50 | `S1F3 W` | ok | 0.0ms | 00:03.3 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 52 | `S1F3 W` | ok | 0.0ms | 00:03.7 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 56 | `S1F3 W` | ok | 0.0ms | 00:04.2 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 60 | `S1F3 W` | ok | 0.0ms | 00:04.6 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 62 | `S1F3 W` | ok | 0.0ms | 00:05.1 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 68 | `S1F3 W` | ok | 1.1ms | 00:05.5 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 70 | `S1F3 W` | ok | 1.1ms | 00:06.0 | [A'SV:RFReflectedPower', A'SV:ChamberPressure', A'SV:ESCTemp |
| 78 | `S5F5 W` | ok | 0.6ms | 00:06.6 | [] |

---

规则说明与处置手册见 `docs/rules.md`；复现命令：`python -m gemlens simulate --scenario alarm-storm`。
