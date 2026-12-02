# 功能模块化重构计划

本计划按 PR 分步实施。规划基线为 `main` 的 `93dd2d5`，各 PR 开工时以最新主分支为准。

## 目标

按当前功能组织 MaaTactics 的 Python 服务，使新增功能可以在明确的模块内实现和测试。用 `docs/architecture.md` 描述现行架构，用初期实施计划和 P0–P6 验收记录追溯设计决策和交付历史。十轮独立实机验证等发布门槛继续由路线图跟踪。[初期实施计划](implementation-plan.md) · [实施状态](implementation-status.md) · [开发路线图](roadmap.md)

规划基线中的 `TacticsService.call()` 同时处理连接、观察、战斗、作业和名单，应用层也直接调用 MaaCore 的战术参数编码。下列拆分优先处理这些职责交叉，复用现有 Mock、MaaCore Worker 和回归测试。[应用服务](../src/maatactics/application.py) · [后端端口](../src/maatactics/ports.py)

## 模块职责

| 模块 | 职责 |
| --- | --- |
| 会话与操作协调 | 会话、`epoch`、请求去重、设备输入执行权、超时和取消，以及战斗上下文失效 |
| 设备与启动 | 连接、唤醒、会话复用和运行时能力检查 |
| 战斗与观察 | 关卡绑定、单步动作、演习启动、暂停和倍率，以及截图、快照和结构化状态 |
| Copilot | 作业加载、校验、执行、进度，以及混合接管、检查点、修订和恢复 |
| 账号干员名单 | 按账号扫描、保存和离线读取 |
| MCP 与后端适配 | MCP 处理工具、Resources 和协议响应。Mock 与 MaaCore 实现后端端口，MaaCore 负责参数编码、Worker、ABI 和资源校验。 |

