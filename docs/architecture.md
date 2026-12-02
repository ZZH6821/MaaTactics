# MaaTactics 现行架构

MaaTactics 以本地 stdio MCP 服务运行。客户端提交设备操作和战术动作，服务返回操作回执、截图和识别结果，客户端据此判断战术效果。配置和调用示例见 [使用说明](usage.md)。

## 入口与依赖

`maatactics-mcp` 由 `pyproject.toml` 注册，进入 `server.main()`。`--mock` 注入生成测试画面的 `MockBackend`，供无设备验证。`--config` 从本地 TOML 读取设备配置及 `data_root`，注入 `MaaCoreBackend`。`serve()` 在 stdio 退出时关闭应用服务。 [命令注册](../pyproject.toml) · [MCP 入口](../src/maatactics/adapters/mcp/server.py) · [配置示例](../configs/example.toml)

调用方向为 MCP 适配器 → `TacticsService` → 应用用例。用例通过 `SessionCoordinator` 校验与调度会话操作，并通过 `BattleBackend` 端口访问 Mock 或 MaaCore。真实设备路径再经进程间 RPC → `NativeDriver` → `MaaCoreABI` → MaaCore 原生任务与设备控制器。Worker 经 RPC 回传任务结果和进度事件，MCP 进程通过应用服务组织回执。

| 代码 | 当前职责 |
| --- | --- |
| [MCP 适配器](../src/maatactics/adapters/mcp/server.py) · [工具 Schema](../src/maatactics/tool-input-schemas.json) | 注册工具及 Resources，校验工具参数结构，转换结构化结果、错误和图像内容。应用用例检查 Resource 归属，会话协调器管理截图缓存有效期。 |
| [应用服务](../src/maatactics/application.py) · [领域模型](../src/maatactics/domain.py) | `TacticsService.call()` 分派设备、会话、战斗、观察、Copilot 和名单请求，组织 Resource 响应。`Session`、`Operation`、`Snapshot` 分别保存会话状态、操作回执和画面证据。 |
| [会话协调器](../src/maatactics/session_coordinator.py) | `SessionCoordinator` 管理当前会话及其后端、操作回执和截图缓存，处理去重、`epoch` 与快照校验、输入执行权预留、停止、断开及上下文失效。混合作业运行期间跟踪后台操作，并负责 Agent 与 Copilot 之间的会话状态迁移。 |
| [设备用例](../src/maatactics/device_service.py) | `DeviceUseCases` 校验本地设备配置和已有会话的唤醒能力，处理冷连接、唤醒和同配置会话复用。设备操作通过会话协调器调度，ADB 和原生启动细节由 MaaCore 后端处理。 |
| [战斗与观察用例](../src/maatactics/battle_service.py) · [观察模块](../src/maatactics/observers/) | `BattleUseCases` 绑定关卡、调度单步动作及演习控制、采集截图并读取战场状态。截图由会话协调器缓存，保留采集时间和分析时间。`pause.py` 从 PNG 识别暂停状态，`native.py` 将原生观察合并到结构化战场状态，区分视觉识别、引擎位置估计和动作意图。 |
| [Copilot 用例](../src/maatactics/copilot_service.py) · [Copilot 文档](../src/maatactics/copilot.py) · [混合状态](../src/maatactics/hybrid.py) | `CopilotUseCases` 按会话保存已校验的原格式文档、混合检查点和计划修订，提供文档与修订 Resource 和运行进度。传统与混合模式共用关卡、编队校验和启动调度。接管、修订和恢复由 Copilot 用例显式调用会话协调器和后端端口。 |
| [账号干员名单用例](../src/maatactics/roster_service.py) · [名单存储](../src/maatactics/roster.py) | `TacticsService.call()` 将离线读取和扫描分派给名单用例。用例检查账号配置、扫描能力和画面，调用后端的 `scan_operator_roster()`。`RosterStore` 校验并按本地账号别名原子替换 `data_root/rosters/account-<key>.json`，缺少已保存干员时保留旧记录。离线读取直接访问存储。 |
| [后端端口](../src/maatactics/ports.py) · [Mock](../src/maatactics/backends/mock.py) · [MaaCore 适配器](../src/maatactics/backends/maacore/backend.py) | `BattleBackend` 定义应用层所需的设备、观察和任务操作。Mock 在进程内生成确定性画面及结果。MaaCore 适配器核对运行库、管理 Worker 生命周期和 RPC，并通过 [启动模块](../src/maatactics/backends/maacore/startup.py) 等待 ADB 就绪和启动指定客户端。 |
| [Worker](../src/maatactics/backends/maacore/worker.py) · [ABI](../src/maatactics/backends/maacore/abi.py) · [资源校验](../src/maatactics/backends/maacore/resources.py) | Worker 隔离设备会话的原生句柄，通过 `MaaCoreABI` 绑定 C API、加载资源、启动任务并处理回调。加载 `battle-v1` 资源前先核对清单摘要和文件。Copilot 加载使用独立的 [无设备校验进程](../src/maatactics/backends/maacore/copilot_validation.py)，只验证任务能否入队。 |

