"""虚拟工艺模型测试：报警门限、终点判定、事件流。"""

from __future__ import annotations

from gemlens.gem.chamber import ChamberModel
from gemlens.gem.model import E79State


def _run(model: ChamberModel, seconds: float, step: float = 0.1):
    events = []
    ticks = int(seconds / step)
    for _ in range(ticks):
        events.extend(model.tick(step))
    return events


def test_cycle_runs_to_completion() -> None:
    model = ChamberModel()
    model.start_cycle()
    events = _run(model, 20.0)
    assert model.state is E79State.IDLE
    assert model.wafer_count == 1
    assert any(event.kind == "wafer_done" for event in events)


def test_reflected_power_never_negative() -> None:
    model = ChamberModel()
    model.start_cycle()
    for _ in range(200):
        model.tick(0.1)
        assert model.values["SV:RFReflectedPower"] >= 0.0


def test_rf_reflected_alarm_by_drift() -> None:
    model = ChamberModel(rf_reflected_base=60.0)
    model.start_cycle()
    events = _run(model, 16.0)
    assert any(event.kind == "alarm_set" and event.alid == 1001 for event in events)


def test_no_alarm_on_healthy_run() -> None:
    model = ChamberModel()
    model.start_cycle()
    _run(model, 16.0)
    assert 1001 not in model.alarms
    assert 1003 not in model.alarms


def test_endpoint_not_detected_alarm() -> None:
    model = ChamberModel(endpoint_fail=True)
    model.start_cycle()
    events = _run(model, 16.0)
    assert any(event.kind == "alarm_set" and event.alid == 1004 for event in events)


def test_he_leak_alarm_and_clear() -> None:
    model = ChamberModel(he_leak=True)
    model.start_cycle()
    events = _run(model, 20.0)
    assert any(event.kind == "alarm_set" and event.alid == 1003 for event in events)
    # VENT 阶段 He 回到常压，报警应被解除
    assert any(event.kind == "alarm_clear" and event.alid == 1003 for event in events)


def test_alarm_hysteresis_needs_sustained_condition() -> None:
    model = ChamberModel(rf_reflected_base=51.0)
    model.start_cycle()
    # 点火后未满 0.5 个模型秒不应立即报警
    _run(model, 0.2)
    assert 1001 not in model.alarms
