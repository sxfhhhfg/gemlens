"""可复现的取证剧本（scenario）。

一个剧本 = 一套机台参数 + 一段链路故障 + 一段 Host 操作，跑完得到一份 capture。

剧本自带 ``expected``（期望检出）清单，``gemlens selftest`` 用它计算检出率。
这是本工具"能自证有效"的地方：报告里的异常不是写死的结论，而是从报文里算出来
的；而"答案"独立存在于剧本里，两者不共享代码路径。
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from ..capture import Recorder
from ..hsms import Fault, LinkShim, SecsTimeout, Timers
from .chamber import ChamberModel
from .equipment import VirtualEquipment
from .host import GemHost
from .model import (
    DEFAULT_ENABLED_EVENTS,
    DEFAULT_EVENT_LINKS,
    DEFAULT_TRACE_SVIDS,
    RPTID_DEFS,
)

__all__ = ["SCENARIOS", "Scenario", "list_scenarios", "run_scenario", "run_scenario_async"]

#: 演示用定时器：真实产线用 SEMI 推荐值（T3=45s），演示压缩到秒级
DEMO_TIMERS = Timers(t3=1.2, t5=0.3, t6=1.0, t7=10.0, t8=3.0)

ScenarioBody = Callable[[GemHost, VirtualEquipment, LinkShim], Awaitable[None]]


@dataclass
class Scenario:
    key: str
    title: str
    summary: str
    expected: tuple[str, ...]
    body: ScenarioBody
    model_factory: Callable[[], ChamberModel] = ChamberModel
    faults: tuple[Fault, ...] = ()
    seed: int = 7
    time_scale: float = 6.0
    timers: Timers = field(default_factory=lambda: Timers(**DEMO_TIMERS.as_dict()))


# ---------------------------------------------------------------------- 公共步骤
async def bootstrap(
    host: GemHost,
    *,
    define: bool = True,
    link: bool = True,
    enable: bool = True,
    trace: bool = True,
    dspers: str = "000001",
    establish: bool = True,
) -> None:
    """按 GEM 的正确顺序把通讯建起来。少做任何一步都能在报告里看出后果。"""
    if establish:
        await host.establish_communications()
    # 先配置再上线：这样 Online 的状态变化事件（CEID 1）才能被 Host 看到。
    # 现场顺序搞反了，就会出现"机台明明 online，host 状态面板还停在 Offline"。
    if define:
        await host.define_reports({rptid: vids for rptid, (_name, vids) in RPTID_DEFS.items()})
    if link:
        await host.link_events(DEFAULT_EVENT_LINKS)
    if enable:
        await host.enable_events(list(DEFAULT_ENABLED_EVENTS))
    await host.online()
    if trace:
        await host.start_trace(1, list(DEFAULT_TRACE_SVIDS), dspers=dspers)


async def run_wafers(
    host: GemHost,
    equipment: VirtualEquipment,
    count: int,
    *,
    poll: bool = True,
    timeout: float = 30.0,
) -> None:
    for index in range(count):
        hcack = await host.command("START", {"WAFERID": f"W-{index + 1:03d}", "LOTID": "LOT-DEMO-0001"})
        if hcack != 0:
            raise RuntimeError(f"START 被拒绝，HCACK={hcack}")
        deadline = time.monotonic() + timeout
        while equipment.model.busy:
            if time.monotonic() > deadline:
                raise TimeoutError("等待加工结束超时")
            if poll:
                await host.read_sv(["SV:RFReflectedPower", "SV:ChamberPressure", "SV:ESCTemperature"])
            await asyncio.sleep(0.45)
        await asyncio.sleep(0.15)


# ---------------------------------------------------------------------- 剧本实现
async def _baseline(host: GemHost, equipment: VirtualEquipment, shim: LinkShim) -> None:
    await bootstrap(host)
    await run_wafers(host, equipment, 2)
    await host.read_sv(["SV:RFReflectedPower"])
    await host.list_alarms()


async def _rf_drift(host: GemHost, equipment: VirtualEquipment, shim: LinkShim) -> None:
    await bootstrap(host, dspers="000001")
    await run_wafers(host, equipment, 3)


async def _t3_timeout(host: GemHost, equipment: VirtualEquipment, shim: LinkShim) -> None:
    # 不启用 Trace，避免 Trace 断流与 T3 超时混在一起，保证每个剧本只验证一条规则
    await bootstrap(host, trace=False)
    await run_wafers(host, equipment, 1)
    shim.activate(Fault("drop", "E2H", duration=6.0, note="交换机端口丢弃 E2H 帧"))
    for _ in range(3):
        try:
            await host.read_sv(["SV:RFReflectedPower", "SV:ChamberPressure"])
        except SecsTimeout:
            pass
        await asyncio.sleep(0.25)


async def _trace_gap(host: GemHost, equipment: VirtualEquipment, shim: LinkShim) -> None:
    await bootstrap(host, dspers="000001")
    await run_wafers(host, equipment, 1)
    # 50% 概率丢 E2H：Trace 采样序列号会出现跳变（SMPLN 不连续）
    shim.activate(Fault("drop", "E2H", duration=4.5, probability=0.5, note="链路随机丢帧"))
    await asyncio.sleep(4.5)


async def _link_flap(host: GemHost, equipment: VirtualEquipment, shim: LinkShim) -> None:
    await bootstrap(host, trace=False)
    await run_wafers(host, equipment, 1)
    shim.activate(Fault("reset", "BOTH", duration=30.0, note="网线闪断/交换机重启"))
    await asyncio.sleep(0.2)
    for _ in range(4):
        try:
            await host.read_sv(["SV:ChamberPressure"])
        except (SecsTimeout, ConnectionError):
            pass
        await asyncio.sleep(0.6)


async def _config_miss(host: GemHost, equipment: VirtualEquipment, shim: LinkShim) -> None:
    # 典型现场失误：使能了事件，但忘了用 S2F35 把事件关联到报告
    await bootstrap(host, link=False, trace=False)
    await run_wafers(host, equipment, 1)
    await host.request_event(10)
    await asyncio.sleep(0.5)


async def _alarm_storm(host: GemHost, equipment: VirtualEquipment, shim: LinkShim) -> None:
    await bootstrap(host, trace=False)
    await run_wafers(host, equipment, 2)
    await host.list_alarms()


async def _alarm_chatter(host: GemHost, equipment: VirtualEquipment, shim: LinkShim) -> None:
    await bootstrap(host, trace=False)
    await run_wafers(host, equipment, 2)
    await host.list_alarms()


async def _state_silent(host: GemHost, equipment: VirtualEquipment, shim: LinkShim) -> None:
    # 机台实现了 S1F17/S1F18，却忘记在状态切换后上报 CEID 1
    equipment.suppress_events.add(1)
    await bootstrap(host, trace=False)
    await run_wafers(host, equipment, 1)
    await asyncio.sleep(0.3)


# ---------------------------------------------------------------------- 注册表
def _model(**kwargs: Any) -> Callable[[], ChamberModel]:
    return lambda: ChamberModel(**kwargs)


SCENARIOS: dict[str, Scenario] = {
    "baseline": Scenario(
        key="baseline",
        title="健康基线",
        summary="链路正常、工艺正常、GEM 配置完整。用于验证工具不会误报，也是所有对比的参照。",
        expected=(),
        body=_baseline,
        model_factory=_model(),
    ),
    "rf-drift": Scenario(
        key="rf-drift",
        title="射频匹配网络慢漂移",
        summary="每片反射功率抬升，最终越过报警阈值。Trace 曲线在报警前已呈单调上升，"
        "工具应把报警与漂移关联起来，而不是只报一个 ALID。",
        expected=("E5-ALARM-PRECEDED-BY-DRIFT",),
        body=_rf_drift,
        model_factory=_model(rf_reflected_drift=26.0),
    ),
    "t3-timeout": Scenario(
        key="t3-timeout",
        title="链路丢包导致 T3 超时",
        summary="注入 50% 以上的 E2H 丢包，Host 的 S1F3 请求得不到回复。工具应把"
        "\"没有回复\"变成可定位的事务级证据（谁发的、什么时候、多久没回）。",
        expected=("HSMS-T3-TIMEOUT",),
        body=_t3_timeout,
        model_factory=_model(),
    ),
    "trace-gap": Scenario(
        key="trace-gap",
        title="E30 Trace 断流",
        summary="随机丢帧导致采样序列号跳变。SPC 数据缺口本身不会报错，"
        "只会让后续良率分析失真——这是最隐蔽也最贵的一类通讯问题。",
        expected=("E30-TRACE-GAP",),
        body=_trace_gap,
        model_factory=_model(),
    ),
    "link-flap": Scenario(
        key="link-flap",
        title="链路闪断后未重建通讯",
        summary="TCP 被强制断开，Host 自动重连并重新 Select，但没有重新 S1F13 建立通讯。"
        "机台侧仍认为自己在线，状态视图与事实不一致；同时断链瞬间的事务随旧连接一起丢失。",
        expected=("HSMS-TXN-LOST-ON-DISCONNECT", "GEM-RECONNECT-NO-COMMS"),
        body=_link_flap,
        model_factory=_model(),
    ),
    "config-miss": Scenario(
        key="config-miss",
        title="事件使能但未关联报告",
        summary="Host 使能了 ProcessStart 事件，却漏做 S2F35 关联。机台永远不上报，"
        "Host 侧看起来\"机台不发事件\"——实际是配置缺失。",
        expected=("GEM-EVENT-LINK-MISSING", "GEM-EVENT-POLL-EMPTY"),
        body=_config_miss,
        model_factory=_model(),
    ),
    "alarm-storm": Scenario(
        key="alarm-storm",
        title="报警风暴",
        summary="He 泄漏叠加颗粒与气源异常，短时间连续报警。操作员会直接静音，"
        "真正致命的报警被淹没——工具应给出风暴窗口与重复报警统计。",
        expected=("E5-ALARM-FLOOD",),
        body=_alarm_storm,
        model_factory=_model(he_leak=True, particle_spike=True, gas_supply_low=True),
    ),
    "alarm-chatter": Scenario(
        key="alarm-chatter",
        title="报警抖动",
        summary="反射功率在阈值附近周期摆动，同一 ALID 反复 SET/CLEAR。"
        "这比\"报警多\"更危险：操作员会把这个 ALID 直接当噪声忽略。",
        expected=("E5-ALARM-CHATTER", "E5-ALARM-FLOOD"),
        body=_alarm_chatter,
        model_factory=_model(rf_reflected_base=47.0, chatter=True),
    ),
    "state-silent": Scenario(
        key="state-silent",
        title="控制状态不上报",
        summary="机台能接受上线请求（ONLACK=0），却从不上报 ControlStateChange。"
        "Host 的状态面板只能靠自己猜，命令发出去了也不知道机台是否真的切到 Remote。",
        expected=("GEM-CONTROL-STATE-UNREPORTED",),
        body=_state_silent,
        model_factory=_model(),
    ),
}


def list_scenarios() -> list[dict[str, Any]]:
    return [
        {
            "key": scenario.key,
            "title": scenario.title,
            "summary": scenario.summary,
            "expected": list(scenario.expected),
        }
        for scenario in SCENARIOS.values()
    ]


async def run_scenario_async(scenario: Scenario, *, logger: Any | None = None) -> Recorder:
    recorder = Recorder(
        {
            "scenario": scenario.key,
            "title": scenario.title,
            "device_id": 1,
            "timers": scenario.timers.as_dict(),
            "time_scale": scenario.time_scale,
        }
    )
    equipment = VirtualEquipment(
        model=scenario.model_factory(),
        timers=scenario.timers,
        device_id=1,
        logger=logger,
        time_scale=scenario.time_scale,
    )
    await equipment.start()
    shim = LinkShim(
        "127.0.0.1",
        equipment.port,
        faults=list(scenario.faults),
        recorder=recorder,
        logger=logger,
        seed=scenario.seed,
    )
    port = await shim.start()
    host = GemHost(
        "127.0.0.1",
        port,
        timers=scenario.timers,
        recorder=recorder,
        logger=logger,
        max_connect_attempts=60,
    )
    try:
        await host.connect()
        await scenario.body(host, equipment, shim)
        await asyncio.sleep(0.4)
    finally:
        await host.close()
        await shim.close()
        await equipment.stop()
    recorder.meta["duration_s"] = recorder.duration_s
    recorder.meta["frame_count"] = len(recorder.frames)
    recorder.meta["fault_count"] = len(recorder.faults)
    return recorder


def run_scenario(key: str, *, logger: Any | None = None) -> Recorder:
    if key not in SCENARIOS:
        raise KeyError(f"未知剧本 {key}，可选：{', '.join(SCENARIOS)}")
    return asyncio.run(run_scenario_async(SCENARIOS[key], logger=logger))
