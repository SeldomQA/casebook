# YAML 用例格式与设计约定

YAML 描述需要验证的行为，执行配置、评审意见和实际结果分别保存。格式以[初始化模板中的 JSON Schema](../casebook/project_template/schema/test-case-schema.json)为准；执行 `casebook init` 后，该文件位于测试工程的 `schema/test-case-schema.json`。

## 根结构

根对象仅允许 `metadata` 和 `test_cases` 两个字段，均为必需。`test_cases` 至少包含一条用例。

### 文件元信息：metadata

| 字段 | 类型 | 必需 | 含义 |
| --- | --- | --- | --- |
| `module` | string | 是 | 所属模块。 |
| `feature` | string | 是 | 当前文件关注的功能。 |
| `owner` | string | 是 | 维护负责人，建议使用稳定的姓名或团队标识。 |
| `last_reviewed` | string | 是 | 最后评审日期，格式为 `YYYY-MM-DD`，在 YAML 中使用引号。 |
| `tags` | array[string] | 否 | 文件级标签，可用于筛选。 |

`metadata` 不允许其他字段。

### 用例对象：test_cases[]

| 字段 | 类型 | 必需 | 含义与约束 |
| --- | --- | --- | --- |
| `id` | string | 是 | 格式为 `TC_<功能前缀>_<三位编号>`，匹配 `^TC_[A-Z0-9_]{3,}_[0-9]{3}$`。 |
| `title` | string | 是 | 简洁、具体的测试目标。 |
| `description` | string | 否 | 场景、风险、需求关联或必要的用例关系说明。 |
| `priority` | string | 是 | `P0`、`P1`、`P2`。 |
| `type` | string | 是 | 下表所列类型之一。 |
| `preconditions` | array[string] | 否 | 所需状态、测试数据及可复现的准备方式。 |
| `steps` | array[string] | 是 | 至少一条非空文本，每项描述一个操作。 |
| `expected_results` | array[string] | 是 | 至少一条非空文本，每项是可以独立核对的可观察结果。 |
| `tags` | array[string] | 否 | 用例级标签。 |
| `auto` | boolean | 否 | 是否计划自动化，默认 `false`；使用 `true` / `false`，不要写成字符串。 |

允许的类型：

| 值 | 用途 |
| --- | --- |
| `functional` | 功能行为。 |
| `ui` | 界面交互与呈现。 |
| `security` | 权限、敏感数据及其他安全行为。 |
| `performance` | 有明确指标的性能验证。 |
| `accessibility` | 可访问性验证。 |
| `business` | 业务规则。 |
| `data-consistency` | 状态、计数、持久化等数据一致性。 |
| `other` | 其他验证类型。 |

用例对象不允许其他字段。不要自行添加 `setup`、`cleanup`、`depends_on`、`browser_url`、`status` 或 `actual_result`。其中执行目标与工具绑定放在 `.casebook/ai.yaml`，正式执行结果放在 `test-runs/`。

## 数据准备、独立性与清理

- 一条用例聚焦一个行为或连贯的状态转换，可以有多个相互关联的断言。
- 在 `preconditions` 中说明所需数据及如何准备。前置条件是执行者要建立的状态，不等于必须由人提前完成。
- 用可识别的临时数据和必要的计数基线保证可重复执行。只有断言确实依赖空环境时才要求清空，不默认新标签页拥有独立存储。
- 在 `steps` 中说明取证后的清理与恢复，只处理本次创建或授权修改的数据。若要验证清理本身，可单独列出预期结果。
- 有关联的用例可以共享准备工作。把关系写在 `description` 或 `preconditions` 中，引用具体 ID，并说明单独执行时如何准备等价数据；不隐含依赖文件顺序或上一轮残留。
- 共同的业务背景、环境和能力要求写入关联需求文档；每条用例保留具体目标、数据、动作和断言，避免重复整份资料。

Agent 批次执行可以组合操作或调整顺序，但每条用例都要分别核对 `expected_results`。共用页面、操作或证据，不代表相关用例都自动通过。

## 自动化标记与执行来源

`auto: true` 表示这条用例适合或计划自动化，不表示已有自动化脚本，也不表示 Agent 已执行或验证通过。

| 信息 | 保存位置 |
| --- | --- |
| 用例是否计划自动化 | YAML 的 `auto`。 |
| 通过、失败、阻塞、延期等正式结果 | 计划 JSON 的 `results`。 |
| 正式结果来自 AI 还是人工 | 执行记录的 `execution_source`。 |
| 具体一次 AI 执行的结果与证据 | `.casebook/` 下的 AI 执行记录。 |

AI 执行率按计划中 **AI 来源且通过的用例数 / 计划总用例数** 计算。单次 AI 失败或阻塞不会自动改变 YAML 的 `auto` 标记。

## 可重复执行示例

以下是按已有数据基线验证新增待办的示例，展示准备、观察和清理的位置；初始化自带的完整用例位于 `releases/example/todos.yaml`。

```yaml
metadata:
  module: "Playwright TodoMVC"
  feature: "新增待办"
  owner: "qa"
  last_reviewed: "2026-12-08"
  tags: [todomvc, ui]

test_cases:
  - id: "TC_TODO_001"
    title: "新增待办后更新列表和计数"
    description: "核对新增行为，并在取证后删除本次临时条目。"
    priority: "P0"
    type: "functional"
    preconditions:
      - "打开 TodoMVC 的 All 视图，记录原有条目和未完成数 N；空列表时 N 为 0。"
      - "为本次执行选取唯一标题：整理发布说明-<本次编号>。"
    steps:
      - "在新建输入框中输入本次唯一标题。"
      - "按 Enter 提交。"
      - "记录新条目的标题、勾选状态、输入框内容和页脚计数。"
      - "删除本次新建的条目，并核对原有数据。"
    expected_results:
      - "提交后，本次标题只出现一次，新条目未勾选。"
      - "新建输入框为空，未完成数从 N 增加到 N+1。"
      - "清理后，本次条目消失，原有条目及状态保持不变，未完成数恢复为 N。"
    tags: [smoke, create]
    auto: true
```

`<本次编号>` 和 `N` 是执行说明中的占位约定，由执行者选择和记录，不是 Casebook 自动替换的模板语法。

## 评审与校验

- ID 在测试工程内保持唯一，维护已有功能时保留 ID；需要重新整理编号时，使用工作台或 `casebook renumber`，并核对计划范围。
- 检查 YAML 顶层结构、字段类型、枚举、ID 格式和必需字段；有 JSON Schema 校验器时按工程中的 Schema 校验。
- 再检查断言是否具体、数据是否可准备、是否误依赖其他用例、取证与清理是否冲突。结构合法不能替代测试设计评审。
- `casebook serve releases` 可用于浏览和检查解析结果，但不等同于完整 Schema 校验或业务验证。
- 标签在工作台和静态导出页的展开详情中展示，仍可用于搜索和筛选。
