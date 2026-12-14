# arcloom-compose

在同一次运行中串联或嵌套独立执行策略，沿用总预算和轨迹路径。

**Python 3.9+** · [版本 0.1.4](pyproject.toml) · [源码](src/) · [ArcLoom 内核](https://github.com/ArcLoomHQ/arcloom) · [Apache-2.0](LICENSE)

## 安装

在 [ArcLoomHQ](https://github.com/ArcLoomHQ) 下检出以下依赖仓库，与本仓库放在同一级目录。安装命令包含下方示例和测试所需的本地组件。

[arcloom](https://github.com/ArcLoomHQ/arcloom)

激活虚拟环境，在本仓库根目录执行。

```shell
python -m pip install ../arcloom .
```

## 快速开始

把上一步的成功答复交给下一步。将以下代码保存到临时目录下的 `demo.py`，用当前环境执行 `python demo.py`。

```python
from arcloom import Profile
from arcloom.contracts import Reply, Task
from arcloom_compose import Sequence

class Mark:
    name = "mark@1"
    def step(self, session, stage):
        return Reply(session.task.request + "!")

result = Profile("demo", strategy=Sequence(Mark(), Mark())).build().run(Task("q", "ok"))
print(result.answer)
```

预期输出

```text
ok!!
```

## 使用说明

### 显式依赖和无进展检测

`Plan(Node(...), ...)` 按依赖生成执行层。输入与输出分别用 accepts、validates 校验，同一层全部显式标记 parallel_safe 才并发。`plan.run(prior=old, changed={"a"})` 只重算指定节点及下游，应用需确认输入版本、保留原计划，写入节点须经业务确认再重跑。`ProgressGuard` 在连续相同的阶段指纹超过 max_repeats 后返回 no_progress，指纹只能使用已脱敏的可序列化数据。

`Stage("next", data, wait_for="approved")` 会把等待信号逐层传给宿主。恢复时子策略从原阶段继续，保留位置、请求和历史偏移。持久化时把 `arcloom_compose.CHECKPOINT_TYPES` 加入应用的检查点类型白名单。

将独立实现的策略组合在同一次 ArcLoom 运行中。需要 Python 3.9+。假设内核已检出到同级目录，在当前仓库运行以下命令。

### 串行和嵌套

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

### 分支与有界重复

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

使用 `first = plan.revise()` 保留第一次结果，`next_plan.revise(previous=first, changes={"query": "goal_changed"})` 根据目标变化、节点 `version` 和依赖关系向下游传播失效原因。`history` 记录每次变更、移除、复用和已完成节点。标记 `write=True` 的旧写节点若需重做，在执行任何节点前拒绝，先核对旧回执。节点版本由作者更新，首次写入中途崩溃时仍需持久幂等存储。[修订与防重复测试](tests/test_revision.py)

## 测试与验证

在仓库根目录运行[测试用例](tests/)。

```shell
python -m unittest discover -s tests -v
```

上面的快速示例和回归测试不需要远程模型凭据。提交问题时请附上 Python 版本、最小输入和预期结果，并删去本地凭据与用户数据。

## 许可证

本项目采用 [Apache License 2.0](LICENSE)，SPDX 标识为 `Apache-2.0`。
