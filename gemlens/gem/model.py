"""GEM（SEMI E30）语义模型。

这一层把"标准报文"翻译成"产线语义"，是 GemLens 与通用 SECS 解析器最大的
区别：解析器只知道 ``S6F11``，GemLens 知道这里面是 ``CEID=10 ProcessStart``、
带的是哪支晶圆、落在 E79 的哪个状态、对应 E10 的哪个状态桶，于是才能算
可用率、才能解释"为什么 host 没收到事件"。

命名遵循 GEM 的 VID 命名惯例：``SV:`` 状态变量 / ``DV:`` 数据变量 /
``EC:`` 设备常量。SVID 是 E30 Trace 用的数字 ID，与名字一一对应。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

__all__ = [
    "ALID_DEFS",
    "ALID_BY_ID",
    "CEID_DEFS",
    "CEID_BY_ID",
    "ControlState",
    "E10_DESCRIPTIONS",
    "E10State",
    "E79State",
    "RPTID_DEFS",
    "SVID_BY_ID",
    "SVID_BY_NAME",
    "SVID_DEFS",
    "SvDef",
    "AlidDef",
    "CeidDef",
]


# ---------------------------------------------------------------------- 状态模型
class ControlState(str, Enum):
    """GEM 控制状态（E30 §6）。"""

    EQUIPMENT_OFFLINE = "EQUIPMENT_OFFLINE"
    ATTEMPT_ONLINE = "ATTEMPT_ONLINE"
    ONLINE_LOCAL = "ONLINE_LOCAL"
    ONLINE_REMOTE = "ONLINE_REMOTE"


class E79State(str, Enum):
    """E79 设备工艺状态。"""

    IDLE = "IDLE"
    EXECUTING = "EXECUTING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"
    STOPPED = "STOPPED"


class E10State(str, Enum):
    """E10 六大时间桶。OEE 的可用率/性能/良率口径都建立在这个划分上。"""

    PRODUCTIVE = "PRODUCTIVE"
    STANDBY = "STANDBY"
    ENGINEERING = "ENGINEERING"
    SCHEDULED_DOWNTIME = "SCHEDULED_DOWNTIME"
    UNSCHEDULED_DOWNTIME = "UNSCHEDULED_DOWNTIME"
    NON_SCHEDULED = "NON_SCHEDULED"


E10_DESCRIPTIONS: dict[E10State, str] = {
    E10State.PRODUCTIVE: "生产时间（Processing / 有效加工）",
    E10State.STANDBY: "待机时间（可生产但未排货）",
    E10State.ENGINEERING: "工程时间（实验、调机、量测）",
    E10State.SCHEDULED_DOWNTIME: "计划停机（PM、预防保养）",
    E10State.UNSCHEDULED_DOWNTIME: "非计划停机（故障、报警停线）",
    E10State.NON_SCHEDULED: "非排程时间（未排产、假日）",
}

#: E79 状态 → E10 时间桶（简化映射，产线上通常按站点策略细化）
E79_TO_E10: dict[E79State, E10State] = {
    E79State.IDLE: E10State.STANDBY,
    E79State.EXECUTING: E10State.PRODUCTIVE,
    E79State.PAUSED: E10State.STANDBY,
    E79State.COMPLETED: E10State.PRODUCTIVE,
    E79State.ABORTED: E10State.UNSCHEDULED_DOWNTIME,
    E79State.STOPPED: E10State.UNSCHEDULED_DOWNTIME,
}


# ---------------------------------------------------------------------- 变量定义
@dataclass(frozen=True)
class SvDef:
    svid: int
    name: str
    unit: str = ""
    fmt: str = "F4"
    desc: str = ""


SVID_DEFS: tuple[SvDef, ...] = (
    SvDef(1001, "SV:ChamberPressure", "mTorr", "F4", "腔体压力"),
    SvDef(1002, "SV:RFForwardPower", "W", "F4", "射频前向功率"),
    SvDef(1003, "SV:RFReflectedPower", "W", "F4", "射频反射功率（匹配网络健康度指标）"),
    SvDef(1004, "SV:ESCTemperature", "degC", "F4", "静电吸盘温度"),
    SvDef(1005, "SV:HeBacksidePressure", "Torr", "F4", "晶圆背面氦气压力（吸附与导热）"),
    SvDef(1006, "SV:GasFlow:Cl2", "sccm", "F4", "Cl2 流量"),
    SvDef(1007, "SV:GasFlow:BCl3", "sccm", "F4", "BCl3 流量"),
    SvDef(1008, "SV:GasFlow:Ar", "sccm", "F4", "Ar 流量"),
    SvDef(1009, "SV:ThrottleValvePosition", "%", "F4", "节流阀开度"),
    SvDef(1010, "SV:EndpointSignal", "-", "F4", "终点检测信号强度"),
    SvDef(1011, "SV:ParticleCount", "ea", "U4", "颗粒计数"),
    SvDef(1012, "SV:WafersProcessed", "ea", "U4", "累计加工片数"),
    SvDef(1013, "SV:PlasmaImpedance", "ohm", "F4", "等离子体阻抗"),
    SvDef(1014, "SV:RFHours", "h", "F4", "射频累计小时数"),
    SvDef(1015, "SV:StepElapsed", "s", "F4", "当前工艺步已执行时间"),
    SvDef(1101, "DV:ChamberID", "", "A", "腔体编号"),
    SvDef(1102, "DV:LotID", "", "A", "批次号"),
    SvDef(1103, "DV:WaferID", "", "A", "晶圆号"),
    SvDef(1104, "DV:RecipeID", "", "A", "配方号"),
    SvDef(1105, "DV:ControlState", "", "A", "GEM 控制状态"),
    SvDef(1106, "DV:ProcessState", "", "A", "E79 工艺状态"),
    SvDef(1107, "DV:E10State", "", "A", "E10 时间桶"),
    SvDef(1108, "DV:ProcessStep", "", "A", "当前工艺步"),
    SvDef(1109, "DV:ActiveAlarms", "", "A", "当前报警列表"),
    SvDef(1201, "EC:PressureSetpoint", "mTorr", "F4", "压力设定值"),
    SvDef(1202, "EC:RFPowerSetpoint", "W", "F4", "射频功率设定值"),
    SvDef(1203, "EC:TemperatureSetpoint", "degC", "F4", "温度设定值"),
    SvDef(1204, "EC:MainEtchTime", "s", "U4", "主刻蚀时间设定值"),
)

SVID_BY_ID: dict[int, SvDef] = {d.svid: d for d in SVID_DEFS}
SVID_BY_NAME: dict[str, SvDef] = {d.name: d for d in SVID_DEFS}


# ---------------------------------------------------------------------- 报警定义
@dataclass(frozen=True)
class AlidDef:
    alid: int
    name: str
    text: str
    severity: str  # CRITICAL / MAJOR / MINOR
    personal_safety: bool = False
    cause: str = ""
    action: str = ""


ALID_DEFS: tuple[AlidDef, ...] = (
    AlidDef(
        1001,
        "RF_REFLECTED_HIGH",
        "RF Reflected Power High",
        "CRITICAL",
        cause="匹配网络（Match Box）电容老化、腔体内壁积垢导致阻抗偏移",
        action="检查反射功率趋势与匹配网络调谐曲线；连续多片上升通常预示需 PM 或更换匹配网络电容",
    ),
    AlidDef(
        1002,
        "CHAMBER_PRESSURE_OOR",
        "Chamber Pressure Out Of Range",
        "MAJOR",
        cause="节流阀响应滞后、压力传感器漂移或气路堵塞",
        action="比对 EC:PressureSetpoint 与 SV:ChamberPressure 偏差，检查节流阀与压力计校准",
    ),
    AlidDef(
        1003,
        "HE_BACKSIDE_LEAK",
        "He Backside Leak",
        "CRITICAL",
        cause="静电吸盘（ESC）吸附不良或 He 管路泄漏，会导致晶圆翘曲与温度失控",
        action="立即停止加工并检查 ESC 吸附电流与 He 泄漏率，避免整批晶圆报废",
    ),
    AlidDef(
        1004,
        "ENDPOINT_NOT_DETECTED",
        "Endpoint Not Detected",
        "MAJOR",
        cause="终点检测光路污染、刻蚀速率漂移或配方时间不足",
        action="核对 SV:EndpointSignal 曲线与历史基线，清洁光窗并复测刻蚀速率",
    ),
    AlidDef(
        1005,
        "PARTICLE_EXCURSION",
        "Particle Excursion",
        "MINOR",
        cause="腔体内壁/喷淋头颗粒脱落",
        action="触发颗粒复检与腔体清洁（Clean Recipe），必要时做 wipe 测试",
    ),
    AlidDef(
        2001,
        "GAS_SUPPLY_LOW",
        "Gas Supply Pressure Low",
        "MAJOR",
        cause="厂务气源压力不足或气柜减压阀异常",
        action="通知厂务确认气源压力，检查气柜减压阀与钢瓶余量",
    ),
)

ALID_BY_ID: dict[int, AlidDef] = {d.alid: d for d in ALID_DEFS}


# ---------------------------------------------------------------------- 事件与报告
@dataclass(frozen=True)
class CeidDef:
    ceid: int
    name: str
    desc: str
    e79: E79State | None = None


CEID_DEFS: tuple[CeidDef, ...] = (
    CeidDef(1, "ControlStateChange", "控制状态变化（Offline/Online-Local/Online-Remote）"),
    CeidDef(2, "ProcessStateChange", "E79 工艺状态变化", None),
    CeidDef(10, "ProcessStart", "单片加工开始", E79State.EXECUTING),
    CeidDef(11, "ProcessEnd", "单片加工结束", E79State.IDLE),
    CeidDef(20, "AlarmSet", "报警触发"),
    CeidDef(21, "AlarmCleared", "报警解除"),
    CeidDef(30, "RecipeChanged", "配方切换"),
    CeidDef(40, "OperatorCommand", "操作员/上位机指令"),
)

CEID_BY_ID: dict[int, CeidDef] = {d.ceid: d for d in CEID_DEFS}

#: 推荐报告定义（RPTID → VID 列表）。真实产线由 host 通过 S2F33 下发，
#: 这里给出参考实现，host 侧可以直接复用。
RPTID_DEFS: dict[int, tuple[str, list[str]]] = {
    1000: ("ControlState", ["DV:ControlState"]),
    1001: ("ProcessState", ["DV:ProcessState", "DV:E10State"]),
    1010: ("WaferContext", ["DV:ChamberID", "DV:LotID", "DV:WaferID", "DV:RecipeID"]),
    1020: ("ChamberHealth", ["SV:RFReflectedPower", "SV:ChamberPressure", "SV:HeBacksidePressure", "SV:ESCTemperature"]),
    1030: ("AlarmDetail", ["DV:ActiveAlarms"]),
    1040: ("Throughput", ["SV:WafersProcessed", "SV:RFHours"]),
}

#: 默认事件 → 报告 的关联关系
DEFAULT_EVENT_LINKS: dict[int, list[int]] = {
    1: [1000],
    2: [1001],
    10: [1010],
    11: [1010, 1040],
    20: [1030],
    21: [1030],
}

#: 默认需要使能的事件
DEFAULT_ENABLED_EVENTS: list[int] = [1, 2, 10, 11, 20, 21]

#: 默认 E30 Trace 采样变量
DEFAULT_TRACE_SVIDS: list[int] = [1003, 1001, 1005, 1010, 1002]
