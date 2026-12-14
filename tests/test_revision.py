import unittest
from arcloom_compose import Node, Plan


class Revisions(unittest.TestCase):
    def test_goal_and_node_version(self):
        actions = []

        def plan(version):
            return Plan(Node("goal", (), lambda _: "request", version=version),
                        Node("evidence", ("goal",), lambda _: "doc"),
                        Node("saved", (), lambda _: actions.append(1) or "v1", write=True))

        first = plan("1").revise()
        second = plan("1").revise(previous=first, changes={"goal": "new_input"})
        third = plan("2").revise(previous=second)
        self.assertEqual(third.history[-1]["reasons"], {"goal": "definition", "evidence": "upstream/goal"})
        self.assertEqual(second.history[-1]["reused"], ("saved",))
        self.assertEqual(actions, [1])
        self.assertEqual(len(first.history), 1)
        self.assertEqual(third.number, 3)

    def test_stale_write_rejected_before_rerunning_ancestors(self):
        calls = []
        graph = Plan(Node("q", (), lambda _: calls.append("q")),
                     Node("save", ("q",), lambda _: calls.append("save"), write=True))
        first = graph.revise()
        with self.assertRaisesRegex(ValueError, "save"):
            graph.revise(previous=first, changes={"q": "new_goal"})
        removed = Plan(Node("q", (), lambda _: 1)).revise(previous=first)
        with self.assertRaisesRegex(ValueError, "save"):
            graph.revise(previous=removed)
        self.assertEqual(calls, ["q", "save"])
