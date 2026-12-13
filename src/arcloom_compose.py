"""Combine independent ArcLoom strategies within a single synchronous run."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Union

from arcloom import ExecutionStrategy, Run, Stage
from arcloom.contracts import Reply
from arcloom.strategies import StrategySelection, resolve_strategy


@dataclass(frozen=True)
class _Cursor:
    index: int
    request: str
    history_start: int
    child_stage: Stage = Stage("start")


def _advance(
    session: Run, child: ExecutionStrategy, cursor: _Cursor, slot: str,
) -> Union[Stage, Reply]:
    outcome = session.step_child(
        child, cursor.child_stage, request=cursor.request,
        slot=slot, history_start=cursor.history_start,
    )
    if isinstance(outcome, Stage):
        return Stage("resume", replace(cursor, child_stage=outcome))
    return outcome


class Sequence:
    """Forward each successful reply as the next request. Stop on other statuses."""

    name = "sequence@1"

    def __init__(self, *children: StrategySelection) -> None:
        if not children:
            raise ValueError("Sequence requires at least one child.")
        self.children = tuple(resolve_strategy(child) for child in children)

    def step(self, session: Run, stage: Stage) -> Union[Stage, Reply]:
        cursor = _Cursor(0, session.task.request, 0) if stage.name == "start" else stage.data
        child = self.children[cursor.index]
        outcome = _advance(session, child, cursor, str(cursor.index))
        if isinstance(outcome, Stage) or outcome.status != "completed":
            return outcome
        following = cursor.index + 1
        if following == len(self.children):
            return outcome
        return Stage("next", _Cursor(following, outcome.text, len(session.state.history)))
