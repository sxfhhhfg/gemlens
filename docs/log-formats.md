# 日志与抓包格式

GemLens 吃两种输入，输出统一是 `jsonl`。

## 1. 原生格式（jsonl，推荐）

一行一个 JSON 对象。第一行必须是 `meta`，之后是 `frame` 或 `fault`。

```jsonl
{"type":"meta","schema":1,"tool":"gemlens","capture_point":"host","timers":{"t3":1.2,"t5":0.3,"t6":1.0,"t7":10.0,"t8":3.0}}
{"type":"frame","seq":1,"ts":"2026-12-29T22:14:03.118+08:00","ts_ms":1798553643118.4,"dir":"H2E","raw":"0000000affff0000000000010001","stype":1,"label":"Select.req","system_bytes":1,"session_id":65535,"ptype":0,"body_hex":""}
{"type":"frame","seq":3,"ts":"2026-12-29T22:14:03.203+08:00","ts_ms":1798553643203.1,"dir":"H2E","raw":"0000001affff810d00000002000000010102410d...","stype":0,"label":"S1F13 W","system_bytes":2,"session_id":0,"ptype":0,"stream":1,"function":13,"wbit":true,"body_hex":"0102410d...","body_sml":"<L [2]\n  <A [13] 'VIRTUAL-ETCH1'>\n  <A [5] '1.0.0'>\n>","body_brief":"[A'VIRTUAL-ETCH1', A'1.0.0']"}
```

### meta

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `schema` | int | 格式版本，当前为 1 |
| `capture_point` | str | 采集点，`host` / `equipment` / `unknown` |
| `timers` | object | 采集时的 T3/T5/T6/T7/T8（秒）。必须与现场配置一致，否则超时判定会偏 |
| `scenario` | str | 演示剧本名（真实抓包没有这个字段） |
| `duration_s` / `frame_count` | num | 便于快速预览 |

`timers` 是这份格式里最容易填错、后果又最直接的一项。填成默认值而现场是别的值，T3 超时那条规则就会给出错误结论。

### frame

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `seq` | int | 采集顺序号（唯一），报告中用作证据编号 |
| `ts` | str | ISO8601 带时区 |
| `ts_ms` | float | epoch 毫秒，所有时间计算以此为准 |
| `dir` | str | `H2E`（Host→设备）或 `E2H` |
| `stype` | int | 0=数据报文；1..9=控制报文 |
| `label` | str | 可读名：`S6F11`、`Select.req`… |
| `system_bytes` | int | 事务标识，配对唯一依据 |
| `session_id` | int | 数据报文为 Device ID；控制报文为 65535 |
| `stream` / `function` / `wbit` | int/bool | 仅数据报文 |
| `status` | int | 仅 Select.rsp / Deselect.rsp |
| `body_hex` | str | 消息体原始字节 |
| `body_sml` | str/null | 解码结果（仅供人看；分析时会从 `body_hex` 重新解析） |
| `decode_error` | str | 解码失败原因 |
| `raw` | str | 完整帧（含 4 字节长度前缀） |
| `note` | str | 采集标注（可选） |

### fault（仅演示）

| 字段 | 说明 |
| --- | --- |
| `code` | `SHIM_DROP` / `SHIM_DELAY` / `SHIM_CORRUPT` / `SHIM_RESET` |
| `dir` | 影响方向 |
| `detail` | 受影响的报文标签 |
| `note` | 人写的说明 |

规则引擎不读 `fault`。它只是 selftest 的真值，以及 Web 分析台「注入真值」面板的对照数据。规则要是能读到它，检出率就只是抄答案的准确率。

## 2. 文本格式（兼容现场导出）

每行三段：`<ISO 时间> <方向> <完整帧 hex>`，`#` 开头为注释。

```text
# 由 EAP 网关导出的 HSMS 报文
2026-12-29T10:00:00.100+08:00 H2E 0000000affff0000000000010001
2026-12-29T10:00:00.115+08:00 E2H 0000000affff0000000000010002
2026-12-29T10:00:00.230+08:00 H2E 00000022ffff810d00000002000000010102...
```

几个硬性要求：

- 时间必须是 ISO8601（`datetime.fromisoformat` 能解析）；
- 方向只接受 `H2E` / `E2H`；
- hex 可以带空格或连字符，会被自动去掉；
- 一行必须是一条完整的 HSMS 帧（含 4 字节长度前缀），不接受 TCP 流切片。想直接把 `tcpdump` 的 payload 逐段丢进来的做法行不通，得先按长度前缀重新切帧。

导入时会逐行解码，补齐 `label` / `body_sml` 等派生字段：

```bash
python -m gemlens analyze site-export.log --md report.md --json report.json
```

文本格式没有 meta，因此按 SEMI 默认定时器（T3=45s）判定超时。现场 T3 不是 45s 的话，这个前提就不成立——要么在导出时加一行注释说明，要么导入后改 jsonl 的 meta。

## 3. 如何抓真实报文

三种常用做法，按可靠性排序：

1. EAP 侧落盘：在自己的 EAP 里加一个 hook，把收发帧按上面的格式写文件。最准确，因为就是 Host 自己看到的字节，时延也代表 Host 的真实体感。
2. 镜像端口：交换机做端口镜像，`tcpdump -i eth1 -w hsms.pcap port 5000`，再用脚本把 payload 转成文本格式。注意抓包主机的时钟精度，毫秒级时延结论会受它影响。
3. 机台侧抓包：定位"请求到底有没有到机台"时必须两侧同时抓。单侧抓包只能证明"我这侧没看到"，这个区别在定责时很关键。

## 4. 采集窗口的取舍

- 很多判定依赖"事务是否闭合"，所以抓包尽量从连接建立（Select）开始。截在中间会产生一批 `HSMS-ORPHAN-REPLY`，报告里会提示这一点，但噪声还是要花时间分辨。
- 报警风暴、漂移趋势需要足够长的窗口：建议 ≥ 30 秒或 ≥ 3 个加工周期。窗口太短时，规则不会硬报，但报告会在"本次采集的局限"里标出来。
- 抓包结束时若有未闭合事务，且距 T3 还有余量，规则保守地不判超时（状态记为 `pending` 而不是 `timeout`）。宁可漏一条，也不把"还没到时间"说成"机台不回"。
- 若窗口内出现过第二次 `Select.req`（链路重建），在此之前未闭合的事务记为 `lost`。它随旧连接一起丢了，和"机台收到不回"是两回事，报告会分列。
