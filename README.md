# Casebook

Casebook 是面向 AI Agent 的本地测试工程工作台，连接需求、YAML 用例、测试执行和证据报告。

AI Agent 负责理解需求、设计和维护用例，也可以在执行阶段自主分组、准备数据、操作工具和检查结果；Casebook 负责管理测试范围、编排执行、提供已配置的工具能力、保存证据与统计；QA 负责评审用例、判断结果并决定是否写入测试计划。

## 定位与分工

测试资产以文件保存在自己的工程中：需求放在 `docs/requirements/`，用例放在 `releases/`，执行结果和报告分别保存。可通过 Git 进行协作、审查和追踪。

| 角色 | 职责 |
| --- | --- |
| 🧑 QA | 判断需求与风险覆盖，选择执行范围，复核证据，确认正式结果。 |
| 🤖 AI Agent | 生成和维护 YAML；执行时理解共享资料，规划顺序，准备与清理测试数据，逐项验证。 |
| 🧰 Casebook | 浏览、评审、轻量编辑和计划管理；配置与检测 Agent、浏览器和工具；编排批次、保留证据、写入结果和生成报告。 |
| 📐 Schema 与用例技能 | 约束用例结构，指导可独立、可重复执行的测试设计。 |
| 🌿 Git | 管理工程资产的版本与协作，不参与实际执行结果的判断。 |

当前能力需要区分两个阶段：

- **编写用例**：在测试工程中使用能够读写文件的 AI Agent，按工程内的技能和 Schema 生成、补充或重构 YAML。
- **内置 AI 执行**：支持本机 **Codex CLI**、**Qoder CLI** 和 **WorkBuddy Code CLI**，由 Casebook 提供任务和工具桥；浏览器场景使用 **ego lite**，其他场景可绑定已登记的本机回环 HTTP 操作或 pytest 执行器。

Casebook 会参与执行能力的接入和控制。Agent 在本次配置的范围与能力内决定如何检查；不依赖它任意调用本机已安装的其他技能或 MCP 服务。

## 完整工作流程

![Casebook 测试工程闭环](./images/flow.png)

1. 在测试工程中整理需求、环境和执行说明。
2. 让 AI Agent 根据技能和 Schema 生成或维护 YAML 用例。
3. 使用 Casebook 评审用例、标记问题并建立测试计划；也可导出静态 HTML 分发评审。
4. 人工执行，或选择一条/多条用例交给一个 Agent 批次任务。
5. 查看实际观察、截图和逐项结果；采纳 AI 结果后才更新计划，必要时重新执行或重新写入。
6. 完成计划并生成报告，用执行发现继续完善需求和用例。

用例定义和执行证据分开保存：修改用例不会把评审备注、执行状态或 AI 结果写回 YAML。

## 安装

安装已发布的版本：

```bash
python -m pip install casebook
casebook --help
```

开发 Casebook 本身时，在源码仓库中使用可编辑安装，便于 CLI 直接使用当前源码：

```bash
python -m pip install -e .
casebook --version
```

Python 要求为 3.10 或以上。普通评审、编辑、导出和报告不需要 Agent；使用内置 AI 执行还需要可工作的 Codex CLI、Qoder CLI 或 WorkBuddy Code CLI，以及相应的浏览器或工具。当前 AI 执行的进程锁依赖 POSIX 环境。

| 命令 | 用途 |
| --- | --- |
| `casebook init <目录>` | 创建测试工程。 |
| `casebook serve <用例目录>` | 启动本地工作台。 |
| `casebook export <文件或目录>` | 导出可离线打开的 HTML 用例评审页。 |
| `casebook report <执行记录.json>` | 从计划执行记录生成 HTML 测试报告。 |
| `casebook renumber <用例文件>` | 按 YAML 顺序整理用例 ID。 |

## 从 TodoMVC 示例开始

### 1. 创建测试工程

```bash
casebook init my-casebook
cd my-casebook
```

初始化后的主要文件：

```text
my-casebook/
  AGENTS.md
  .agents/skills/casebook-test-cases/SKILL.md
  .casebook/ai.yaml
  .vscode/settings.json
  docs/requirements/todos/
    README.md
    functional-requirements.md
    execution-guide.md
  releases/example/todos.yaml
  schema/test-case-schema.json
```

TodoMVC 示例包含 10 条用例，覆盖创建、输入校验、状态切换、编辑、筛选、删除、批量操作和刷新持久化。演示站点无需登录；访问站点及 AI 服务仍需要相应网络条件。

以上路径属于生成的测试工程。Casebook 源码中的初始化资源只维护在 `casebook/project_template/`，不在仓库根目录保留副本。初始化不附带历史执行数据、本机可执行文件路径或固定的测试过程记录模板。

### 2. 启动工作台并评审

```bash
casebook serve releases/example
```

默认访问地址为 `http://127.0.0.1:8089`。启动后会打开系统默认浏览器；只启动服务可使用：

```bash
cd my-casebook/
casebook serve
```

![Casebook 用例工作台](./images/test-case.png)

