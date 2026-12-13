import unittest

from arcloom import Profile, Stage
from arcloom.contracts import Limits, Reply, Task
from arcloom_compose import Branch, Repeat, Sequence


class Shorten:
    name = "shorten"

    def step(self, session, stage):
        if stage.name == "start":
            return Stage("shorten", session.task.request)
        return Reply(stage.data[:-1])


class Skip:
    name = "skip"

    def step(self, session, stage):
        return Reply(session.task.request)


class FlowTests(unittest.TestCase):
    def test_only_selected_branch_runs_and_choice_survives_resumption(self):
        requests = []

        def is_long(request):
            requests.append(request)
            return len(request) > 2

        events = []
        flow = Branch(is_long, Shorten(), Skip())
        host = Profile("route", strategy=flow).build(events.append)
        self.assertEqual(host.run(Task("one", "ABC")).answer, "AB")
        self.assertEqual(host.run(Task("two", "A")).answer, "A")
        self.assertEqual(requests, ["ABC", "A"])
        paths = [e.details["path"] for e in events if e.kind == "strategy_step" and e.details["path"]]
        self.assertEqual(paths, [["true"], ["true"], ["false"]])

    def test_each_iteration_starts_fresh_and_can_succeed_on_the_last_attempt(self):
        flow = Repeat(Sequence(Shorten(), Skip()), until=lambda text: len(text) == 1, max_iterations=2)
        result = Profile("shorten", strategy=flow).build().run(Task("one", "ABC"))
        self.assertEqual((result.status, result.answer), ("completed", "A"))
        self.assertEqual(result.strategy_steps, 18)

    def test_iteration_cap_stops_the_pipeline_with_a_failure(self):
        events = []
        flow = Sequence(Repeat(Skip(), until=lambda text: False, max_iterations=2), Shorten())
        result = Profile("cap", strategy=flow).build(events.append).run(Task("one", "ABC"))
        self.assertEqual(result.status, "failed")
        limited = [e.details for e in events if e.kind == "repeat_limit"]
        self.assertEqual(limited, [{"strategy": "skip", "iterations": 2, "path": ["0"]}])
        self.assertFalse(any(e.details.get("strategy") == "shorten" for e in events))

    def test_total_budget_can_stop_a_repeat_before_its_local_cap(self):
        flow = Repeat(Skip(), until=lambda text: False, max_iterations=10)
        host = Profile("short", strategy=flow, limits=Limits(strategy_steps=3)).build()
        result = host.run(Task("one", "ABC"))
        self.assertEqual((result.status, result.strategy_steps), ("strategy_step_limit", 3))

    def test_invalid_iteration_limits_are_rejected(self):
        for limit in (0, -1, 1.5, True):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                Repeat(Skip(), until=bool, max_iterations=limit)
