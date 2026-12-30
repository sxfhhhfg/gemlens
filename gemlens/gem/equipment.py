"""虚拟机台：把工艺模型包装成一个符合 GEM（E30）行为约定的 HSMS 被动端。

实现的 GEM 子集都是"取证要用到"的部分，而不是贪多：

* 通讯建立：S1F13/S1F14、S1F17/S1F18、S1F15/S1F16、S2F17/S2F18
* 变量读取：S1F3/S1F4、S1F11/S1F12、S2F13/S2F14
* 事件与报告：S2F33/S2F34、S2F35/S2F36、S2F37/S2F38、S6F11/S6F12、S6F15/S6F16、S6F19/S6F20
* 报警：S5F1/S5F2、S5F3/S5F4、S5F5/S5F6、S5F7/S5F8
* E30 Trace：S2F23/S2F24、S6F1/S6F2
* 远程命令：S2F41/S2F42

刻意**不实现**的部分（README 里也写明）：E40/E94 作业管理、E87/E90 载具与
基板追踪、E37 Block Transfer。它们在真实产线里由 MES 侧承担，与本文要解决的
"通讯取证"问题正交。
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from ..capture import Recorder
from ..hsms import HsmsSession, Timers
from ..secs import A, B, BOOLEAN, F4, Item, L, SecsMessage, U4
from .chamber import ChamberEvent, ChamberModel
from .model import (
    ALID_BY_ID,
    ALID_DEFS,
    CEID_BY_ID,
    E79_TO_E10,
    E79State,
    ControlState,
    SVID_BY_ID,
    SVID_BY_NAME,
    SVID_DEFS,
)

__all__ = ["TracePlan", "VirtualEquipment", "stime"]


def stime(moment: datetime | None = None) -> str:
    """E5/E30 时间戳格式：YYYYMMDDhhmmsscc（16 位）。"""
    moment = moment or datetime.now()
    return moment.strftime("%Y%m%d%H%M%S") + f"{moment.microsecond // 10000:02d}"


@dataclass
class TracePlan:
    trid: int
    dspers: float
    totsmp: int
    repgsz: int
    svids: list[int]
    next_due: float
    sample: int = 0


class VirtualEquipment:
    """一台"听得懂 GEM"的虚拟刻蚀机台。"""

    MDLN = "GEMLENS-VIRTUAL-ETCH"
    SOFTREV = "1.0.0"

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        device_id: int = 1,
        timers: Timers | None = None,
        model: ChamberModel | None = None,
        recorder: Recorder | None = None,
        logger: Any | None = None,
        tick: float = 0.12,
        time_scale: float = 4.0,
    ) -> None:
        self.model = model or ChamberModel()
        self.device_id = device_id
        self.logger = logger
        self.tick = tick
        self.time_scale = time_scale
        self.control_state = ControlState.EQUIPMENT_OFFLINE
        self.session = HsmsSession(
            "passive",
            host,
            port,
            device_id=device_id,
            name="equipment",
            timers=timers,
            recorder=recorder,
            primary_handler=self._handle_primary,
            logger=logger,
        )
        # GEM 配置：默认全空，必须由 host 通过 S2F33/S2F35/S2F37 建立
        self.reports: dict[int, list[str]] = {}
        self.event_links: dict[int, list[int]] = {}
        self.enabled_events: set[int] = set()
        #: 演示用：让机台"忘记"上报某些事件（复现状态事件缺失的现场缺陷）
        self.suppress_events: set[int] = set()
        self.alarm_enabled: set[int] = {d.alid for d in ALID_DEFS}
        self.trace: TracePlan | None = None
        self.ec: dict[str, float] = {
            "EC:PressureSetpoint": ChamberModel.PRESSURE_SP,
            "EC:RFPowerSetpoint": ChamberModel.RF_SP,
            "EC:TemperatureSetpoint": ChamberModel.TEMP_SP,
            "EC:MainEtchTime": 6.0,
        }
        self.command_log: list[tuple[str, dict[str, str]]] = []
        self._stop = False
        self._tasks: list[asyncio.Task[Any]] = []
        self._handlers: dict[tuple[int, int], Callable[[SecsMessage], SecsMessage]] = {
            (1, 1): self._s1f1,
            (1, 3): self._s1f3,
            (1, 11): self._s1f11,
            (1, 13): self._s1f13,
            (1, 15): self._s1f15,
            (1, 17): self._s1f17,
            (2, 13): self._s2f13,
            (2, 17): self._s2f17,
            (2, 23): self._s2f23,
            (2, 31): self._s2f31,
            (2, 33): self._s2f33,
            (2, 35): self._s2f35,
            (2, 37): self._s2f37,
            (2, 41): self._s2f41,
            (5, 3): self._s5f3,
            (5, 5): self._s5f5,
            (5, 7): self._s5f7,
            (6, 15): self._s6f15,
            (6, 19): self._s6f19,
        }

    # ------------------------------------------------------------------ 生命周期
    async def start(self) -> None:
        await self.session.start()
        self._stop = False
        self._tasks = [
            asyncio.ensure_future(self._tick_loop()),
            asyncio.ensure_future(self._trace_loop()),
        ]

    async def stop(self) -> None:
        self._stop = True
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tasks = []
        await self.session.close()

    @property
    def port(self) -> int:
        return self.session.bound_port

    @property
    def online(self) -> bool:
        return self.control_state in (ControlState.ONLINE_LOCAL, ControlState.ONLINE_REMOTE)

    # ------------------------------------------------------------------ 后台循环
    async def _tick_loop(self) -> None:
        last = time.monotonic()
        while not self._stop:
            await asyncio.sleep(self.tick)
            now = time.monotonic()
            dt = (now - last) * self.time_scale
            last = now
            for event in self.model.tick(dt):
                try:
                    await self._on_model_event(event)
                except ConnectionError:
                    pass  # 链路断开时继续推进物理模型，恢复后照常上报
                except Exception as exc:  # noqa: BLE001 - 后台循环不能因单次异常退出
                    self._log(f"事件处理异常: {exc!r}")

    async def _trace_loop(self) -> None:
        while not self._stop:
            await asyncio.sleep(0.03)
            plan = self.trace
            if plan is None or not self.online:
                continue
            now = time.monotonic()
            if now < plan.next_due:
                continue
            plan.next_due = max(plan.next_due + plan.dspers, now)
            if plan.totsmp and plan.sample >= plan.totsmp:
                self.trace = None
                continue
            try:
                await self._send_trace_sample(plan)
            except ConnectionError:
                pass
            except Exception as exc:  # noqa: BLE001
                self._log(f"Trace 上报异常: {exc!r}")

    async def _on_model_event(self, event: ChamberEvent) -> None:
        if event.kind == "state" and event.state is not None:
            await self.send_event(2)
        elif event.kind == "alarm_set" and event.alid is not None:
            await self._alarm_report(event.alid, set_=True)
        elif event.kind == "alarm_clear" and event.alid is not None:
            await self._alarm_report(event.alid, set_=False)
        elif event.kind == "wafer_done":
            await self.send_event(11)

    # ------------------------------------------------------------------ 事件上报
    async def send_event(self, ceid: int) -> None:
        if ceid in self.suppress_events:
            return
        if not self.online or ceid not in self.enabled_events:
            return
        rptids = self.event_links.get(ceid, [])
        reports = L(
            [
                L(U4(rptid), L([self._vid_item(vid) for vid in self.reports.get(rptid, [])]))
                for rptid in rptids
            ]
        )
        body = L(U4(0), U4(ceid), reports)
        await self._emit(SecsMessage(6, 11, body=body))

    async def _alarm_report(self, alid: int, *, set_: bool) -> None:
        if not self.online:
            return
        definition = ALID_BY_ID.get(alid)
        text = definition.text if definition else f"ALID {alid}"
        if alid in self.alarm_enabled:
            alcd = 0x80 | (0x40 if definition and definition.personal_safety else 0)
            body = L(B([alcd if set_ else 0x00]), U4(alid), A(text))
            await self._emit(SecsMessage(5, 1, body=body))
        await self.send_event(20 if set_ else 21)

    async def _send_trace_sample(self, plan: TracePlan) -> None:
        next_sample = plan.sample + 1
        groups = []
        for svid in plan.svids:
            definition = SVID_BY_ID.get(svid)
            name = definition.name if definition else f"SVID:{svid}"
            groups.append(L(A(name), self._vid_item(name)))
        body = L(U4(0), U4(plan.trid), U4(next_sample), A(stime()), *groups)
        await self._emit(SecsMessage(6, 1, body=body))
        plan.sample = next_sample

    async def _emit(self, message: SecsMessage) -> None:
        """发包统一入口：不在线或链路断开时静默丢弃，不打断后台循环。"""
        if not self.online:
            return
        await self.session.send(message)

    # ------------------------------------------------------------------ 变量取值
    def _dv_snapshot(self) -> dict[str, Any]:
        values = self.model.device_values()
        values["DV:ControlState"] = self.control_state.value
        values["DV:E10State"] = E79_TO_E10[self.model.state].value
        return values

    def _vid_item(self, name: str) -> Item:
        if name.startswith("DV:"):
            return A(str(self._dv_snapshot().get(name, "")))
        if name.startswith("EC:"):
            return F4(round(self.ec.get(name, 0.0), 3))
        value = float(self.model.values.get(name, 0.0))
        definition = SVID_BY_NAME.get(name)
        if definition and definition.fmt in ("U4", "U1", "U2", "U8", "I1", "I2", "I4", "I8"):
            return Item(definition.fmt, [int(round(value))])
        return F4(round(value, 3))

    # ------------------------------------------------------------------ 请求分发
    async def _handle_primary(self, message: SecsMessage) -> SecsMessage | None:
        handler = self._handlers.get((message.stream, message.function))
        if handler is None:
            raise NotImplementedError(f"未实现 {message.label}")
        return handler(message)

    # --- S1 -------------------------------------------------------------
    def _s1f1(self, message: SecsMessage) -> SecsMessage:
        return SecsMessage(1, 2, body=L(A(self.MDLN), A(self.SOFTREV)))

    def _s1f3(self, message: SecsMessage) -> SecsMessage:
        requested = message.body.children if message.body is not None else []
        items = []
        for item in requested:
            name = item.as_str if item.fmt in ("A", "J") else str(item.as_int)
            items.append(L(A(name), self._vid_item(name)))
        return SecsMessage(1, 4, body=L(items))

    def _s1f11(self, message: SecsMessage) -> SecsMessage:
        requested = message.body.children if message.body is not None else []
        items = []
        for item in requested:
            if item.fmt in ("A", "J"):
                definition = SVID_BY_NAME.get(item.as_str)
            else:
                definition = SVID_BY_ID.get(item.as_int)
            if definition is None:
                continue
            items.append(L(U4(definition.svid), A(definition.name), A(definition.unit)))
        return SecsMessage(1, 12, body=L(items))

    def _s1f13(self, message: SecsMessage) -> SecsMessage:
        return SecsMessage(1, 14, body=L(B([0]), L(A(self.MDLN), A(self.SOFTREV))))

    def _s1f15(self, message: SecsMessage) -> SecsMessage:
        self.control_state = ControlState.EQUIPMENT_OFFLINE
        return SecsMessage(1, 16, body=L(B([0])))

    def _s1f17(self, message: SecsMessage) -> SecsMessage:
        if self.control_state not in (ControlState.ATTEMPT_ONLINE, ControlState.ONLINE_LOCAL, ControlState.ONLINE_REMOTE):
            self.control_state = ControlState.ATTEMPT_ONLINE
        self.control_state = ControlState.ONLINE_REMOTE
        # 状态变化必须上报，否则 host 的"机台在线"视图会一直停在 Offline
        asyncio.ensure_future(self.send_event(1))
        return SecsMessage(1, 18, body=L(B([0])))

    # --- S2 -------------------------------------------------------------
    def _s2f13(self, message: SecsMessage) -> SecsMessage:
        requested = message.body.children if message.body is not None else []
        items = [F4(round(self.ec.get(item.as_str, 0.0), 3)) for item in requested]
        return SecsMessage(2, 14, body=L(items))

    def _s2f17(self, message: SecsMessage) -> SecsMessage:
        return SecsMessage(2, 18, body=A(stime()))

    def _s2f23(self, message: SecsMessage) -> SecsMessage:
        if message.body is None or len(message.body) < 5:
            return SecsMessage(2, 24, body=B([1]))
        trid = message.body.child(0).as_int
        dspers = _parse_dspers(message.body.child(1).as_str)
        totsmp = message.body.child(2).as_int
        repgsz = message.body.child(3).as_int
        svids = [item.as_int for item in message.body.child(4).children]
        self.trace = TracePlan(
            trid=trid,
            dspers=dspers,
            totsmp=totsmp,
            repgsz=repgsz,
            svids=svids,
            next_due=time.monotonic() + dspers,
        )
        self._log(f"E30 trace 已启动 TRID={trid} DSPER={dspers}s SVID={svids}")
        return SecsMessage(2, 24, body=B([0]))

    def _s2f31(self, message: SecsMessage) -> SecsMessage:
        return SecsMessage(2, 32, body=B([0]))

    def _s2f33(self, message: SecsMessage) -> SecsMessage:
        if message.body is None or len(message.body) < 2:
            return SecsMessage(2, 34, body=B([1]))
        definitions = message.body.child(1).children
        if not definitions:
            self.reports.clear()
        for entry in definitions:
            if len(entry) < 2:
                return SecsMessage(2, 34, body=B([3]))  # RPTID 重复/格式错误
            rptid = entry.child(0).as_int
            vids = [item.as_str for item in entry.child(1).children]
            self.reports[rptid] = vids
        return SecsMessage(2, 34, body=B([0]))

    def _s2f35(self, message: SecsMessage) -> SecsMessage:
        if message.body is None or len(message.body) < 2:
            return SecsMessage(2, 36, body=B([1]))
        links = message.body.child(1).children
        if not links:
            self.event_links.clear()
        for entry in links:
            if len(entry) < 2:
                return SecsMessage(2, 36, body=B([3]))
            ceid = entry.child(0).as_int
            rptids = [item.as_int for item in entry.child(1).children]
            self.event_links[ceid] = rptids
        return SecsMessage(2, 36, body=B([0]))

    def _s2f37(self, message: SecsMessage) -> SecsMessage:
        if message.body is None or len(message.body) < 2:
            return SecsMessage(2, 38, body=B([1]))
        enable = bool(message.body.child(0).scalar)
        ceids = [item.as_int for item in message.body.child(1).children] or [
            d.ceid for d in CEID_BY_ID.values()
        ]
        if enable:
            self.enabled_events.update(ceids)
        else:
            self.enabled_events.difference_update(ceids)
        return SecsMessage(2, 38, body=B([0]))

    def _s2f41(self, message: SecsMessage) -> SecsMessage:
        if message.body is None or len(message.body) < 1:
            return SecsMessage(2, 42, body=L(B([1]), L()))
        rcmd = message.body.child(0).as_str
        params: dict[str, str] = {}
        if len(message.body) > 1:
            for entry in message.body.child(1).children:
                params[entry.child(0).as_str] = entry.child(1).as_str
        self.command_log.append((rcmd, params))
        if not self.online:
            return SecsMessage(2, 42, body=L(B([3]), L()))  # 3 = 当前状态无法执行
        if rcmd == "START":
            if self.model.busy:
                return SecsMessage(2, 42, body=L(B([2]), L()))  # 2 = 忙
            wafer = params.get("WAFERID")
            for event in self.model.start_cycle(wafer):
                asyncio.ensure_future(self._on_model_event(event))
            asyncio.ensure_future(self.send_event(10))
        elif rcmd == "STOP":
            for event in self.model.abort_cycle():
                asyncio.ensure_future(self._on_model_event(event))
        elif rcmd == "RESET":
            self.model.alarms.clear()
        else:
            return SecsMessage(2, 42, body=L(B([1]), L()))  # 1 = 指令不存在
        return SecsMessage(2, 42, body=L(B([0]), L()))

    # --- S5 -------------------------------------------------------------
    def _s5f3(self, message: SecsMessage) -> SecsMessage:
        if message.body is None or len(message.body) < 2:
            return SecsMessage(5, 4, body=B([1]))
        enable = bool(message.body.child(0).scalar)
        alid = message.body.child(1).as_int
        targets = [d.alid for d in ALID_DEFS] if alid == 0 else [alid]
        if enable:
            self.alarm_enabled.update(targets)
        else:
            self.alarm_enabled.difference_update(targets)
        return SecsMessage(5, 4, body=B([0]))

    def _s5f5(self, message: SecsMessage) -> SecsMessage:
        requested = [item.as_int for item in message.body.children] if message.body is not None else []
        items = []
        for definition in ALID_DEFS:
            if requested and definition.alid not in requested:
                continue
            alcd = 0x80 if definition.alid in self.model.alarms else 0x00
            items.append(L(B([alcd]), U4(definition.alid), A(definition.text)))
        return SecsMessage(5, 6, body=L(items))

    def _s5f7(self, message: SecsMessage) -> SecsMessage:
        return SecsMessage(5, 8, body=L([U4(alid) for alid in sorted(self.alarm_enabled)]))

    # --- S6 -------------------------------------------------------------
    def _s6f15(self, message: SecsMessage) -> SecsMessage:
        # E5: S6F15 的消息体是**单个 U4**（CEID），不是 List
        ceid = _scalar_int(message.body)
        rptids = self.event_links.get(ceid, [])
        reports = L(
            [
                L(U4(rptid), L([self._vid_item(vid) for vid in self.reports.get(rptid, [])]))
                for rptid in rptids
            ]
        )
        return SecsMessage(6, 16, body=L(U4(0), U4(ceid), reports))

    def _s6f19(self, message: SecsMessage) -> SecsMessage:
        # E5: S6F19 的消息体同样是单个 U4（RPTID）
        rptid = _scalar_int(message.body)
        values = L([self._vid_item(vid) for vid in self.reports.get(rptid, [])])
        return SecsMessage(6, 20, body=L(U4(rptid), values))

    # ------------------------------------------------------------------ 工具
    def _log(self, text: str) -> None:
        if self.logger is not None:
            self.logger(f"[equipment] {text}")

    def status(self) -> dict[str, Any]:
        return {
            "control_state": self.control_state.value,
            "process_state": self.model.state.value,
            "step": self.model.step,
            "wafers": self.model.wafer_count,
            "alarms": sorted(self.model.alarms),
            "enabled_events": sorted(self.enabled_events),
            "trace": self.trace.trid if self.trace else None,
        }


def _parse_dspers(text: str) -> float:
    """E30 DSPER：'hhmmss'（6 位）→ 秒。"""
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) < 6:
        return 1.0
    hours, minutes, seconds = int(digits[0:2]), int(digits[2:4]), int(digits[4:6])
    total = hours * 3600 + minutes * 60 + seconds
    return float(total) if total > 0 else 1.0


def _scalar_int(item: Item | None) -> int:
    """取标量整数：兼容 "消息体是单个 U4" 与 "消息体是 List" 两种写法。"""
    if item is None:
        return 0
    if item.is_list:
        return item.child(0).as_int if len(item) else 0
    return item.as_int

