"""HSMS-SS 会话（SEMI E37 单会话）的 asyncio 实现。

覆盖的东西都是现场真正会出问题的地方：

* T3 / T5 / T6 / T7 / T8 五个定时器的语义与超时行为
* Select / Deselect / Linktest / Separate / Reject 控制报文
* 未 Select 就发数据 → 回 Reject.req（很多"机台不回消息"其实是这一步）
* 收到无法解析的消息体 → 回 S9F7（Illegal Data），Body 是原始 10 字节头
* 同一 system bytes 并发复用会互相踩掉 future，因此显式检测并报错
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, Awaitable, Callable, Optional

from ..capture import Recorder
from ..secs import B, SecsDecodeError, SecsMessage
from .frame import (
    ControlType,
    FrameBuffer,
    HsmsFrameError,
    HsmsMessage,
    deselect_req,
    deselect_rsp,
    linktest_req,
    linktest_rsp,
    reject_req,
    select_req,
    select_rsp,
    separate_req,
)

__all__ = ["HsmsSession", "SecsTimeout", "SessionState", "Timers"]


class SessionState(str, Enum):
    NOT_CONNECTED = "NOT_CONNECTED"
    CONNECTED_NOT_SELECTED = "CONNECTED_NOT_SELECTED"
    SELECTED = "SELECTED"


@dataclass
class Timers:
    """E37 定时器，单位秒。默认值为标准推荐值。"""

    t3: float = 45.0  # 等待回复
    t5: float = 10.0  # 连接分离
    t6: float = 5.0  # 控制事务
    t7: float = 10.0  # Not Selected 状态保持
    t8: float = 5.0  # 单字符间超时

    def as_dict(self) -> dict[str, float]:
        return asdict(self)


class SecsTimeout(TimeoutError):
    """等待回复超时（T3/T6）。"""

    def __init__(self, label: str, timeout: float, timer: str = "T3") -> None:
        super().__init__(f"{label} 在 {timeout:g}s 内未收到回复（{timer} 超时）")
        self.label = label
        self.timeout = timeout
        self.timer = timer


PrimaryHandler = Callable[[SecsMessage], Awaitable[Optional[SecsMessage]]]


class HsmsSession:
    """一个 HSMS-SS 会话。``mode="passive"`` 用于设备侧，``"active"`` 用于 Host 侧。"""

    def __init__(
        self,
        mode: str,
        host: str = "127.0.0.1",
        port: int = 5000,
        *,
        device_id: int = 0,
        name: str = "hsms",
        timers: Timers | None = None,
        recorder: Recorder | None = None,
        primary_handler: PrimaryHandler | None = None,
        logger: Any | None = None,
        max_connect_attempts: int = 0,
    ) -> None:
        if mode not in ("active", "passive"):
            raise ValueError("mode 只能是 'active' 或 'passive'")
        self.mode = mode
        self.host = host
        self.port = port
        self.device_id = device_id
        self.name = name
        self.timers = timers or Timers()
        self.recorder = recorder
        self.primary_handler = primary_handler
        self.logger = logger
        self.max_connect_attempts = max_connect_attempts

        self.state = SessionState.NOT_CONNECTED
        self.bound_port = port
        self.last_error: str | None = None

        self.connected = asyncio.Event()
        self.ready = asyncio.Event()
        self.disconnected = asyncio.Event()

        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._server: asyncio.AbstractServer | None = None
        self._pending: dict[int, asyncio.Future[HsmsMessage]] = {}
        self._counter = itertools.count(1)
        self._closed = False
        self._tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------------ 生命周期
    async def start(self) -> None:
        if self.mode == "passive":
            self._server = await asyncio.start_server(self._on_client, self.host, self.port)
            self.bound_port = self._server.sockets[0].getsockname()[1]
            self._log(f"passive 监听 {self.host}:{self.bound_port}")
        else:
            self._spawn(self._connect_loop())

    async def wait_ready(self, timeout: float = 20.0) -> None:
        """等待链路建立且 Select 完成。"""
        await asyncio.wait_for(self.ready.wait(), timeout)

    async def close(self) -> None:
        self._closed = True
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await self._server.wait_closed()
        await self._teardown()

    # ------------------------------------------------------------------ 连接
    async def _connect_loop(self) -> None:
        attempts = 0
        while not self._closed:
            try:
                reader, writer = await asyncio.open_connection(self.host, self.port)
            except OSError as exc:
                attempts += 1
                self.last_error = str(exc)
                if self.max_connect_attempts and attempts >= self.max_connect_attempts:
                    self._log(f"连接失败 {attempts} 次，放弃: {exc}")
                    return
                await asyncio.sleep(min(self.timers.t5, 1.0))
                continue
            attempts = 0
            self._reader, self._writer = reader, writer
            self.state = SessionState.CONNECTED_NOT_SELECTED
            self.connected.set()
            self.disconnected.clear()
            self._log(f"active 已连接到 {self.host}:{self.port}")
            # 必须先起读循环再发 Select.req：回应只会出现在读路径上，
            # 否则会自锁到 T6 超时（现场用单线程实现 HSMS 常踩这个坑）。
            pump_task = asyncio.ensure_future(self._pump(reader))
            self._tasks.add(pump_task)
            pump_task.add_done_callback(self._tasks.discard)
            try:
                await self._select()
            except (SecsTimeout, ConnectionError) as exc:
                self._log(f"Select 失败: {exc}")
                pump_task.cancel()
                with contextlib.suppress(BaseException):
                    await pump_task
                await self._teardown()
                await asyncio.sleep(min(self.timers.t5, 1.0))
                continue
            await pump_task
            if self._closed:
                return
            await asyncio.sleep(min(self.timers.t5, 1.0))

    async def _on_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._writer is not None and self._writer is not writer:
            # 对端闪断后立刻重连时，旧的 TCP 连接在设备侧可能还没走完 FIN，
            # 这时如果直接拒绝新连接，会表现为"重连后 Select 一直失败"。
            # 真实机台通常允许新连接取代旧会话（或回 Select.rsp 状态码 2）。
            old = self._writer
            self._writer = None
            self._log("新连接取代旧会话")
            old.close()
            with contextlib.suppress(Exception):
                await old.wait_closed()
        self._reader, self._writer = reader, writer
        self.state = SessionState.CONNECTED_NOT_SELECTED
        self.connected.set()
        self.disconnected.clear()
        self._log("收到连接")
        try:
            await self._pump(reader)
        finally:
            if self._writer is writer:
                await self._teardown()

    async def _pump(self, reader: asyncio.StreamReader) -> None:
        buffer = FrameBuffer()
        try:
            while not self._closed:
                chunk = await reader.read(65536)
                if not chunk:
                    self._log("对端关闭连接")
                    return
                for message in buffer.feed(chunk):
                    await self._on_frame(message)
        except (ConnectionError, OSError) as exc:
            self.last_error = str(exc)
            self._log(f"连接异常: {exc}")
        except HsmsFrameError as exc:
            # 组帧失步无法恢复，按 E37 直接断开，由对端重连
            self.last_error = str(exc)
            self._log(f"组帧错误，断开连接: {exc}")

    async def _teardown(self) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(ConnectionError("会话已关闭"))
        self._pending.clear()
        writer, self._writer = self._writer, None
        self._reader = None
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
        self.state = SessionState.NOT_CONNECTED
        self.connected.clear()
        self.ready.clear()
        if not self._closed:
            self.disconnected.set()

    # ------------------------------------------------------------------ 收报文
    async def _on_frame(self, message: HsmsMessage) -> None:
        if self.recorder is not None:
            self.recorder.add(self._in_dir(), message, message.raw or message.encode())
        if message.is_control:
            await self._on_control(message)
            return
        if self.state is not SessionState.SELECTED:
            self._log(f"未 Select 收到 {message.label}，回 Reject.req")
            await self._send(reject_req(self._next_system_bytes(), 2))
            return
        if message.function % 2:
            # S9Fx（错误回复）的 function 是奇数，但它携带的是原请求的 system bytes，
            # 必须优先当作"回复"处理，否则调用方只能看到 T3 超时。
            # 注意只对 Stream 9 这么做：S5F1/S6F11 这类机台上抛的 primary 也是奇数
            # function，而两端各自从 1 开始分配 system bytes，撞号是必然的——
            # 一旦把撞号的 S5F1 当成 S1F3 的回复，调用方就会拿到完全不相干的消息体。
            if message.stream == 9 and message.system_bytes in self._pending:
                self._resolve(message)
                return
            await self._handle_primary(message)
        else:
            self._resolve(message)

    def _in_dir(self) -> str:
        return "E2H" if self.mode == "active" else "H2E"

    async def _on_control(self, message: HsmsMessage) -> None:
        stype = message.stype
        if stype == ControlType.SELECT_REQ:
            await self._send(select_rsp(message.system_bytes, 0))
            self.state = SessionState.SELECTED
            self.ready.set()
            self._log("Select.req 已接受")
        elif stype in (ControlType.SELECT_RSP, ControlType.DESELECT_RSP):
            if message.status == 0 and stype == ControlType.SELECT_RSP:
                self.state = SessionState.SELECTED
                self.ready.set()
            self._resolve(message)
        elif stype == ControlType.DESELECT_REQ:
            await self._send(deselect_rsp(message.system_bytes, 0))
            self.state = SessionState.CONNECTED_NOT_SELECTED
            self.ready.clear()
        elif stype == ControlType.LINKTEST_REQ:
            await self._send(linktest_rsp(message.system_bytes))
        elif stype == ControlType.SEPARATE_REQ:
            self._log("收到 Separate.req，关闭连接")
            await self._teardown()
        elif stype == ControlType.REJECT_REQ:
            self._log(f"对端拒绝事务，原因码 {message.status}")
        else:  # pragma: no cover - 未定义 SType
            self._log(f"忽略未知控制报文 SType={stype}")

    async def _handle_primary(self, message: HsmsMessage) -> None:
        if self.primary_handler is None:
            return
        try:
            secs = message.to_secs()
        except SecsDecodeError as exc:
            # E5：收到非法数据时回 S9F7，Body 为违法报文的 10 字节头
            self._log(f"{message.label} 消息体解析失败: {exc}")
            header = message.encode()[4:14]
            await self._send(
                HsmsMessage.from_secs(SecsMessage(9, 7, body=B(header)), message.system_bytes, self.device_id)
            )
            return
        try:
            reply = await self.primary_handler(secs)
        except NotImplementedError as exc:
            # 设备侧未实现该功能：按 E5 回 S9F5（Unrecognized Function），
            # Body 是引发错误的报文头。静默不回会让 host 侧只能看到 T3 超时，
            # 无法区分"机台不支持"与"链路丢包"。
            header = (message.raw or message.encode())[4:14]
            self._log(f"{secs.label} 未实现，回 S9F5（{exc}）")
            await self._send(
                HsmsMessage.from_secs(SecsMessage(9, 5, body=B(header)), message.system_bytes, self.device_id)
            )
            return
        except Exception as exc:  # noqa: BLE001 - 设备侧异常不该拖垮会话
            self._log(f"处理 {secs.label} 抛出异常: {exc!r}")
            return
        if reply is None:
            return
        await self._send(HsmsMessage.from_secs(reply, message.system_bytes, self.device_id))

    # ------------------------------------------------------------------ 发报文
    async def send(self, message: SecsMessage) -> int:
        """发送不要求回复的消息（如 S6F11 / S5F1 事件上报）。"""
        system_bytes = self._next_system_bytes()
        await self._send(HsmsMessage.from_secs(message, system_bytes, self.device_id))
        return system_bytes

    async def request(self, message: SecsMessage, timeout: float | None = None) -> SecsMessage:
        """发送 primary（W=1）并等待 secondary。超时抛 :class:`SecsTimeout`。"""
        if not message.needs_reply:
            raise ValueError(f"{message.label} 不是需要回复的 primary，请用 send()")
        system_bytes = self._next_system_bytes()
        if system_bytes in self._pending:
            raise RuntimeError(f"system bytes {system_bytes} 已在事务中，拒绝复用")
        future: asyncio.Future[HsmsMessage] = asyncio.get_running_loop().create_future()
        self._pending[system_bytes] = future
        await self._send(HsmsMessage.from_secs(message, system_bytes, self.device_id))
        limit = self.timers.t3 if timeout is None else timeout
        try:
            reply = await asyncio.wait_for(future, limit)
        except asyncio.TimeoutError as exc:
            self._pending.pop(system_bytes, None)
            raise SecsTimeout(message.label, limit, "T3") from exc
        except asyncio.CancelledError:
            self._pending.pop(system_bytes, None)
            raise
        return reply.to_secs()

    async def control(self, build: Callable[[int], HsmsMessage], label: str, timeout: float | None = None) -> HsmsMessage:
        system_bytes = self._next_system_bytes()
        future: asyncio.Future[HsmsMessage] = asyncio.get_running_loop().create_future()
        self._pending[system_bytes] = future
        await self._send(build(system_bytes))
        limit = self.timers.t6 if timeout is None else timeout
        try:
            return await asyncio.wait_for(future, limit)
        except asyncio.TimeoutError as exc:
            self._pending.pop(system_bytes, None)
            raise SecsTimeout(label, limit, "T6") from exc

    async def _select(self) -> None:
        self.state = SessionState.CONNECTED_NOT_SELECTED
        reply = await self.control(select_req, "Select.req")
        if reply.status != 0:
            raise ConnectionError(f"Select 被拒绝，状态码 {reply.status}")
        self._log("Select 成功")
        await asyncio.sleep(0)

    async def linktest(self) -> None:
        await self.control(linktest_req, "Linktest.req")

    async def deselect(self) -> None:
        await self.control(deselect_req, "Deselect.req")
        self.state = SessionState.CONNECTED_NOT_SELECTED
        self.ready.clear()

    async def separate(self) -> None:
        await self._send(separate_req(self._next_system_bytes()))

    async def _send(self, message: HsmsMessage) -> None:
        writer = self._writer
        if writer is None:
            raise ConnectionError("会话未连接")
        raw = message.encode()
        writer.write(raw)
        await writer.drain()
        if self.recorder is not None:
            out_dir = "H2E" if self.mode == "active" else "E2H"
            self.recorder.add(out_dir, message, raw)

    # ------------------------------------------------------------------ 杂项
    def _resolve(self, message: HsmsMessage) -> None:
        future = self._pending.pop(message.system_bytes, None)
        if future is None:
            self._log(f"收到孤儿回复 {message.label}（system bytes={message.system_bytes}）")
            return
        if not future.done():
            future.set_result(message)

    def _next_system_bytes(self) -> int:
        return next(self._counter) & 0xFFFFFFFF

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _log(self, text: str) -> None:
        if self.logger is not None:
            self.logger(f"[{self.name}] {text}")
