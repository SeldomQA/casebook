# Casebook 使用说明

本文面向 Casebook 1.0.0，介绍测试工程组织、用例维护、计划执行、AI 配置和证据报告。[README](../README.md) 提供定位与快速体验，[用例格式规范](test-case-format.md) 说明 YAML 字段和设计约定。

文中的 `AGENTS.md`、`.agents/`、`schema/`、`docs/requirements/` 和 `releases/` 均相对于 `casebook init` 生成的测试工程。Casebook 源码中的初始化资源集中在 `casebook/project_template/`。

## 测试工程与职责边界

| 阶段 | Agent / QA | Casebook |
| --- | --- | --- |
| 用例设计 | Agent 读取需求，生成、补充和重构 YAML；QA 判断风险覆盖。 | 提供工程模板、用例技能和 Schema，展示与编辑用例。 |
| 执行准备 | QA 选择计划和用例；Agent 理解需求并准备所需数据。 | 解析共享资料，固定本次范围，检测配置并创建批次。 |
| 实际执行 | Agent 自主分组、选择顺序、调用可用能力、观察结果并清理恢复。 | 提供工具桥、已配置的执行器和证据记录，控制任务生命周期。 |
| 结果落地 | QA 复核，决定是否写入计划；也可以直接人工执行并保存。 | 保存执行历史，将采纳结果写入计划，统计并生成报告。 |

生成用例可以使用不同的文件型 Agent。当前内置 AI 执行适配的是 Codex CLI，浏览器执行使用 ego lite；HTTP 和 pytest 是独立的已登记执行能力。不要把“可让其他 Agent 写 YAML”理解为 Casebook 已能直接启动所有 Agent。

## 创建工程与启动工作台

```bash
casebook init my-casebook
cd my-casebook
casebook serve releases/example
```

初始化提供 TodoMVC 的 10 条示例用例、需求背景、功能规则、执行说明和共享 AI 配置，不提供登录示例或测试过程记录技能、模板。

服务默认绑定 `127.0.0.1:8089`，启动成功后打开系统默认浏览器：

```bash
casebook serve releases/example --port 8090
casebook serve releases/example --no-open
casebook serve releases/example --no-watch
```

在工程根目录执行命令，`serve` 的目录参数相对该目录。可以传入多个目录；省略时默认扫描 `releases`。不存在、越界或非目录的目标会在启动前被拒绝。

初始化已存在的工程时，默认跳过已有文件；`casebook init my-casebook --force` 会覆盖当前脚手架包含的同名文件，不会自动删除旧版本额外生成的文件。使用前先保存自己的修改。

## 使用 AI Agent 生成用例

在测试工程中，将需求、用例技能、Schema 和已有用例交给 Agent。用例生成不依赖工作台内的执行 Agent 配置。

| 输入 | 作用 |
| --- | --- |
| `AGENTS.md` | 工程约定与技能入口。 |
| `.agents/skills/casebook-test-cases/SKILL.md` | 测试设计、准备与清理、关联关系和批次执行约定。 |
| `schema/test-case-schema.json` | 字段、类型、枚举和 ID 格式。 |
| `docs/requirements/` | 产品背景、功能规则、环境与执行能力要求。 |
| `releases/` | 已有用例及新用例的写入位置。 |

例如：

```text
请阅读 AGENTS.md、.agents/skills/casebook-test-cases/SKILL.md、
schema/test-case-schema.json、docs/requirements/todos/ 下的需求，
以及 releases/example/todos.yaml。

评审当前覆盖范围，说明缺失场景，并按需求补充用例到 releases/todos/。
保留已有 ID，避免重复场景。前置数据应可准备，测试数据应可识别并可清理。
每项预期结果都要可以独立核对，不添加 Schema 之外的字段。
```

`releases/example/` 留给脚手架示例，真实需求使用自己的需求或版本目录。不要把执行结果、截图路径或 AI 来源写进用例 YAML。

## 用例评审与计划归属

