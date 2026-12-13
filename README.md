# arcloom-compose

`Stage("next", data, wait_for="approved")` 会把等待信号逐层传给宿主。恢复时子策略从原阶段继续，保留位置、请求和历史偏移。持久化时把 `arcloom_compose.CHECKPOINT_TYPES` 加入应用的检查点类型白名单。

将独立实现的策略组合在同一次 ArcLoom 运行中。需要 Python 3.9+。假设内核已检出到同级目录，在当前仓库运行以下命令。

```shell
python -m pip install ../arcloom .
python -m unittest discover -s tests -v
```

## 串行和嵌套

```python
from arcloom import Profile
from arcloom.contracts import Reply, Task
from arcloom_compose import Sequence


class Trim:
    name = "trim@1"

    def step(self, session, stage):
        return Reply(session.task.request.strip())


class Upper:
    name = "upper@1"

    def step(self, session, stage):
        return Reply(session.task.request.upper())


host = Profile("format", strategy=Sequence(Trim(), Upper())).build()
result = host.run(Task("demo", "  hello  "))
assert (result.answer, result.strategy_steps) == ("HELLO", 4)
```

`Sequence` 接收一个或多个策略实例，也可传入已安装的 `arcloom.strategies` 入口名。构建组合时解析入口。`Sequence(Trim(), "reflection", Upper())` 需要另行安装 `arcloom-reflection`。

每个子策略从 `Stage("start")` 开始。`completed` 的 `Reply.text` 是下一项的 `Task.request`，`needs_input` 和 `failed` 直接上交。子策略只看到自本次进入以来的历史，根任务保留原请求与全部工具证据。每层调用一次 `step` 都消耗一次 `strategy_steps`，所有层共用模型和工具额度。Trace 的 `path` 从零开始标记位置，例如 `["1", "0"]` 是第二项的第一个子节点。

组合可以继续作为另一个组合的子策略。进度由运行持有，复用一个实例时请将可变数据放入 `Stage.data`。宿主只对整个组合交出的答复运行结束检查。

## 分支与有界重复

`Branch(predicate, when_true, when_false)` 用当前请求选择一个子策略。`Repeat(child, until=predicate, max_iterations=3)` 在每次子策略成功结束后检验文本，未满足条件时用这份文本开始下一次迭代。最后一次仍未达标会发出 `repeat_limit` 并返回 `failed`。全局调度预算可以更早终止运行。

```python
from arcloom import Profile
from arcloom.contracts import Reply, Task
from arcloom_compose import Branch, Repeat


class RemovePrefix:
    name = "remove-prefix@1"

    def step(self, session, stage):
        return Reply(session.task.request.removeprefix("Re: "))


strip_prefix = RemovePrefix()
flow = Branch(
    lambda text: text.startswith("Re: "),
    Repeat(strip_prefix, until=lambda text: not text.startswith("Re: "), max_iterations=3),
    strip_prefix,
)
result = Profile("subject", strategy=flow).build().run(Task("one", "Re: Re: Update"))
assert result.answer == "Update"
```

条件函数接收字符串，建议使用可复现的判断。重复执行的操作应当能安全重做。遇到 `failed` 或 `needs_input`，组合立即交回结果。嵌套执行使用同一条同步调用栈，策略阶段和偏移随当前运行保存。
