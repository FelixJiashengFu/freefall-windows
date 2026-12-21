"""Regression test for upstream #1226: stop after consecutive fully-refused turns."""

from __future__ import annotations

import asyncio

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.server.session import failure_message
from freefall.types import DisplayGeometry, Frame


def test_background_repeatedly_refused_lines_stop_after_three_turns():
    clock = SessionClock()
    ring = FrameRing(2)
    ring.push(Frame(b"\xff\xd8jpeg", 640, 480, clock.now(), display=DisplayGeometry(1, 0, 0, 640, 480, 1, True)))
    ks = KillSwitch()
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(
        provider=FakeProvider(script=["press win+r\n"] * 6),
        decider=decider,
        ring=ring,
        executor=Executor(DryRunBackend(), clock, ks),
        gate=SafetyGate(decider, mode="off", platform="windows"),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(max_turns=6, background=True, platform="windows"),
        printer=lambda _msg: None,
    )
    res = asyncio.run(brain.run("open run dialog"))
    assert res.status == "stuck"
    assert res.turns == 3
    msg = failure_message(res)
    assert "refused" in msg.lower()
    assert "win+r" not in msg.lower()