- 按文件浏览，用关键词、优先级、Mark 和执行结果筛选。
- 点击用例 ID 复制；把准确 ID 交给 Agent 修改可以减少歧义。
- 展开查看前置条件、步骤、预期结果和标签。标签位于详情卡片中，仍参与搜索和筛选。
- 评审标记和备注保存在 `.casebook/marks.json`，不修改用例正文。
- Edit 用于轻量编辑已有用例；保存时检测文件是否在编辑期间被修改。
- 新增、删除、拆分和重构用例，由 Agent 或编辑器修改 YAML 后刷新查看。

`Plans` 列显示用例所属计划。没有选择执行计划时，可以在 Edit 抽屉中通过 `Add to plan` 把已有 YAML 用例加入一个进行中的计划；这个操作不创建 YAML 用例。加入后在该计划中从未测试开始。

计划执行期间新增到 YAML 的用例不会自动进入既有计划，需要明确加入。选择计划后隐藏 Edit；已完成计划不接受结果修改或新增用例。

右上角可以切换 `English` / `中文`。语言保存在浏览器中，仅翻译界面标签；切换时保留当前未保存的评审、执行和计划表单内容。

## 用例 ID 重排

```bash
casebook renumber releases/example/todos.yaml
```

按文件中出现的顺序重排。同一文件可以有多个前缀，每个前缀以首次出现的编号和位数为起点独立编号。CLI 处理 YAML 并输出映射；需要同步当前计划的引用时使用工作台 `ID sorting`，它会迁移评审标记及当前进行中计划的范围和已有结果。

工作台重排只迁移计划原本包含的用例，不会把其他用例自动加入计划；已完成计划禁用重排。维护已有用例时尽量保留 ID，只有确实需要整理编号时才重排。

## 导出离线评审页
静态导出用于分发用例和收集评审意见，与测试计划执行报告分别生成：

```bash
casebook export releases/example
casebook export releases/example/todos.yaml
casebook export releases/example --output todos-review.html --language zh-CN
casebook export releases/example --tag smoke --priority P0
```

![Casebook 静态用例评审页](../images/test-case-html.png)

- 目录导出聚合为一个 HTML，默认名称为 `casebook-<目录名>.html`；单文件默认导出为同目录同名 `.html`。
- `--tag` 和 `--priority` 支持重复传入或逗号分隔，控制导出的用例范围。
- 导出页提供搜索、筛选、展开/收起、Mark 与备注。用例标签及图标显示在展开详情的预期结果下方，文件级标签保留在文件信息中。
- Mark 和备注保存在该浏览器的本地存储中；`Export review notes` 下载 JSON。它们不会自动同步到工作台的评审文件。
- 静态评审页不写入测试计划，也不提供 AI 执行。需要执行统计和证据报告时使用 `serve` 和 `report`。

## 测试计划与用例执行

点击 `Manage plan`，创建或选择一个有名称的计划。计划绑定当前 `serve` 的启动范围；相同浏览器会按该范围记住所选计划，失效时自动清理选择。

| 模式 | 范围与初始结果 |
| --- | --- |
| `Full run` | 当前启动范围内的用例，初始均未测试。 |
| `Retest failed/blocked/deferred` | 从已完成的来源计划中选择失败、阻塞、延期用例，新计划不继承旧结果。 |

