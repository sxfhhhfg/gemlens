"""HSMS 会话测试：真实 TCP 回环，覆盖 Select、请求/回复、T3 超时。"""

from __future__ import annotations

import asyncio

import pytest

from gemlens.hsms import HsmsSession, SecsTimeout, Timers
from gemlens.secs import A, B, L, U4, SecsMessage

TIMERS = Timers(t3=0.6, t5=0.2, t6=0.6, t7=10.0, t8=3.0)


async def _handler(message: SecsMessage) -> SecsMessage | None:
    if (message.stream, message.function) == (1, 1):
        return SecsMessage(1, 2, body=L(A("VIRTUAL-ETCH"), A("1.0.0")))
    if (message.stream, message.function) == (1, 3):
        await asyncio.sleep(1.5)  # 故意超时
        return SecsMessage(1, 4, body=L())
    # 会话层约定：未实现的功能抛 NotImplementedError，由会话回 S9F5
    raise NotImplementedError(message.label)


async def _with_pair(action):
    equipment = HsmsSession("passive", "127.0.0.1", 0, primary_handler=_handler, timers=TIMERS)
    await equipment.start()
    host = HsmsSession(
        "active", "127.0.0.1", equipment.bound_port, timers=TIMERS, max_connect_attempts=5
    )
    await host.start()
    try:
        await host.wait_ready(5)
        return await action(host, equipment)
    finally:
        await host.close()
        await equipment.close()


def test_select_and_request_reply() -> None:
    async def action(host, equipment):
        assert host.state.value == "SELECTED"
        reply = await host.request(SecsMessage(1, 1, wbit=True))
        assert reply.label == "S1F2"
        assert reply.body.child(0).as_str == "VIRTUAL-ETCH"
        return True

    assert asyncio.run(_with_pair(action))


def test_t3_timeout_raises() -> None:
    async def action(host, equipment):
        with pytest.raises(SecsTimeout) as excinfo:
            await host.request(SecsMessage(1, 3, wbit=True, body=L(A("SV:RFReflectedPower"))))
        assert "T3" in str(excinfo.value)
        return True

    assert asyncio.run(_with_pair(action))


def test_unimplemented_function_gets_s9f5() -> None:
    """未实现的 primary 应回 S9F5（Unrecognized Function），而不是静默丢弃。"""

    async def action(host, equipment):
        reply = await host.request(SecsMessage(7, 1, wbit=True, body=L(A("PPID"), L())))
        assert reply.label == "S9F5"
        return True

    assert asyncio.run(_with_pair(action))


def test_decline_request_without_wbit() -> None:
    async def action(host, equipment):
        with pytest.raises(ValueError):
            await host.request(SecsMessage(1, 1, wbit=False))
        return True

    assert asyncio.run(_with_pair(action))


def test_equipment_primary_with_colliding_system_bytes_is_not_taken_as_reply() -> None:
    """机台上抛的 primary（S5F1/S6F11）与在途请求撞号时，绝不能被当成回复。

    两端各自从 1 开始分配 system bytes，撞号是必然会发生的；一旦把撞号的
    S5F1 当作 S1F3 的回复，调用方会拿到完全不相干的消息体。
    """

    async def scenario() -> None:
        equipment = HsmsSession("passive", "127.0.0.1", 0, timers=TIMERS)

        async def handler(message: SecsMessage) -> SecsMessage:
            # 一条 S5F1 占掉 system bytes=1，第二条正好与 Host 在途的 S1F1(=2) 撞号
            for _ in range(2):
                await equipment.send(SecsMessage(5, 1, body=L(B([0x80]), U4(1001), A("RF Reflected Power High"))))
            return SecsMessage(1, 2, body=L(A("VIRTUAL-ETCH"), A("1.0.0")))

        equipment.primary_handler = handler
        await equipment.start()
        host = HsmsSession("active", "127.0.0.1", equipment.bound_port, timers=TIMERS, max_connect_attempts=5)
        await host.start()
        try:
            await host.wait_ready(5)
            reply = await host.request(SecsMessage(1, 1, wbit=True))
            assert reply.label == "S1F2"
            assert reply.body.child(0).as_str == "VIRTUAL-ETCH"
        finally:
            await host.close()
            await equipment.close()

    asyncio.run(scenario())