战斗用例通过 `BattleBackend.execute()` 提交 `TacticalAction`，记录原有格式的动作意图。Mock 在进程内模拟动作，`MaaCoreBackend` 将动作编码后发给 Worker。Worker 用 `action_params()` 封装普通 SingleStep 参数，混合接管把编码后的动作送进当前运行的原生上下文。 [领域模型](../src/maatactics/domain.py) · [参数编码](../src/maatactics/backends/maacore/params.py)

## 从 MCP 跟踪一次部署请求

以下是已连接设备、绑定关卡并取得截图后，常规单步 `deploy_operator` 的调用链。混合接管使用后述的原生控制通道。

1. `create_server()` 注册的 `call_tool()` 根据工具 Schema 校验参数，然后由 `TacticsService.call()` 将请求分派给 `BattleUseCases`。 [MCP 适配器](../src/maatactics/adapters/mcp/server.py)
2. 战斗用例通过会话协调器检查去重记录、`epoch` 和输入执行权，再检查运行时能力和关卡坐标。`expected_snapshot_id` 必须指向当前会话及 `epoch` 的最新截图，且截图年龄至多 5 秒。随后 `schedule()` 预留执行权并返回操作回执。后台操作在时限内重新采图，确认正在运行的战斗 HUD 后，将战术动作交给 `backend.execute()`。 [会话协调器](../src/maatactics/session_coordinator.py) · [战斗用例](../src/maatactics/battle_service.py)
3. `MaaCoreBackend.execute()` 编码战术动作，经进程间管道发送 `execute` RPC。`worker_main()` 启动的 `_serve()` 将常规命令交给执行线程。`NativeDriver.execute()` 重新取图，核对输入保护版本、战斗 HUD 和运行状态，再用 `_run_task()` 提交 `SingleStep`。 [MaaCore 适配器](../src/maatactics/backends/maacore/backend.py) · [Worker](../src/maatactics/backends/maacore/worker.py)
4. `MaaCoreABI.append()` 通过 `AsstAppendTask` 入队，Worker 调用 `AsstStart`。原生 `SingleStepBattleProcessTask` 按关卡修订使用实例内的 `TacticalBattleTask`。`battle-v1` 的 `BattleHelper` 在部署拖动及方向拖动前复核战斗画面并检查停止信号。 [C API 绑定](../src/maatactics/backends/maacore/abi.py) · [持久上下文补丁](../native/maacore/patches/0001-p4-tactical-context.patch) · [原生输入保护补丁](../native/maacore/patches/0004-device-input-safety.patch)
5. Worker 汇总原生任务事件，战斗用例将前后截图 ID 写入操作回执。客户端以 `get_operation` 查询终态，通过截图 Resource 复核效果。常规单步完成时，回执同时记录 `lifecycle=completed` 和 `game_effect=unknown`。 [操作与 Resource](../src/maatactics/application.py) · [stdio 协议回归](../tests/test_mcp_protocol.py)

## 会话与输入执行权

