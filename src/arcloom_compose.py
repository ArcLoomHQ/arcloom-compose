"""Combine independent ArcLoom strategies within a single synchronous run."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, Union

from arcloom import ExecutionStrategy, Run, Stage
from arcloom.contracts import Reply
from arcloom.strategies import StrategySelection, resolve_strategy


@dataclass(frozen=True)
class _Cursor:
    index: int
    request: str
    history_start: int
    child_stage: Stage = Stage("start")


CHECKPOINT_TYPES = (_Cursor,)


def _current(session: Run, stage: Stage) -> _Cursor:
    if stage.name == "start":
        return _Cursor(0, session.task.request, 0)
    if not isinstance(stage.data, _Cursor):
        raise ValueError("Expected a composition cursor.")
    return stage.data


def _advance(
    session: Run, child: ExecutionStrategy, cursor: _Cursor, slot: str,
) -> Union[Stage, Reply]:
    outcome = session.step_child(
        child, cursor.child_stage, request=cursor.request,
        slot=slot, history_start=cursor.history_start,
    )
    if isinstance(outcome, Stage):
        child_stage = replace(outcome, wait_for=None)
        return Stage("resume", replace(cursor, child_stage=child_stage), wait_for=outcome.wait_for)
    return outcome


class Sequence:
    """Forward each successful reply as the next request. Stop on other statuses."""

    name = "sequence@1"

    def __init__(self, *children: StrategySelection) -> None:
        if not children:
            raise ValueError("Sequence requires at least one child.")
        self.children = tuple(resolve_strategy(child) for child in children)

    def step(self, session: Run, stage: Stage) -> Union[Stage, Reply]:
        cursor = _current(session, stage)
        child = self.children[cursor.index]
        outcome = _advance(session, child, cursor, str(cursor.index))
        if isinstance(outcome, Stage) or outcome.status != "completed":
            return outcome
        following = cursor.index + 1
        if following == len(self.children):
            return outcome
        return Stage("next", _Cursor(following, outcome.text, len(session.state.history)))


class Branch:
    """Choose one branch from the incoming request and keep it across child steps."""

    name = "branch@1"

    def __init__(
        self, predicate: Callable[[str], bool], when_true: StrategySelection, when_false: StrategySelection,
    ) -> None:
        if not callable(predicate):
            raise TypeError("Branch requires a predicate.")
        self.predicate = predicate
        self.branches = (resolve_strategy(when_false), resolve_strategy(when_true))

    def step(self, session: Run, stage: Stage) -> Union[Stage, Reply]:
        cursor = _current(session, stage)
        if stage.name == "start":
            selected = 1 if self.predicate(cursor.request) else 0
            cursor = replace(cursor, index=selected)
        slot = "true" if cursor.index else "false"
        return _advance(session, self.branches[cursor.index], cursor, slot)


class Repeat:
    """Pass each completed reply back to the child until accepted or out of iterations."""

    name = "repeat@1"

    def __init__(
        self, child: StrategySelection, *, until: Callable[[str], bool], max_iterations: int,
    ) -> None:
        if not callable(until):
            raise TypeError("Repeat requires a stop predicate.")
        if type(max_iterations) is not int or max_iterations < 1:
            raise ValueError("max_iterations must be a positive integer.")
        self.child = resolve_strategy(child)
        self.until = until
        self.max_iterations = max_iterations

    def step(self, session: Run, stage: Stage) -> Union[Stage, Reply]:
        cursor = _current(session, stage)
        iteration = cursor.index + 1
        outcome = _advance(session, self.child, cursor, f"iteration-{iteration}")
        if isinstance(outcome, Stage) or outcome.status != "completed":
            return outcome
        if self.until(outcome.text):
            return outcome
        if iteration >= self.max_iterations:
            session.emit("repeat_limit", iterations=iteration, strategy=self.child.name)
            return Reply("Repeat exhausted its iteration limit.", "failed")
        return Stage("repeat", _Cursor(iteration, outcome.text, len(session.state.history)))