选择进行中的计划后，可以人工设置结果，或勾选用例发起 [AI 批次执行](#agent-批次执行与结果复核)。人工编辑实际结果、备注、缺陷或截图后，来源更新为 `Manual` / “人工”；重新写入 AI 结果后更新为 `AI`。

| 结果 | 含义 |
| --- | --- |
| `passed` | 已执行且预期结果通过。 |
| `failed` | 已观察到与预期不符的结果。 |
| `blocked` | 缺少必要条件、权限、能力或证据，无法完成验证。 |
| `deferred` | 明确延期到后续验证。 |
| `untested` | 尚无正式执行结果。 |

所有计划内用例都必须有通过、失败、阻塞或延期结果，才能完成计划。AI 批次结束不等于计划完成；尚未写入计划的候选结果不会改变计划统计。

执行统计卡片展示数量和占计划总用例数的百分比，保留两位小数。AI 执行率采用以下口径：

```text
AI 执行率 = 计划内 AI 来源且通过的用例数 / 计划总用例数 × 100%
```

AI 失败、阻塞、执行错误或仅设置 `auto: true` 均不计入跑通数量。AI 来源标签表示结果由谁产生，不代表该结果一定通过。

## AI 配置

![](../images/AI-settings.jpg)

左侧 `AI settings` / “AI 配置”包含默认执行 Agent、执行浏览器、需求目录和可复用工具。各模块的新增、编辑使用独立弹窗；保存后返回原模块，取消或关闭放弃当前草稿。

AI 配置和执行接口要求本机回环、同源访问，建议使用默认的 `127.0.0.1` 地址。改变服务监听地址并不意味着远程客户端可以调用这些接口。

### 共享配置与本机配置

| 文件 | 内容 |
| --- | --- |
| `.casebook/ai.yaml` | 默认 Agent、共享工具定义、环境地址、需求目录和用例资料关联。 |
| `.casebook/ai-local.yaml` | 本机可执行文件路径、测试执行入口和凭据环境变量引用。 |

初始化的 TodoMVC 配置可直接作为浏览器用例的参考：

```yaml
version: 1
default_agent: codex-local
agents:
  codex-local:
    enabled: true
    label: Codex CLI
    adapter: codex
requirements_dir: docs/requirements/todos
contexts:
  - id: todomvc
    case_paths: [releases/example/todos.yaml]
    browser_url: https://demo.playwright.dev/todomvc/#/
    required:
      - docs/requirements/todos/README.md
      - docs/requirements/todos/functional-requirements.md
      - docs/requirements/todos/execution-guide.md
```

`case_paths` 匹配用例文件路径。每个文件只能命中一条资料规则；多条匹配会报错。

- `required`：工程根目录相对路径，文件缺失时不能启动。
- `reference`：工程根目录相对路径，可选文件缺失时跳过。
- `requirements`：相对于 `requirements_dir` 的文档路径，只拼接一次，不要再重复目录前缀。
- 配置了需求目录后，会尝试补充该目录中的 `README.md` 及对应用例路径的 `.md` 作为可选资料。

上下文使用 UTF-8 Markdown / 文本文件，读取有大小上限；一个用例任务的资料总量最多 128 KiB。批次会再去重，合并清单最多 1 MiB。背景、规则与环境说明应适量共享，具体断言保留在用例中。

### 执行 Agent 状态与操作

打开 **AI 配置 → 执行 Agent**，每个已启用的 Agent 都会显示自己的检测结果。新增时选择 CLI，Casebook 自动建议名称和项目内唯一的标识，例如 `qoder-cn-local`。标识可以自定义，以小写字母开头，最多 64 位，仅使用小写字母、数字、下划线和短横线。保存后标识固定。

| Agent 状态 | 界面提示 | 操作按钮 |
| --- | --- | --- |
| 未安装 | 🔴 未检测到 CLI | 下载安装、指定路径 |
| 已安装，未登录 | 🟠 等待登录授权 | 登录授权 |
| 已安装，版本不兼容 | 🟠 版本过低 | 查看升级方式 |
| 已登录，额度不足 | 🟠 使用额度不足 | 查看额度 |
| 网络异常 | 🔴 连接失败 | 重新检测 |
| 正常可用 | 🟢 已连通 | 重新检测 |
| 已停用 | ⚪ 已停用 | 启用 |

- **检测**　检测期间显示“正在检查…”。先验证可执行文件和所需参数，再在临时目录发起一次禁用工具的真实请求，收到预期回复才显示“已连通”。请求可能消耗额度。成功结果缓存 120 秒，失败结果缓存 45 秒，点击“重新检测”可刷新。停用项不发起请求。
- **安装与升级**　点击按钮查看官方说明或复制安装命令。Casebook 不会自动下载安装或弹出授权页。找不到 CLI、文件不可执行或程序不匹配时均可指定本机绝对路径。路径只写入 `.casebook/ai-local.yaml`，清空后恢复自动查找。版本是否兼容取决于所需的 CLI 参数。
- **授权与额度**　点击“登录授权”复制命令，在本机终端执行并按 CLI 提示完成授权。登录凭据由 CLI 管理。仅在服务明确返回额度不足时显示额度提示，“查看额度”提供对应账号的查询入口或命令。处理后在弹窗中点“重新检测”。
- **连接失败**　超时、网络不可达、回复格式异常及其他未识别错误均归入此项。将鼠标悬停在状态上可查看版本和检测代码。

### Qoder 和 WorkBuddy 配置

只使用国内版时，选择 `qoder-cn`，自动查找 `qoderclicn` 或 `qodercn`，也可设置 `QODER_CN_BIN`。已有的 `qoder` 配置仍兼容国内版。

使用 Qoder 时，在 AI 配置中新增 Agent，将 `Agent CLI` 设为 `qoder` 并选为默认 Agent。也可编辑 `.casebook/ai.yaml`：

```yaml
version: 1
default_agent: qoder-local
agents:
  qoder-local:
    enabled: true
    label: Qoder CLI
    adapter: qoder
```

保留项目中已有的 contexts、tools 等其他配置。Casebook 自动从 PATH 查找 `qoder`、`qodercli`、`qoderclicn` 或 `qodercn`，也会检查 `~/.local/bin`，并支持启动 Casebook 时设置 `QODER_BIN`。Qoder CN CLI 1.1.111 的安装命令名为 `qoderclicn`。本机路径可在 `.casebook/ai-local.yaml` 中指定：

```yaml
agents:
  qoder-local:
    executable: /absolute/path/to/qoder
```

先在终端完成 Qoder 登录，再在 AI 配置中检查连通性；也支持环境变量 `QODER_PERSONAL_ACCESS_TOKEN`，不要将令牌写入共享配置。安装检查会核验所需 CLI 参数，旧版缺少隔离参数时会返回 `unsupported_cli`。

Qoder 使用 [headless 模式](https://docs.qoder.com/cli/run-in-scripts) 和 [MCP 工具限制](https://docs.qoder.com/cli/mcp-reference)：关闭内置工具，仅装载当前任务的 Casebook 网关。最终 JSON 由 Casebook 校验，用例结果仍需复核后采纳。

**WorkBuddy 使用独立的 CodeBuddy CLI 执行任务。** 桌面端登录后，Casebook 单独启动的进程仍可能需要授权。按[官方安装说明](https://www.codebuddy.cn/docs/cli/installation)安装 CLI，或按下列方式在本机单独安装并启动它（需要 Node.js 和 npm）。

```bash
npm install --prefix "$HOME/.local/share/casebook/workbuddy-cli" @tencent-ai/codebuddy-code
"$HOME/.local/share/casebook/workbuddy-cli/node_modules/.bin/codebuddy"
```

按账号所属站点完成浏览器授权。已有 `workbuddy-local` 时直接沿用。首次配置可在 AI 配置中新增 Agent，标识填 `workbuddy-local`，名称填 `WorkBuddy`，类型选 `workbuddy`，勾选默认 Agent。

Casebook 优先自动查找独立 CLI，再尝试桌面端随附版本。也可以通过“编辑”或项目的 `.casebook/ai-local.yaml` 为这个标识指定独立 CLI 的绝对路径。请把示例中的用户名换成本机用户名，保留其他配置。

```yaml
agents:
  workbuddy-local:
    executable: /Users/你的用户名/.local/share/casebook/workbuddy-cli/node_modules/.bin/codebuddy
```

重新打开 AI 配置，若仍显示上次的失败结果，点击对应操作中的“重新检测”。本机路径优先于 `WORKBUDDY_BIN` 和自动发现的桌面随附 CLI。独立 CLI 使用自己的登录状态，任务上下文和决策由 CLI 管理。Casebook 关闭内置工具，只提供当前任务的 MCP 网关，并独立核对工具回执。

### Codex 与 ego lite 检测

Codex 需要已经能在本机正常调用并完成登录。安装检查确认版本和所需 CLI 能力；连接检查会请求固定响应，不执行业务用例。

ego lite 默认通过本机配置、`EGO_BROWSER_BIN`、PATH 中的 `ego-browser` 查找。可在界面填写绝对路径，保存在本机配置中；留空恢复自动查找。Agent 的路径覆盖可以在本机配置的 `agents.<Agent ID>.executable` 中设置。

```yaml
agents:
  codex-local:
    executable: /absolute/path/to/codex
browser:
  executable: /absolute/path/to/ego-browser
```

上例路径需要替换为本机实际路径。连接检查使用独立空白浏览器任务，完成后关闭，不访问现有登录站点。连接成功只证明能力可用，不证明某条业务用例通过。

实际执行时，ego lite 复用浏览器资料与站点登录态，并使用本次任务页面。新页面不等于隔离的站点存储；Agent 需要观察基线、准备数据并保留无关数据。

## Agent 批次执行与结果复核

[README 中的执行流程图](../README.md#从-todomvc-示例开始)展示用户操作；下面说明运行与结果规则。

1. 选择进行中的计划，勾选一条或多条用例。全选只针对当前筛选可见用例。
2. 点击“AI执行”，查看本次用例、关联资料和执行目标预览。一次批次可选择 1–100 条用例。
3. Casebook 校验预览是否过期，申请项目执行锁，去重共享资料后创建一个 Agent 会话。
4. Agent 自主分组并选择顺序，通过 Casebook 提供的浏览器或登记工具准备状态、执行操作和观察结果。
5. 每条用例独立提交实际结果和按预期结果顺序核对的 `matched`、`mismatched` 或 `unverified` 观察，引用本批次记录的兼容证据。
6. QA 检查结果、截图和逐项证据，选择写入计划、暂不采纳或重新执行。

浏览器、工具和结果提交都通过本次任务的工具桥。执行不要求 Agent 继承用户任意已安装的其他技能、MCP 或 shell 能力；可用能力由 Casebook 的实现和配置提供。

### 结果与任务状态

| 类型 | 含义与处理 |
| --- | --- |
| 排队、执行中 | 任务生命周期，不是用例结论。 |
| 通过、失败、阻塞 | 可供 QA 复核的业务候选结果。没有真实证据时不能声称通过。 |
| 执行错误、中断、未执行 | 本次执行未产生可用结果，需要排查、重试或人工补充执行。 |
| 已写入计划 | QA 已采纳某次结果，与该次结果是否通过分别展示。 |

Casebook 不强制先采纳或拒绝旧结果才能重跑。历史结果保留；已经写入或曾不采纳的候选仍可以再次写入，覆盖计划中的当前状态和实际结果。重新写入会核对计划仍在进行中、用例定义和执行环境是否匹配，不匹配时需要重新执行。

通过、失败和阻塞都可以按需写入，不要求为了继续执行而采纳阻塞结果。执行错误没有可用候选时不能当作通过写入。

### 数据准备与中断

前置条件交给执行者准备。Agent 可以在本次授权范围内创建临时数据、复用兼容状态、按基线判断变化，并在取证后清理恢复。仅因当前页面已有待办、记录数量不同或不是空列表，不应直接停止；若确实无法建立必要条件，应说明已尝试的方法和缺少的能力。

项目同一时刻只运行一个 AI 执行任务。支持停止批次；已提交的用例结果作为检查点保留。服务或 Agent 中断后会识别失去执行锁的任务，不会将它们当作通过，也不会自动重放结果未知的工具操作。

## 可复用工具与诊断

TodoMVC 示例默认使用浏览器，不附带示例 API 工具。只在需要时登记自己的 HTTP 操作或测试入口。

### HTTP 工具

下例是自定义订单接口的共享配置，不是 TodoMVC 自带服务。需要先准备自己的本机服务与对应 YAML 用例：

```yaml
version: 1
default_agent: codex-local
agents:
  codex-local:
    adapter: codex
environments:
  orders-local:
    base_url: http://127.0.0.1:8091
tools:
  orders:
    kind: http
    environment_ref: orders-local
    operations:
      lookup:
        method: GET
        path: /api/orders/{number}
        parameters: {number: string}
        expected_status: 200
        response_fields: [status]
contexts:
  - case_paths: [releases/orders/orders.yaml]
    case_tools:
      TC_ORDERS_001:
        tool_id: orders
        operation_id: lookup
        inputs: {number: demo-001}
```

操作在已登记的本机回环地址上执行，参数名称和类型、路径及保留的响应字段需要显式定义。写操作必须声明 `effect: write`；准备度诊断只允许 HTTP 读操作。不要把凭据直接写进地址或共享配置。

需要凭据时，在操作中用 `credential_ref` 命名引用，在本机配置的 `credentials` 中映射到环境变量名；变量由启动 Casebook 的进程提供。HTTP 工具不会自动继承浏览器 Cookie。

### pytest 执行器

在共享配置的 `tools` 中登记执行器，并通过相应 `contexts[].case_tools` 关联实际用例 ID。以下为配置片段：

```yaml
tools:
  api-tests:
    kind: runner
    entrypoint_ref: api-tests
contexts:
  - case_paths: [releases/api/health.yaml]
    case_tools:
      TC_API_001: api-tests
```

对应本机配置如下，路径和节点 ID 应按实际工程填写：

```yaml
entrypoints:
  api-tests:
    python: /absolute/path/to/.venv/bin/python
    target: tests/test_health.py
    expected_tests: [tests/test_health.py::test_health]
```

执行器运行已有测试，解析 JUnit 和收集记录，核对预期测试、跳过和预期失败情况，不把“命令退出码为 0”直接当作所有业务用例通过。

Agent/工具的完整诊断会验证实际调用及独立回执。诊断状态保存在 `.casebook/executions.sqlite3`，资料和回执在 `.casebook/diagnostics/`。连通、安装检查和业务执行结论是不同层次的信息。

`casebook ai --help` 可查看本机诊断辅助命令；日常用例执行使用工作台入口。若诊断中断后保留了未释放状态，先确认相关进程和操作已经停止，再按提示使用 `casebook ai acknowledge-interruption` 处理，避免重复启动尚未结束的操作。

## 执行技术架构

![Casebook AI 执行技术架构](../images/AI-execution-technical-architecture.png)

1. Web UI 通过本地 API 提交选择与预览指纹，并轮询批次状态。
2. Python 服务通过 `CaseBatches` 管理执行锁与批次，通过 `AgentBatch` 生成去重资料清单并保存逐用例检查点。
3. `CodexAdapter` 启动 Codex CLI 子进程；本批次通过 MCP 的 `batch_action` 工具与 Casebook 交互。
4. MCP 子进程使用关联请求 ID 的原子 JSON 文件请求/响应，Casebook 再分发到 `BrowserSession`、HTTP 操作或 pytest 执行器。浏览器路径由配置解析，实际页面动作通过 `ego_step.js` 完成。
5. 工具返回实际观察与证据 ID。Agent 提交候选后，Casebook 校验逐项结果及证据所属目标，再保存执行记录。
6. QA 显式写入时，`CaseExecution.review` 更新计划结果；报告从计划的快照与正式结果生成。

浏览器的共享登录态由 ego lite 提供，具体动作由 Agent 决策并通过 Casebook 适配层调用。Casebook 参与工具接入、范围控制、过程状态和证据管理。

## 项目状态文件

```text
.casebook/
  ai.yaml                   共享 AI 配置
  ai-local.yaml             本机路径与凭据引用
  marks.json                工作台评审标记与备注
  case-batches/             AI 批次状态、资料清单与任务文件
  case-executions/          AI 结果及历史记录
  case-evidence/            AI 浏览器截图
  executions.sqlite3        诊断状态与事件
  diagnostics/              诊断资料、回执与报告

test-runs/
  run-*.json                计划、用例快照与正式结果
  screenshots/<run-id>/     计划关联截图

reports/                    工作台生成的 HTML 报告
```

新计划文件使用 `schema_version: "2.0"`。下面是核心字段示意，不代表已经执行的真实记录：

```json
{
  "schema_version": "2.0",
  "run": {
    "id": "run-20261208090000-todos",
    "name": "TodoMVC 验证",
    "status": "in_progress",
    "mode": "full",
    "scope": ["releases/example"],
    "case_scope": ["releases/example/todos.yaml#TC_TODOMVC_001"]
  },
  "cases": {
    "releases/example/todos.yaml#TC_TODOMVC_001": {
      "file_path": "releases/example/todos.yaml",
      "id": "TC_TODOMVC_001",
      "title": "新增一条未完成待办",
      "priority": "P0",
      "type": "functional"
    }
  },
  "results": {
    "releases/example/todos.yaml#TC_TODOMVC_001": {
      "status": "passed",
      "execution_source": "ai",
      "actual_result": "本次临时待办出现，输入框清空，计数按基线增加 1。",
      "notes": "",
      "defects": [],
      "screenshots": []
    }
  }
}
```

`run.case_scope` 固定计划范围，不限制 Agent 的实际检查顺序。`cases` 保存轻量快照，`results` 保存正式结果；报告优先读快照。旧版缺少快照的记录仍可读取，并从当前 YAML 补充信息。

AI 批次记录与计划 JSON 分开保存。仅有批次候选、截图或连通检查，不会自动改变计划结果。分享工程时按需选择资料，注意本机配置、业务数据与截图的可见范围。

## HTML 测试报告

从计划抽屉生成：

1. 确认本轮没有未测试用例。
2. 填写 Environment、Tester 和 Test report name。
3. 点击 `Complete plan & generate report`，再打开生成结果。

报告写入 `reports/`，目录不存在时自动创建。已完成计划可再次生成；相同报告名称覆盖原 HTML 并更新原记录，不产生重复条目。

也可以单独使用 CLI，替换下面的示例文件名：

```bash
casebook report test-runs/run-20261208090000-todos.json
casebook report test-runs/run-20261208090000-todos.json --output reports/todos.html
casebook report test-runs/run-20261208090000-todos.json --output reports/todos-zh.html --language zh-CN
```

CLI 不指定输出时，默认生成在执行 JSON 同目录的同名 `.html`；从工作台生成时默认写入 `reports/`。

- 报告显示计划信息、完成率、状态分布和失败/阻塞风险。
- 汇总卡片中的“AI 执行数”只统计 AI 来源且通过的计划用例。
- 执行详情在结果旁显示 AI / Manual 来源，中文为 AI / 人工；旧记录没有来源时不猜测为人工。
- 展开详情的顶部同行展示文件和执行时间，缺陷位于实际结果下方，备注和截图独立排列；窄屏适应为纵向布局。
- 写入计划的 AI 浏览器 PNG 证据可嵌入报告，便于离线查看；其他附件按记录展示。
- 工作台报告沿用界面语言，CLI 用 `--language` 指定。用例正文和实际结果不会被翻译。

静态导出和执行报告均为生成时的快照。更新 Casebook 或修改结果后，需要重新生成 HTML；页面刷新不会自动把旧文件升级为新版布局。

## 常见问题

| 情况 | 检查与处理 |
| --- | --- |
| 初始化仍生成旧的登录用例或已移除技能 | 检查实际 `casebook` 命令所属环境。源码修改不会更新普通安装副本；开发时使用可编辑安装，发布构建使用干净目录，避免 `build/lib` 残留。已经生成的旧文件不会随重装自动删除。 |
| 需求文件找不到，路径重复 | 区分 `required` 的工程根相对路径和 `requirements` 的需求目录相对路径。检查文件实际存在，避免重复 `todos/todos/`。 |
| 检测连通但用例阻塞 | 连通不证明前置状态、权限和业务证据充分；查看 Agent 尝试的准备操作与逐项观察。 |
| AI 批次结束但计划仍有未测试用例 | 检查是否已写入结果；执行错误需要重试或人工执行，不能当作通过。 |
| 重写旧结果被拒绝 | 检查计划是否已完成、用例或环境是否变化；变化后重新执行。 |
| AI 执行率低于 AI 标签数量 | 只有 AI 来源且通过的用例计入分子，分母是计划总用例数。 |
| 修改后页面或报告未变化 | 服务重启后再生成报告或静态导出；同时确认 CLI 使用的是更新后的安装环境。 |

Casebook 不内置测试过程记录技能或固定过程文档模板。需要其他文档时，可基于已有需求、用例和真实执行证据，按自己的格式另行整理。
