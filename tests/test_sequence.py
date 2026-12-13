import unittest

from arcloom import Plugin, Profile, Stage
from arcloom.contracts import Decision, Feedback, FinishCheck, Limits, Reply, Task, Tool, ToolCall, ToolSpec
from arcloom.loops import ToolLoop
from arcloom_compose import Sequence


class Trim:
    name = "trim@1"

    def step(self, session, stage):
        return Reply(session.task.request.strip())


class Upper:
    name = "upper@1"

    def step(self, session, stage):
        if stage.name == "start":
            return Stage("render", session.task.request.upper())
        return Reply(stage.data)


class SequenceTests(unittest.TestCase):
    def test_wait_propagates_through_nested_composition(self):
        class Approve:
            name = "approve"

            def step(self, session, stage):
                if stage.name == "start":
                    return Stage("approved", session.task.request, wait_for="approved")
                return Reply(stage.data + session.event["suffix"])

        flow = Sequence(Trim(), Sequence(Approve(), Upper()))
        host = Profile("approval", strategy=flow).build()
        task = Task("id", "  picked  ")
        waiting = host.run(task)
        self.assertEqual(waiting.status, "waiting")
        self.assertEqual(waiting.checkpoint.stage.wait_for, "approved")
        result = host.run(task, resume=waiting.checkpoint, event={"kind": "approved", "suffix": "!"})
        self.assertEqual(result.answer, "PICKED!")
        self.assertEqual(result.strategy_steps, 14)

    def test_nested_sequence_preserves_child_stage_and_resets_between_runs(self):
        events = []
        host = Profile("nested", strategy=Sequence(Trim(), Sequence(Upper()))).build(events.append)
        for text in ("  first ", "second  "):
            events.clear()
            result = host.run(Task("id", text))
            self.assertEqual(result.answer, text.strip().upper())
            self.assertEqual(result.state.task.request, text)
            self.assertEqual(result.strategy_steps, 8)
            self.assertEqual({event.run_id for event in events}, {result.run_id})
            steps = [e.details for e in events if e.kind == "strategy_step"]
            self.assertEqual([item["strategy_step"] for item in steps], list(range(1, 9)))
            self.assertEqual(steps[-1]["path"], ["1", "0"])
            self.assertEqual(steps[-1]["stage"], "render")

    def test_input_required_and_failure_stop_the_chain(self):
        class Stop:
            name = "stop"

            def step(self, session, stage):
                return Reply("stop here", status)

        for status in ("needs_input", "failed"):
            profile = Profile("stop", strategy=Sequence(Stop(), Upper()))
            result = profile.build().run(Task("id", "request"))
            self.assertEqual((result.status, result.answer, result.strategy_steps), (status, "stop here", 2))

    def test_final_check_retries_only_last_stage_and_plugins_close_once(self):
        records = []

        def setup(ctx):
            records.append("open")
            ctx.on_close(lambda: records.append("close"))

        def check(state, reply):
            records.append(reply.text)
            if not state.history:
                return Feedback("retry")

        profile = Profile(
            "checked", strategy=Sequence(Trim(), Upper()),
            plugins=(Plugin("resource", "1", setup),), finish_checks=(FinishCheck("once", check),),
        )
        result = profile.build().run(Task("id", "  test  "))
        self.assertEqual(records, ["open", "TEST", "TEST", "close"])
        self.assertEqual(result.strategy_steps, 8)

    def test_two_tool_loops_share_limits_but_each_reads_its_own_observations(self):
        class Lookup:
            name = "lookup"

            def decide(self, context):
                if not context.history:
                    return Decision(ToolCall("read", {}))
                return Decision(Reply(context.task.request + "!"))

        tool = Tool(ToolSpec("read", "", ()), "1", lambda args, invocation: {"found": True})
        for limits, status, steps, calls in (
            (Limits(), "completed", 4, 2),
            (Limits(tool_actions=1), "tool_limit", 3, 1),
            (Limits(steps=2), "step_limit", 2, 1),
            (Limits(strategy_steps=4), "strategy_step_limit", 2, 1),
        ):
            with self.subTest(status=status):
                profile = Profile(
                    "pair", Lookup(), (tool,), limits=limits,
                    strategy=Sequence(ToolLoop(), ToolLoop()),
                )
                result = profile.build().run(Task("id", "input"))
                self.assertEqual((result.status, result.steps, result.tool_calls), (status, steps, calls))
                self.assertEqual(len(result.state.history), calls)
                if status == "completed":
                    self.assertEqual(result.answer, "input!!")
                else:
                    self.assertIsNone(result.answer)

    def test_empty_sequence_is_rejected(self):
        with self.assertRaises(ValueError):
            Sequence()
