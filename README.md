# arcloom-compose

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
