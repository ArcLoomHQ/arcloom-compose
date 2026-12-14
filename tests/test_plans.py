import unittest
from arcloom import Profile, Stage
from arcloom.contracts import Task
from arcloom_compose import Node, Plan, ProgressGuard


class PlanTests(unittest.TestCase):
    def test_partial_recompute_and_order(self):
        seen = []
        def compute(name):
            return lambda inputs: seen.append(name) or name
        graph = Plan(Node("a", (), compute("a"), parallel_safe=True),
                     Node("b", (), compute("b"), parallel_safe=True),
                     Node("join", ("a", "b"), compute("join")))
        old = graph.run()
        seen.clear()
        new = graph.run(prior=old, changed={"a"})
        self.assertEqual((list(new), seen), (["a","b","join"], ["a","join"]))

    def test_cycle_and_invalid_result(self):
        with self.assertRaises(ValueError):
            Plan(Node("a", ("b",), str), Node("b", ("a",), str))
        with self.assertRaisesRegex(ValueError, "Invalid result"):
            Plan(Node("bad", (), lambda _: 1, validates=lambda value: value > 2)).run()

    def test_stop_stalled_strategy(self):
        class Stuck:
            name = "stuck"
            def step(self, run, stage):
                return Stage("same")
        graph = ProgressGuard(Stuck(), lambda run, stage: stage.name, max_repeats=1)
        result = Profile("guard", strategy=graph).build().run(Task("id", "go"))
        self.assertEqual((result.status, result.answer), ("failed", "no_progress"))
