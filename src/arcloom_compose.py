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


@dataclass(frozen=True)
class Node:
    name: str
    needs: tuple
    execute: Callable
    accepts: Callable = lambda values: True
    validates: Callable = lambda result: True
    parallel_safe: bool = False
    version: str = "1"
    write: bool = False

    def __post_init__(self):
        if not self.version or (self.write and self.parallel_safe):
            raise ValueError("Expected a version and serial writes")


@dataclass(frozen=True)
class Revision:
    number: int
    signatures: dict
    values: dict
    history: tuple


class Plan:
    """Deterministic DAG. Parallel nodes must be explicit, independent reads."""

    def __init__(self, *nodes):
        self.nodes = {n.name: n for n in nodes}
        if not nodes or len(self.nodes) != len(nodes) or any(not n.name for n in nodes):
            raise ValueError("Expected unique named nodes")
        remaining = set(self.nodes)
        self.levels = []
        while remaining:
            level = [n for n in nodes if n.name in remaining and set(n.needs) <= self.nodes.keys() - remaining]
            if not level:
                raise ValueError("Missing dependency or cycle")
            self.levels.append(level)
            remaining -= {n.name for n in level}

    def revise(self, *, previous=None, changes=None, workers=2, signal=None):
        """Reuse prior results, invalidate downstream reads and fail closed on stale writes."""
        changes = dict(changes or {})
        if not changes.keys() <= self.nodes.keys() or any(
                not isinstance(reason, str) or not reason.strip() for reason in changes.values()):
            raise ValueError("Expected a reason per changed node")
        signatures = {n.name: (n.version, tuple(n.needs), n.write) for n in self.nodes.values()}
        old = previous.signatures if previous else {}
        prior = previous.values if previous else {}
        history = previous.history if previous else ()
        number = previous.number + 1 if previous else 1
        invalid = dict(changes)
        writes = {key for record in history for key in record["writes"]}
        for level in self.levels:
            for n in level:
                if n.name not in prior:
                    invalid.setdefault(n.name, "new")
                elif signatures[n.name] != old.get(n.name):
                    invalid.setdefault(n.name, "definition")
                parents = tuple(k for k in n.needs if k in invalid)
                if parents:
                    invalid.setdefault(n.name, "upstream/" + ",".join(parents))
                if n.name in invalid and n.name in writes:
                    raise ValueError(f"Reconcile prior write before replanning: {n.name}")
        values = self.run(workers=workers, prior=prior, changed=invalid, signal=signal)
        record = {"revision": number, "reasons": invalid, "completed": tuple(values),
                  "removed": tuple(sorted(set(old) - set(signatures))),
                  "reused": tuple(k for k in values if k not in invalid),
                  "writes": tuple(k for k in invalid if self.nodes[k].write)}
        return Revision(number, signatures, values, (*history, record))

    def run(self, *, workers=2, prior=None, changed=(), signal=None):
        from concurrent.futures import ThreadPoolExecutor
        from copy import deepcopy

        invalid = set(changed)
        if not invalid <= self.nodes.keys():
            raise ValueError("Unknown changed node")
        values = {}
        def execute(node):
            if signal:
                signal.check()
            inputs = {key: deepcopy(values[key]) for key in node.needs}
            if not node.accepts(inputs):
                raise ValueError(f"Invalid input to {node.name}")
            if prior is not None and node.name in prior and node.name not in invalid:
                result = deepcopy(prior[node.name])
            else:
                result = node.execute(inputs)
            if not node.validates(result):
                raise ValueError(f"Invalid result from {node.name}")
            return result

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for level in self.levels:
                for node in level:
                    if invalid.intersection(node.needs) or (prior is not None and node.name not in prior):
                        invalid.add(node.name)
                if all(node.parallel_safe for node in level):
                    results = list(pool.map(execute, level))
                else:
                    results = [execute(node) for node in level]
                values.update((node.name, result) for node, result in zip(level, results))
        return values


class ProgressGuard:
    """Stop repeated states in one strategy, keeping comparable history in Stage.data."""

    def __init__(self, strategy, fingerprint, max_repeats=2):
        if type(max_repeats) is not int or max_repeats < 1:
            raise ValueError("Expected a positive repeat limit")
        self.strategy = resolve_strategy(strategy)
        self.fingerprint = fingerprint
        self.max_repeats = max_repeats
        self.name = f"progress@1/{self.strategy.name}/{max_repeats}"

    def step(self, session, stage):
        inner, last, count = stage.data if stage.name == "progress" else (Stage("start"), None, 0)
        result = session.step_child(self.strategy, replace(inner, wait_for=None), request=session.task.request,
                                    slot="guard", history_start=0)
        if isinstance(result, Reply):
            return result
        value = self.fingerprint(session, result)
        count = count + 1 if value == last else 1
        if count > self.max_repeats:
            session.emit("progress_stalled", repeats=count)
            return Reply("no_progress", "failed")
        return Stage("progress", (result, value, count), wait_for=result.wait_for)