- 按文件、优先级、Mark、关键词和计划执行结果浏览用例。
- 展开查看前置条件、步骤、预期结果和标签；点击用例 ID 可以复制。
- 标记问题、记录评审备注，或轻量编辑已有用例并保存到 YAML。
- 新增、删除、拆分或重构用例，继续交给 Agent 修改工程文件。
- 右上角支持 `English` / `中文`，选择保存在当前浏览器中，不翻译用例正文。

### 3. 创建计划并选择执行方式

点击 `Manage plan` 创建或选择测试计划。`Full run` 覆盖当前启动范围；`Retest failed/blocked/deferred` 从已完成计划中选择失败、阻塞或延期用例，新计划从未测试开始。

![Casebook 测试计划](./images/test-plan.png)

**人工执行**：在结果下拉框选择状态，展开后填写实际结果、备注、缺陷和截图。人工修改执行记录后，来源标签更新为 `Manual`（中文为“人工”）。

**AI 执行**：先打开左侧的 `AI settings`（AI 配置），选择 Codex、Qoder 或 WorkBuddy 作为默认 Agent，并确认 Agent 和所需执行能力已连通。初始化的 `.casebook/ai.yaml` 已关联 TodoMVC 用例、需求资料和浏览器目标。

相关说明见[Qoder 和 WorkBuddy 配置](./docs/casebook-instructions.md#qoder-和-workbuddy-配置)和[执行 Agent 状态与操作](./docs/casebook-instructions.md#执行-agent-状态与操作)。

1. 勾选需要执行的用例；`Select all` / “全选”针对当前筛选可见的用例。
2. 点击 `AI execution` / “AI执行”，查看范围和共享资料预览后启动。
3. Agent 在同一个批次会话中理解去重后的需求资料，自主安排顺序、复用兼容状态并逐条提交结果。
4. 在批次结果中查看通过、失败、阻塞或错误、实际观察、逐项核对和截图。
5. QA 决定是否写入计划。可以暂不采纳并再次执行，也可以将已有结果重新写入计划。

![Casebook AI 用例执行流程](./images/AI-execution-process.png)

图中的“保存执行结果”与“写入计划”是两个步骤：批次结果会保留，只有采纳后才成为计划结果。执行错误表示这次任务未产生可用结果，需要排查或重试。

Agent 可以自主准备前置数据，并在取证后清理本次数据、恢复状态。页面已有数据不应直接判为阻塞；断言含义和无关数据仍需保留。

**AI 执行率 = 计划中 AI 来源且通过的用例数 ÷ 计划总用例数 × 100%**。例如 100 条用例中有 30 条由 AI 跑通并写入计划，执行率为 `30.00%`。AI 尝试过但失败、阻塞或出错，不计入跑通数量；`auto: true` 也不代表已经由 AI 执行。

### 4. 完成计划并生成报告

所有计划内用例均有通过、失败、阻塞或延期结果后，在计划抽屉填写环境、测试人员和报告名称，点击 `Complete plan & generate report`。仍有未测试用例时不能完成计划。

报告保存到 `reports/`。已完成计划可再次生成；同名报告覆盖原文件并更新记录。

![Casebook HTML 测试报告](./images/test-report.png)

报告包含计划信息、完成率、执行分布和风险信息。“AI 执行数”统计 AI 来源且通过的用例；执行详情的结果旁展示 AI / 人工来源，展开后显示文件、执行时间、实际结果、缺陷和截图。

也可以从已有执行记录生成报告。以下文件名仅为示例，请替换成本机实际记录：

```bash
casebook report test-runs/run-20261208090000-todos.json --output reports/todos.html
casebook report test-runs/run-20261208090000-todos.json --output reports/todos-zh.html --language zh-CN
```

工作台生成的报告沿用当前界面语言。已经导出的 HTML 不会随服务更新自动变化，需要重新生成。

## 资产与执行记录

| 位置 | 内容 |
| --- | --- |
| `docs/requirements/`、`releases/` | 需求与 YAML 用例定义。 |
| `.casebook/ai.yaml` | 共享的 Agent、资料关联和工具配置。 |
| `.casebook/ai-local.yaml` | 本机路径和凭据环境变量引用，按本机情况单独配置。 |
| `.casebook/marks.json` | 工作台评审标记与备注。 |
| `.casebook/case-batches/`、`case-executions/`、`case-evidence/` | AI 批次进度、执行历史和截图证据，均位于 `.casebook/` 下。 |
| `test-runs/` | 计划快照、正式结果及计划截图。 |
| `reports/` | 从工作台生成的 HTML 测试报告。 |

新计划使用 `schema_version: "2.0"`，将用例快照 `cases` 与执行结果 `results` 分开保存。报告优先读取快照，旧版记录仍可读取。

## 详细说明

- [使用说明与命令](./docs/casebook-instructions.md)
- [AI 配置](./docs/casebook-instructions.md#ai-配置)
- [Agent 批次执行与结果复核](./docs/casebook-instructions.md#agent-批次执行与结果复核)
- [执行技术架构](./docs/casebook-instructions.md#执行技术架构)
- [YAML 用例格式与设计约定](./docs/test-case-format.md)
- [版本更新记录](./CHANGES.md)
