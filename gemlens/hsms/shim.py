"""HSMS 链路故障注入代理（TCP 中间人）。

真实现场里"机台不回消息"的原因往往不在两端程序，而在中间：交换机丢包、
防火墙空闲断链、网卡半双工、OEM 固件在压力下丢帧。GemLens 用一个可编程的
TCP 代理把这些链路故障**可复现地**做出来，于是取证规则才有确定的答案可比对。

拓扑：

.. code-block:: text

    GemHost  ──►  LinkShim  ──►  VirtualEquipment
               (注入丢包/延迟/
                错帧/断链)

注入的故障只写进 capture 的 ``fault`` 记录（真值），不会伪造 ``frame``
记录，因此规则引擎看到的永远是"接收端实际看到的东西"。
"""

from __future__ import annotations

import asyncio
import contextlib
import random
import time
from dataclasses import dataclass
from typing import Any, Iterable

from ..capture import Recorder
from .frame import FrameBuffer, HsmsMessage

__all__ = ["Fault", "LinkShim"]


@dataclass
class Fault:
    """一段故障窗口。时间以 shim 启动为原点。"""

    kind: str  # drop / delay / corrupt / reset
    direction: str = "BOTH"  # H2E / E2H / BOTH
    start: float = 0.0
    duration: float = 3600.0
    probability: float = 1.0
    delay: float = 0.0
    note: str = ""

    def covers(self, elapsed: float, direction: str) -> bool:
        if self.direction not in ("BOTH", direction):
            return False
        return self.start <= elapsed < self.start + self.duration


class LinkShim:
    """带故障注入的 HSMS TCP 代理。"""

    def __init__(
        self,
        upstream_host: str,
        upstream_port: int,
        *,
        faults: Iterable[Fault] = (),
        listen_port: int = 0,
        recorder: Recorder | None = None,
        logger: Any | None = None,
        seed: int | None = None,
    ) -> None:
        self.upstream = (upstream_host, upstream_port)
        self.faults = list(faults)
        self.port = listen_port
        self.recorder = recorder
        self.logger = logger
        self._rng = random.Random(seed)
        self._server: asyncio.AbstractServer | None = None
        self._t0 = time.monotonic()
        self._writers: set[asyncio.StreamWriter] = set()

    async def start(self) -> int:
        self._t0 = time.monotonic()
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.port)
        self.port = self._server.sockets[0].getsockname()[1]
        self._log(f"链路代理监听 127.0.0.1:{self.port} → {self.upstream[0]}:{self.upstream[1]}")
        return self.port

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await self._server.wait_closed()
            self._server = None
        for writer in list(self._writers):
            writer.close()
        self._writers.clear()

    def activate(self, fault: Fault) -> None:
        """相对"当前时刻"激活一段故障，让剧本不必依赖 bootstrap 耗时。"""
        fault.start = max(0.0, time.monotonic() - self._t0)
        self.faults.append(fault)
        self._log(f"激活故障 {fault.kind} {fault.direction} @ {fault.start:.2f}s 持续 {fault.duration}s")

    # ------------------------------------------------------------------ 内部
    async def _handle(self, client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
        try:
            up_reader, up_writer = await asyncio.open_connection(*self.upstream)
        except OSError as exc:
            self._log(f"无法连接上游: {exc}")
            client_writer.close()
            return
        self._writers.update({client_writer, up_writer})
        writers = (client_writer, up_writer)

        async def abort() -> None:
            for writer in writers:
                self._writers.discard(writer)
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()

        tasks = [
            asyncio.ensure_future(self._pump(client_reader, up_writer, "H2E", abort)),
            asyncio.ensure_future(self._pump(up_reader, client_writer, "E2H", abort)),
        ]
        # 任一端结束（含注入的 reset）就整体关闭；否则半开连接会把另一个
        # pump 永久挂在 read 上，模拟出来的现象就不是"闪断"而是"静默假死"。
        _done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await abort()

    async def _pump(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        direction: str,
        abort=None,
    ) -> None:
        buffer = FrameBuffer()
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                return
            for message in buffer.feed(chunk):
                elapsed = time.monotonic() - self._t0
                action, delay, fault = self._decide(message, direction, elapsed)
                if action == "reset":
                    self._record("SHIM_RESET", fault, direction, message)
                    # 闪断是"一次性"事件：触发后撤掉，否则每次重连都会被再次打断，
                    # 就模拟不出"断了以后恢复"的现场了。
                    if fault is not None and fault in self.faults:
                        self.faults.remove(fault)
                    if abort is not None:
                        await abort()
                    return
                if action == "drop":
                    self._record("SHIM_DROP", fault, direction, message)
                    continue
                raw = message.raw or message.encode()
                if action == "corrupt":
                    raw = self._corrupt(raw, message)
                    self._record("SHIM_CORRUPT", fault, direction, message)
                if delay:
                    self._record("SHIM_DELAY", fault, direction, message)
                    await asyncio.sleep(delay)
                try:
                    writer.write(raw)
                    await writer.drain()
                except (ConnectionError, OSError):
                    # 对端已断开（含我们刚注入的闪断），安静退出
                    return

    def _decide(self, message: HsmsMessage, direction: str, elapsed: float) -> tuple[str, float, Fault | None]:
        action, delay, hit = "pass", 0.0, None
        for fault in self.faults:
            if not fault.covers(elapsed, direction):
                continue
            if fault.probability < 1.0 and self._rng.random() > fault.probability:
                continue
            if fault.kind == "delay":
                if fault.delay > delay:
                    delay, hit = fault.delay, fault
                continue
            if fault.kind in ("drop", "corrupt", "reset") and action == "pass":
                action, hit = fault.kind, fault
        return action, delay, hit

    @staticmethod
    def _corrupt(raw: bytes, message: HsmsMessage) -> bytes:
        """翻转消息体最后一字节：长度字段保持合法，但语义被破坏。"""
        if message.is_control or not message.body:
            return raw
        data = bytearray(raw)
        data[-1] ^= 0xFF
        return bytes(data)

    def _record(self, code: str, fault: Fault | None, direction: str, message: HsmsMessage) -> None:
        note = fault.note if fault and fault.note else code
        self._log(f"{code} {direction} {message.label} {note}")
        if self.recorder is not None:
            self.recorder.add_fault(code, note, direction=direction, detail=message.label)

    def _log(self, text: str) -> None:
        if self.logger is not None:
            self.logger(f"[shim] {text}")