- 一个服务进程只有一个当前设备会话。`connect_device` 要求先断开非关闭会话。`start_game` 可复用同一设备配置下空闲且支持唤醒的会话，唤醒成功后清除原战斗上下文。唤醒、扫描、战斗控制、单步动作和 Copilot 共用该会话的输入执行权。 [设备用例](../src/maatactics/device_service.py)
- `active_operation_id` 表示前台操作占位，`control_owner` 表示 Agent、Copilot 或交接过程的控制权。新操作还会避开正在取图的读任务及停止流程。同一会话内重复提交相同工具和参数会返回已有回执，复用 `request_id` 提交不同请求会返回 `REQUEST_CONFLICT`。`epoch` 随关卡绑定、上下文失效和混合交权等变化，客户端需按新 `epoch` 重新观察。 [会话协调器](../src/maatactics/session_coordinator.py) · [会话模型](../src/maatactics/domain.py)
- 名单扫描通过会话协调器检查会话、最新截图和输入执行权，并处理超时与取消。扫描用例在保存前确认会话未收到停止请求，保存成功后调用会话协调器清除当前关卡和截图，并在操作结果中返回更新的 `epoch`。 [扫描用例](../src/maatactics/roster_service.py)
- `load_copilot` 通过后端端口校验作业，MaaCore 在独立进程中尝试入队。加载失败后仍可使用原会话。`start_copilot` 通过会话协调器预留输入执行权，重新取图确认演习编队后提交单份作业。运行结束或取消后使战斗上下文失效，进度随操作回执保留。 [Copilot 用例](../src/maatactics/copilot_service.py) · [隔离校验](../src/maatactics/backends/maacore/copilot_validation.py)
- `pause_copilot` 等待同一 Worker 的原生安全点，确认游戏已暂停后由会话协调器交给 Agent。接管期间单步经 `hybrid_command()` 发往同一原生上下文，部署、技能或撤退要求游戏处于运行状态。修订由 Copilot 用例校验并提交给 Worker，确认原生修订号后保存为 Resource。 [Copilot 用例](../src/maatactics/copilot_service.py) · [原生命令补丁](../native/maacore/patches/0002-p5-hybrid-control.patch)
- `resume_copilot` 核对检查点、计划修订号、动作序号、关卡和最新截图，再由会话协调器预留输入执行权。Copilot 用例重新采图，复核原生上下文并确认游戏达到运行状态，然后向同一 Worker 提交恢复。会话协调器在确认时将执行权交还仍在运行的作业。作业已结束时，迟到的确认只写入恢复操作回执。停止、断开或上下文失效时，会话协调器撤销执行权并通知 Copilot 使检查点失效。 [会话协调器](../src/maatactics/session_coordinator.py) · [混合控制接口](p5-interface.md)
- 设备操作超时、取消或失败时，会话协调器通常停止后端并使战斗上下文失效。冷连接或冷唤醒中断时，协调器先关闭后端，再释放执行权并记录操作终态，仍可查询故障会话和回执。`stop_operations` 和 `disconnect_device` 经过串行控制流程取消运行中的任务，也会等待已开始的操作清理。Worker 关闭输入接纳并调用 `AsstStop`，断开还会销毁句柄并退出 Worker。清理超时时父进程可终止 Worker。已发出的触控不可撤回，停止也无法代替游戏内暂停。 [会话清理](../src/maatactics/session_coordinator.py) · [Worker 停止与退出](../src/maatactics/backends/maacore/worker.py) · [父进程回收](../src/maatactics/backends/maacore/backend.py)

## 各层校验

| 位置 | 校验及执行边界 |
| --- | --- |
| MCP 与应用服务 | Schema 检查参数类型、必填项和允许的键。应用层检查会话、关卡、界面状态和特定能力。战斗动作及控制、演习开战和 Copilot 启动要求 `input_guard_version=1`。演习启动要求识别到编队画面，暂停和倍率控制在操作后再次采图确认目标。Copilot 文档禁用原始点击、滑动和伪造位置，执行前校验作业关卡及动作坐标。 [输入 Schema](../src/maatactics/tool-input-schemas.json) · [战斗校验](../src/maatactics/battle_service.py) · [作业校验](../src/maatactics/copilot.py) |
| MaaCore 后端与 Worker | 连接前按配置核对运行库 SHA-256，初始化时核对 `battle-v1` 资源。Worker 对普通战术、暂停和倍率、演习开战及 Copilot 启动重新取图复核。暂停点击由 Worker 在确认 HUD 和预期暂停状态后直接调用 `AsstAsyncClick`。唤醒与扫描使用完整运行时的识别任务。已运行客户端须先确认首页，扫描须确认首页和名单列表，并验证 OperBox 最终结果的格式。 [运行库校验](../src/maatactics/backends/maacore/copilot_validation.py) · [Worker 复核](../src/maatactics/backends/maacore/worker.py) |
| 原生任务与资源 | `battle-v1` 补丁在关键战斗触控前复核 HUD、目标控件或演习按钮，并限制 Copilot 只执行单份手动编队的演习。混合命令在原生上下文核对运行代次及检查点。完整运行时中的名单扫描通过资源覆盖层在每次翻页前识别列表标志，Worker 在返回扫描结果前再次核对列表。 [战斗输入保护](../native/maacore/patches/0004-device-input-safety.patch) · [混合控制补丁](../native/maacore/patches/0002-p5-hybrid-control.patch) · [名单扫描保护](../src/maatactics/backends/maacore/resources.py) |

截图与触控之间仍可能切屏。编队画面可能不显示关卡编号，名单扫描也无法独立认证当前账号。操作前需核对实际关卡和账号。 [设备输入安全](usage.md#设备输入安全)

## 设计与验收记录

设计决策和阶段目标见 [初期实施计划](implementation-plan.md)，历史交付汇总见 [实施状态](implementation-status.md)。各阶段模块拆分及其依赖见 [功能模块化重构计划](modularization-plan.md)。

- [P0 原生契约](validation/p0-maacore-contract.json) · [P1 Mock MCP 阶段记录](implementation-status.md) · [P1 对应的现行协议回归](../tests/test_mcp_protocol.py)
- [P2 首次实机闭环](validation/p2-first-device-scenario.json) · [P3 传统 Copilot 实机](validation/p3-copilot-scenario.json)
- [P4 持久上下文与观察](p4-acceptance.md) · [P5 混合控制](p5-acceptance.md) · [P6 精简运行时](p6-acceptance.md)

发布前仍需完成至少十轮独立实机场景和异常场景验证。当前门槛及后续证据要求见 [路线图发布前验收](roadmap.md#发布前验收)。