调用方向为 MCP → 应用用例 → 会话与操作协调及后端端口。单步动作、作业、唤醒和扫描共用同一会话的设备输入执行权。界面校验覆盖应用层前置检查、Worker 复核和原生输入保护。混合模式在同一原生执行上下文中移交控制权。[设备输入安全](usage.md#设备输入安全) · [混合控制接口](p5-interface.md)

## PR 顺序

每行对应一个独立 PR。后续 PR 以所依赖的 PR 合入 `main` 为起点。每个 PR 在描述中记录交付范围、实际运行的检查和剩余验证项，并同步更新现行架构文档中受影响的部分。

| PR | 交付主题 | 前置 PR |
| --- | --- | --- |
| 1 | 建立现行架构文档 | 无 |
| 2 | 提取账号干员名单用例 | 1 |
| 3 | 明确会话协调与设备启动边界 | 2 |
| 4 | 提取战斗与观察用例，收回原生参数编码 | 3 |
| 5 | 提取传统 Copilot 用例 | 4 |
| 6 | 将混合控制接入显式协调接口 | 5 |

### PR 1　建立现行架构文档

- [x] 新建 [现行架构](architecture.md)，按合入时的代码记录入口、模块职责、依赖方向、输入执行权和各层校验位置。
- [x] 在 README 链接现行架构。架构文档链接初期实施计划、P0–P6 验收记录和本重构计划。
- **验收时核对**文档中的代码路径和链接。读者可以沿一个 MCP 输入请求找到操作调度、Worker 和原生边界，并从路线图找到未完成的验收门槛。

### PR 2　提取账号干员名单用例

- [x] 从 `TacticsService.call()` 提取名单离线读取和扫描流程，复用现有 `RosterStore`、操作调度和 MaaCore 扫描入口。
- [x] 将账号和扫描能力校验留在名单用例。通过现有协调入口处理快照新鲜度、输入互斥、取消和扫描完成后的上下文失效。
- **验收时核对**离线读取、按账号写入和失败恢复。取消、失败或结果缺漏时保留上一份名单，成功后返回更新的 `epoch`。[名单回归](../tests/test_operator_roster.py) · [协议回归](../tests/test_mcp_protocol.py)

### PR 3　明确会话协调与设备启动边界

- [x] 将设备连接、游戏唤醒和同配置会话复用组织成设备用例，应用服务提供统一入口。
- [x] 为用例定义明确的会话操作，覆盖请求去重、校验、执行权预留、停止、断开及上下文失效。沿用当前操作状态和 Worker 生命周期，逐步收拢跨模块的状态写入。
- **验收时核对**冷启动、会话复用及异常清理。唤醒失败、超时、取消和 Worker 异常退出后，操作及会话状态可查询，输入执行权和进程按原契约清理。[启动回归](../tests/test_game_startup.py) · [会话回归](../tests/test_service.py) · [Worker 回归](../tests/test_worker_lifecycle.py)

### PR 4　提取战斗与观察用例，收回原生参数编码

- [x] 提取关卡绑定、截图、状态读取、单步动作和演习控制用例。复用现有 `observers/`、快照缓存及会话协调入口。[战斗与观察用例](../src/maatactics/battle_service.py)
- [x] 让应用层通过后端端口提交战术动作，由 MaaCore 后端编码 SingleStep 参数。更新 Mock 对应的端口实现并保留原生契约探针。
- **验收时核对**按名称或格子的动作、暂停和倍率幂等性、截图时间戳及 Resource 归属。过期快照、未知界面和缺少安全能力的运行时触发相应的拒绝路径。[战斗回归](../tests/test_p4_service.py) · [暂停回归](../tests/test_pause_control.py) · [观察回归](../tests/test_native_observer.py) · [SingleStep 契约](../tests/test_single_step_contract.py)

### PR 5　提取传统 Copilot 用例

- [x] 将作业加载、隔离校验、文档与进度查询、传统执行归入 Copilot 模块。复用作业模型、Worker 入口和会话操作协调，混合启动与接管由 PR 6 迁移。[Copilot 用例](../src/maatactics/copilot_service.py)
- **验收时核对**原始文档保留和校验进程隔离。演习编队校验、单文件执行、进度、取消和作业文档 Resource 通过回归，混合模式也通过现有集成测试。[Copilot 回归](../tests/test_copilot.py) · [混合协议回归](../tests/test_hybrid_mcp.py)

### PR 6　将混合控制接入显式协调接口

- [x] 将混合启动、接管、修订和恢复归入 Copilot 模块，用显式协调调用替代 `HybridSupport` 继承。Copilot 管理作业修订和检查点，会话协调层管理输入执行权及会话状态迁移。[Copilot 用例](../src/maatactics/copilot_service.py) · [会话协调器](../src/maatactics/session_coordinator.py)
- [x] 将恢复时的快照、检查点及原生上下文校验接入新边界，在同一 Worker 中完成控制权移交。更新现行架构文档，记录合入后的依赖关系。[现行架构](architecture.md#会话与输入执行权)
- **验收时覆盖** Copilot → Agent → Copilot、跳过或替换动作、重复请求、过期检查点、恢复与作业结束竞态及 Worker 退出。恢复先预留输入权，再切换游戏状态和提交原生恢复命令。通过 MCP 查询修订 Resource。[接管回归](../tests/test_hybrid.py) · [修订 Resource 回归](../tests/test_hybrid_mcp.py) · [Worker 回归](../tests/test_worker_lifecycle.py)

## 合并验证

各代码 PR 以现有 stdio 命令、工具 Schema、操作回执、错误码、Resource URI、本地配置和名单文件格式作为回归契约。先运行该 PR 对应的回归，再运行仓库常规检查。[本地检查说明](../AGENTS.md#验证与提交)

```powershell
uv run --locked ruff check src tests tools
uv run --locked ruff format --check src tests tools
uv run --locked pytest -m 'not native and not device'
```

改动触及原生调用、Worker 或输入时序时，按实际影响补充原生或实机验证，并记录运行时版本、场景和观察结果。实机验证沿用仓库的显式启用流程，优先覆盖改动涉及的演习与控制权路径。P2 发布稳定性仍按路线图单独验收。[实机配置](usage.md#windows-实机配置) · [P5 验收](p5-acceptance.md) · [发布前验收](roadmap.md#发布前验收)
