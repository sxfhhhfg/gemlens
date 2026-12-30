"""GEM Host 端（主动连接方）。

这不是"通用 SECS 客户端"，而是按 GEM 的**正确顺序**做事的 Host：
建立通讯 → 请求上线 → 定义报告 → 关联事件 → 使能事件 → 启动 Trace →
下发远程指令。现场大量"事件收不到"的问题，根因就是这几步少做或做错顺序。
"""

from __future__ import annotations

from typing import Any, Iterable

from ..capture import Recorder
from ..hsms import HsmsSession, Timers
from ..secs import A, B, BOOLEAN, F4, Item, L, SecsMessage, U4

__all__ = ["GemHost"]


class GemHost:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 5000,
        *,
        device_id: int = 0,
        timers: Timers | None = None,
        recorder: Recorder | None = None,
        logger: Any | None = None,
        max_connect_attempts: int = 0,
    ) -> None:
        self.session = HsmsSession(
            "active",
            host,
            port,
            device_id=device_id,
            name="host",
            timers=timers,
            recorder=recorder,
            logger=logger,
            max_connect_attempts=max_connect_attempts,
        )

    # ------------------------------------------------------------------ 连接
    async def connect(self, timeout: float = 20.0) -> None:
        await self.session.start()
        await self.session.wait_ready(timeout)

    async def close(self) -> None:
        await self.session.close()

    @property
    def connected(self) -> bool:
        return self.session.state.value == "SELECTED"

    # ------------------------------------------------------------------ S1
    async def are_you_there(self) -> SecsMessage:
        return await self.session.request(SecsMessage(1, 1, wbit=True))

    async def establish_communications(self, mdln: str = "GEMLENS-HOST", softrev: str = "1.0.0") -> int:
        reply = await self.session.request(SecsMessage(1, 13, wbit=True, body=L(A(mdln), A(softrev))))
        return _first_int(reply.body)

    async def online(self) -> int:
        reply = await self.session.request(SecsMessage(1, 17, wbit=True))
        return _first_int(reply.body)

    async def offline(self) -> int:
        reply = await self.session.request(SecsMessage(1, 15, wbit=True))
        return _first_int(reply.body)

    async def read_sv(self, names: Iterable[str]) -> dict[str, Item]:
        body = L([A(name) for name in names])
        reply = await self.session.request(SecsMessage(1, 3, wbit=True, body=body))
        result: dict[str, Item] = {}
        for entry in _children(reply.body):
            if len(entry) >= 2:
                result[entry.child(0).as_str] = entry.child(1)
        return result

    async def list_svid(self, svids: Iterable[int]) -> list[dict[str, Any]]:
        reply = await self.session.request(SecsMessage(1, 11, wbit=True, body=L([U4(s) for s in svids])))
        return [
            {"svid": entry.child(0).as_int, "name": entry.child(1).as_str, "unit": entry.child(2).as_str}
            for entry in _children(reply.body)
            if len(entry) >= 3
        ]

    # ------------------------------------------------------------------ S2
    async def read_ec(self, names: Iterable[str]) -> list[Item]:
        reply = await self.session.request(
            SecsMessage(2, 13, wbit=True, body=L([A(name) for name in names]))
        )
        return _children(reply.body)

    async def get_time(self) -> str:
        reply = await self.session.request(SecsMessage(2, 17, wbit=True))
        return reply.body.as_str if reply.body is not None else ""

    async def set_time(self, value: str) -> int:
        reply = await self.session.request(SecsMessage(2, 31, wbit=True, body=A(value)))
        return _first_int(reply.body)

    async def define_reports(self, reports: dict[int, list[str]]) -> int:
        """S2F33：定义报告。传空字典表示清空全部定义。"""
        entries = L([L(U4(rptid), L([A(vid) for vid in vids])) for rptid, vids in reports.items()])
        reply = await self.session.request(SecsMessage(2, 33, wbit=True, body=L(U4(0), entries)))
        return _first_int(reply.body)

    async def link_events(self, links: dict[int, list[int]]) -> int:
        """S2F35：把事件与报告关联起来。漏做这一步，事件永远不会上报。"""
        entries = L([L(U4(ceid), L([U4(rptid) for rptid in rptids])) for ceid, rptids in links.items()])
        reply = await self.session.request(SecsMessage(2, 35, wbit=True, body=L(U4(0), entries)))
        return _first_int(reply.body)

    async def enable_events(self, ceids: list[int], enable: bool = True) -> int:
        """S2F37：使能/关闭事件。"""
        body = L(BOOLEAN([enable]), L([U4(ceid) for ceid in ceids]))
        reply = await self.session.request(SecsMessage(2, 37, wbit=True, body=body))
        return _first_int(reply.body)

    async def start_trace(
        self,
        trid: int,
        svids: list[int],
        *,
        dspers: str = "000002",
        totsmp: int = 0,
        repgsz: int = 0,
    ) -> int:
        """S2F23：启动 E30 Trace。``dspers`` 为 hhmmss。"""
        body = L(U4(trid), A(dspers), U4(totsmp), U4(repgsz), L([U4(svid) for svid in svids]))
        reply = await self.session.request(SecsMessage(2, 23, wbit=True, body=body))
        return _first_int(reply.body)

    async def command(self, rcmd: str, params: dict[str, str] | None = None) -> int:
        """S2F41：远程指令（START/STOP/RESET）。返回 HCACK。"""
        pairs = L([L(A(key), A(value)) for key, value in (params or {}).items()])
        reply = await self.session.request(SecsMessage(2, 41, wbit=True, body=L(A(rcmd), pairs)))
        return _first_int(reply.body)

    # ------------------------------------------------------------------ S5
    async def list_alarms(self, alids: Iterable[int] = ()) -> list[dict[str, Any]]:
        body = L([U4(alid) for alid in alids]) if alids else L()
        reply = await self.session.request(SecsMessage(5, 5, wbit=True, body=body))
        result = []
        for entry in _children(reply.body):
            if len(entry) >= 3:
                alcd = entry.child(0)
                raw = 0
                if isinstance(alcd.value, (bytes, bytearray)) and alcd.value:
                    raw = alcd.value[0]
                elif isinstance(alcd.scalar, int):
                    raw = int(alcd.scalar)
                result.append(
                    {
                        "set": bool(raw & 0x80),
                        "alid": entry.child(1).as_int,
                        "text": entry.child(2).as_str,
                    }
                )
        return result

    async def enable_alarm(self, alid: int, enable: bool = True) -> int:
        reply = await self.session.request(
            SecsMessage(5, 3, wbit=True, body=L(BOOLEAN([enable]), U4(alid)))
        )
        return _first_int(reply.body)

    async def list_enabled_alarms(self) -> list[int]:
        reply = await self.session.request(SecsMessage(5, 7, wbit=True))
        return [item.as_int for item in _children(reply.body)]

    # ------------------------------------------------------------------ S6
    async def request_event(self, ceid: int) -> dict[str, Any]:
        reply = await self.session.request(SecsMessage(6, 15, wbit=True, body=U4(ceid)))
        result: dict[str, Any] = {"ceid": ceid, "reports": {}}
        if reply.body is None or len(reply.body) < 3:
            return result
        result["ceid"] = reply.body.child(1).as_int
        for entry in reply.body.child(2).children:
            result["reports"][entry.child(0).as_int] = [item.brief() for item in entry.child(1).children]
        return result

    async def request_report(self, rptid: int) -> list[str]:
        reply = await self.session.request(SecsMessage(6, 19, wbit=True, body=U4(rptid)))
        if reply.body is None or len(reply.body) < 2:
            return []
        return [item.brief() for item in reply.body.child(1).children]


def _children(body: Item | None) -> list[Item]:
    return body.children if body is not None else []


def _first_int(body: Item | None) -> int:
    if body is None:
        return 0
    for item in body.walk():
        if item.is_list:
            continue
        scalar = item.scalar
        if isinstance(scalar, bool):
            return 1 if scalar else 0
        if isinstance(scalar, (int, float)):
            return int(scalar)
        if isinstance(scalar, str):
            return int(scalar) if scalar.isdigit() else 0
    return 0
