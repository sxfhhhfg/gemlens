"""虚拟机台的工艺物理模型（等离子刻蚀腔体）。

刻意做成**纯同步、可单测**的模型：不依赖 asyncio、不依赖 socket，输入
``dt`` 输出事件流。这样既能在单测里精确验证"反射功率超限多久后报警"，
也能被 GEM 层以任意节奏驱动。

数值只求量级合理、趋势可解释（真实机台参数属工艺机密，不可能开源），
重点是让报警、漂移、断流这些现象**物理上讲得通**——否则分析结论没有意义。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from .model import E79State

__all__ = ["ChamberEvent", "ChamberModel"]


@dataclass
class ChamberEvent:
    """模型事件。GEM 层据此决定要上报什么。"""

    kind: str  # step / state / alarm_set / alarm_clear / wafer_done
    alid: int | None = None
    step: str | None = None
    state: E79State | None = None
    detail: str = ""


class ChamberModel:
    """单片流程：PUMP → STABILIZE → IGNITE → MAIN_ETCH → OVER_ETCH → VENT。"""

    STEPS: tuple[tuple[str, float], ...] = (
        ("PUMP", 3.0),
        ("STABILIZE", 2.0),
        ("IGNITE", 1.5),
        ("MAIN_ETCH", 6.0),
        ("OVER_ETCH", 2.0),
        ("VENT", 2.0),
    )

    PRESSURE_SP = 12.0
    RF_SP = 800.0
    TEMP_SP = 60.0
    HE_SP = 8.0
    GAS_SP = {"SV:GasFlow:Cl2": 120.0, "SV:GasFlow:BCl3": 60.0, "SV:GasFlow:Ar": 80.0}

    #: 反射功率报警阈值（W）
    RF_REFLECTED_ALARM = 50.0
    #: 压力偏离报警比例
    PRESSURE_TOLERANCE = 0.15
    #: 终点信号判定阈值
    ENDPOINT_THRESHOLD = 0.6

    def __init__(
        self,
        *,
        seed: int = 7,
        rf_reflected_drift: float = 0.0,
        rf_reflected_base: float = 6.0,
        he_leak: bool = False,
        endpoint_fail: bool = False,
        particle_spike: bool = False,
        pressure_bias: float = 0.0,
        gas_supply_low: bool = False,
        chatter: bool = False,
        chamber_id: str = "PM1-ETCH",
        recipe_id: str = "ETCH-OD-014",
    ) -> None:
        self.rng = random.Random(seed)
        self.chamber_id = chamber_id
        self.recipe_id = recipe_id
        self.rf_reflected_drift = rf_reflected_drift
        self.rf_reflected_base = rf_reflected_base
        self.he_leak = he_leak
        self.endpoint_fail = endpoint_fail
        self.particle_spike = particle_spike
        self.pressure_bias = pressure_bias
        self.gas_supply_low = gas_supply_low
        #: 让反射功率在报警阈值附近周期性震荡，用于复现"报警抖动"
        self.chatter = chatter

        self.t = 0.0
        self.state = E79State.IDLE
        self.step: str | None = None
        self.step_index = -1
        self.step_elapsed = 0.0
        self.lot_id = "LOT-DEMO-0001"
        self.wafer_id = "W-000"
        self.wafer_count = 0
        self.recipe_switch_pending = False

        self.alarms: dict[int, float] = {}
        self._on_time: dict[int, float] = {}
        self._off_time: dict[int, float] = {}

        self.values: dict[str, float] = {
            "SV:ChamberPressure": 760.0,
            "SV:RFForwardPower": 0.0,
            "SV:RFReflectedPower": 0.0,
            "SV:ESCTemperature": 22.0,
            "SV:HeBacksidePressure": 0.0,
            "SV:GasFlow:Cl2": 0.0,
            "SV:GasFlow:BCl3": 0.0,
            "SV:GasFlow:Ar": 0.0,
            "SV:ThrottleValvePosition": 85.0,
            "SV:EndpointSignal": 0.0,
            "SV:ParticleCount": 12.0,
            "SV:WafersProcessed": 0.0,
            "SV:PlasmaImpedance": 0.0,
            "SV:RFHours": 118.4,
            "SV:StepElapsed": 0.0,
        }
        self._rf_offset = 0.0

    # ------------------------------------------------------------------ 控制
    @property
    def busy(self) -> bool:
        return self.state is E79State.EXECUTING

    def start_cycle(self, wafer_id: str | None = None) -> list[ChamberEvent]:
        if self.busy:
            return []
        self.wafer_count += 1
        self.wafer_id = wafer_id or f"W-{self.wafer_count:03d}"
        self._rf_offset = self.rf_reflected_base + self.rf_reflected_drift * (self.wafer_count - 1)
        self.state = E79State.EXECUTING
        self.step_index = 0
        self.step, _ = self.STEPS[0]
        self.step_elapsed = 0.0
        self.values["SV:StepElapsed"] = 0.0
        self.values["SV:EndpointSignal"] = 0.0
        self._reset_latched_alarms()
        events = [ChamberEvent("state", state=E79State.EXECUTING), ChamberEvent("step", step=self.step)]
        return events

    def abort_cycle(self) -> list[ChamberEvent]:
        if not self.busy:
            return []
        self.state = E79State.ABORTED
        self.step = None
        return [ChamberEvent("state", state=E79State.ABORTED, detail="加工中止")]

    def _reset_latched_alarms(self) -> None:
        for alid in (1004,):
            self.alarms.pop(alid, None)
            self._on_time[alid] = 0.0
            self._off_time[alid] = 0.0

    # ------------------------------------------------------------------ 推进
    def tick(self, dt: float) -> list[ChamberEvent]:
        self.t += dt
        events: list[ChamberEvent] = []
        if self.state is E79State.EXECUTING:
            self._advance_step(dt, events)
        self._update_values(dt)
        self._evaluate_alarms(dt, events)
        return events

    def _advance_step(self, dt: float, events: list[ChamberEvent]) -> None:
        self.step_elapsed += dt
        duration = self.STEPS[self.step_index][1]
        if self.step_elapsed < duration:
            return
        # 步结束
        if self.step == "MAIN_ETCH" and self.values["SV:EndpointSignal"] < self.ENDPOINT_THRESHOLD:
            if 1004 not in self.alarms:
                self.alarms[1004] = self.t
                events.append(ChamberEvent("alarm_set", alid=1004, detail="主刻蚀结束未检测到终点"))
        self.step_index += 1
        if self.step_index >= len(self.STEPS):
            self.step = None
            self.values["SV:RFForwardPower"] = 0.0
            self.values["SV:RFReflectedPower"] = 0.0
            self.values["SV:WafersProcessed"] = float(self.wafer_count)
            self.values["SV:RFHours"] += self._total_etch_hours()
            # E79 的 COMPLETED 是瞬态，直接落到 IDLE；否则事件快照与状态会错位，
            # 现场看到的"事件里的状态和实际状态不一致"多半就是这么来的。
            self.state = E79State.IDLE
            events.append(ChamberEvent("state", state=E79State.IDLE))
            events.append(ChamberEvent("wafer_done", detail=self.wafer_id))
            return
        self.step, _ = self.STEPS[self.step_index]
        self.step_elapsed = 0.0
        self.values["SV:EndpointSignal"] = 0.0 if self.step != "OVER_ETCH" else self.values["SV:EndpointSignal"]
        events.append(ChamberEvent("step", step=self.step))

    def _total_etch_hours(self) -> float:
        return 16.5 / 3600.0

    # ------------------------------------------------------------------ 数值
    def _update_values(self, dt: float) -> None:
        step = self.step
        noise = self.rng.gauss
        v = self.values

        if step is None:
            targets = {
                "SV:ChamberPressure": 760.0,
                "SV:RFForwardPower": 0.0,
                "SV:RFReflectedPower": 0.0,
                "SV:ESCTemperature": 22.0,
                "SV:HeBacksidePressure": 0.0,
                "SV:GasFlow:Cl2": 0.0,
                "SV:GasFlow:BCl3": 0.0,
                "SV:GasFlow:Ar": 0.0,
                "SV:ThrottleValvePosition": 85.0,
                "SV:PlasmaImpedance": 0.0,
            }
            rates = {name: 0.35 for name in targets}
        elif step == "PUMP":
            targets = {
                "SV:ChamberPressure": 6.0,
                "SV:RFForwardPower": 0.0,
                "SV:RFReflectedPower": 0.0,
                "SV:ESCTemperature": 55.0,
                "SV:HeBacksidePressure": 2.0,
                "SV:GasFlow:Cl2": 0.0,
                "SV:GasFlow:BCl3": 0.0,
                "SV:GasFlow:Ar": 0.0,
                "SV:ThrottleValvePosition": 22.0,
                "SV:PlasmaImpedance": 0.0,
            }
            rates = {"SV:ChamberPressure": 2.4, "SV:ThrottleValvePosition": 1.2}
        elif step == "STABILIZE":
            targets = {
                "SV:ChamberPressure": self.PRESSURE_SP + self.pressure_bias,
                "SV:RFForwardPower": 0.0,
                "SV:RFReflectedPower": 0.0,
                "SV:ESCTemperature": self.TEMP_SP,
                "SV:HeBacksidePressure": 1.5 if self.he_leak else self.HE_SP,
                "SV:ThrottleValvePosition": 38.0,
                "SV:PlasmaImpedance": 0.0,
                **self._gas_targets(),
            }
            rates = {"SV:ChamberPressure": 1.6}
        elif step in ("IGNITE", "MAIN_ETCH", "OVER_ETCH"):
            rf = self.RF_SP
            reflected = self._rf_offset + 0.8 * math.sin(self.t * 2.1)
            if self.chatter:
                # 慢周期大幅摆动：跨越 RF_REFLECTED_ALARM 阈值，触发 → 解除 → 再触发
                reflected += 14.0 * math.sin(self.t * 1.25)
            targets = {
                "SV:ChamberPressure": self.PRESSURE_SP + self.pressure_bias,
                "SV:RFForwardPower": rf,
                "SV:RFReflectedPower": max(0.0, reflected),
                "SV:ESCTemperature": self.TEMP_SP,
                "SV:HeBacksidePressure": 1.5 if self.he_leak else self.HE_SP,
                "SV:ThrottleValvePosition": 34.0,
                "SV:PlasmaImpedance": 42.0 + reflected * 0.35,
                **self._gas_targets(),
            }
            rates = {"SV:RFForwardPower": 2.2, "SV:RFReflectedPower": 1.8}
        else:  # VENT
            targets = {
                "SV:ChamberPressure": 760.0,
                "SV:RFForwardPower": 0.0,
                "SV:RFReflectedPower": 0.0,
                "SV:ESCTemperature": 45.0,
                "SV:HeBacksidePressure": 0.0,
                "SV:ThrottleValvePosition": 90.0,
                "SV:PlasmaImpedance": 0.0,
                **{name: 0.0 for name in self.GAS_SP},
            }
            rates = {"SV:ChamberPressure": 1.8}

        for name, target in targets.items():
            rate = rates.get(name, 4.0)
            v[name] += (target - v[name]) * min(1.0, rate * dt)
            sigma = 0.0
            if name == "SV:ChamberPressure":
                sigma = 0.12
            elif name == "SV:RFReflectedPower":
                sigma = 0.9
            elif name in self.GAS_SP:
                sigma = 1.2
            elif name == "SV:ESCTemperature":
                sigma = 0.08
            elif name == "SV:HeBacksidePressure":
                sigma = 0.14
            if sigma:
                v[name] += noise(0.0, sigma)

        # 终点信号：主刻蚀期间线性上升，OVER_ETCH 置满
        if step == "MAIN_ETCH":
            duration = dict(self.STEPS)["MAIN_ETCH"]
            progress = min(1.0, self.step_elapsed / duration)
            peak = 0.45 if self.endpoint_fail else 0.92
            v["SV:EndpointSignal"] = 0.03 + peak * progress
        elif step == "OVER_ETCH":
            v["SV:EndpointSignal"] = max(v["SV:EndpointSignal"], 0.97)

        # 物理量不允许为负：噪声叠加后要夹回非负区间，否则 Trace 里会出现
        # "反射功率 -0.5W" 这种一眼假的数据
        for name in (
            "SV:RFReflectedPower",
            "SV:RFForwardPower",
            "SV:ChamberPressure",
            "SV:HeBacksidePressure",
            "SV:GasFlow:Cl2",
            "SV:GasFlow:BCl3",
            "SV:GasFlow:Ar",
            "SV:ThrottleValvePosition",
            "SV:PlasmaImpedance",
        ):
            if v[name] < 0.0:
                v[name] = 0.0

        # 颗粒：基线抖动 + 偶发尖峰
        base = 30.0 if self.particle_spike and step in ("IGNITE", "MAIN_ETCH") else 12.0
        v["SV:ParticleCount"] = max(0.0, v["SV:ParticleCount"] + (base - v["SV:ParticleCount"]) * min(1.0, 0.5 * dt) + noise(0.0, 1.1))
        v["SV:StepElapsed"] = round(self.step_elapsed, 3)

    def _gas_targets(self) -> dict[str, float]:
        scale = 0.62 if self.gas_supply_low else 1.0
        return {name: sp * scale for name, sp in self.GAS_SP.items()}

    # ------------------------------------------------------------------ 报警
    def _evaluate_alarms(self, dt: float, events: list[ChamberEvent]) -> None:
        v = self.values
        etch_like = self.step in ("IGNITE", "MAIN_ETCH", "OVER_ETCH")

        self._condition(events, 1001, v["SV:RFReflectedPower"] > self.RF_REFLECTED_ALARM, dt, 0.5, 1.2)
        pressure_oor = etch_like and abs(v["SV:ChamberPressure"] - self.PRESSURE_SP) / self.PRESSURE_SP > self.PRESSURE_TOLERANCE
        self._condition(events, 1002, pressure_oor, dt, 0.6, 1.0)
        self._condition(events, 1003, v["SV:HeBacksidePressure"] < 3.0 and etch_like, dt, 0.5, 1.5)
        self._condition(events, 1005, v["SV:ParticleCount"] > 30.0, dt, 0.8, 1.5)
        gas_low = self.gas_supply_low and self.step in ("STABILIZE", "IGNITE", "MAIN_ETCH", "OVER_ETCH")
        self._condition(events, 2001, gas_low, dt, 0.8, 1.2)

    def _condition(
        self,
        events: list[ChamberEvent],
        alid: int,
        condition: bool,
        dt: float,
        hold_on: float,
        hold_off: float,
    ) -> None:
        if condition:
            self._on_time[alid] = self._on_time.get(alid, 0.0) + dt
            self._off_time[alid] = 0.0
        else:
            self._off_time[alid] = self._off_time.get(alid, 0.0) + dt
            self._on_time[alid] = 0.0
        if alid not in self.alarms and self._on_time.get(alid, 0.0) >= hold_on:
            self.alarms[alid] = self.t
            events.append(ChamberEvent("alarm_set", alid=alid))
        elif alid in self.alarms and self._off_time.get(alid, 0.0) >= hold_off:
            self.alarms.pop(alid, None)
            events.append(ChamberEvent("alarm_clear", alid=alid))

    # ------------------------------------------------------------------ 查询
    def device_values(self) -> dict[str, object]:
        """DV（数据变量）快照。"""
        return {
            "DV:ChamberID": self.chamber_id,
            "DV:LotID": self.lot_id,
            "DV:WaferID": self.wafer_id,
            "DV:RecipeID": self.recipe_id,
            "DV:ProcessState": self.state.value,
            "DV:ProcessStep": self.step or "NONE",
            "DV:ActiveAlarms": ",".join(str(a) for a in sorted(self.alarms)) or "NONE",
        }
