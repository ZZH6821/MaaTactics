# Copilot 接口

以下工具通过 MCP stdio 提供，由 `CopilotUseCases` 实现。工具输入的根对象拒绝额外参数。作业文档允许额外协议字段，保留动作、分组和条件的 JSON 语义。[用例实现](../src/maatactics/copilot_service.py) · [工具 Schema](../src/maatactics/tool-input-schemas.json)

## load_copilot

输入：`session_id: string`、`epoch: integer`、`request_id: string`、`document: object`；
可选 `timeout_ms: integer`，1000–60000，默认 60000。
`document` 必须含非空 `stage_name` 和对象数组 `actions`。

前置条件：已连接、epoch 有效、无输入或截图任务运行。每会话至多 16 个不同文档，每文档至多 1 MiB、
10000 动作、64 层嵌套；request_id 去重只保存参数摘要。

立即返回通用 Operation 回执。通过 `get_operation` 等待后取得：

```json
{
  "copilot_id": "copilot-<SHA-256>",
  "sha256": "<canonical JSON digest>",
  "stage_name": "main_01-07",
  "document_action_count": 5,
  "size_bytes": 606,
  "validation": {
    "accepted": true,
    "validation_level": "native_parser_acceptance",
    "runtime_version": "v6.22.0",
    "device_connected": false,
    "tasks_started": false
  },
  "document_uri": "maatactics://sessions/<session_id>/copilots/<copilot_id>.json"
}
```

摘要针对规范序列化后的 UTF-8 JSON，保留字段值和数组次序，不保留原文件的空格和键顺序。
文档 URI 是标准 JSON Resource，不接受任意本地路径或下载 URL。

原生后端在临时子进程中加载外置 MaaCore，验证 DLL 哈希，仅调用 `AsstAppendTask("Copilot", params)`，
随后 Stop/Destroy 并删除临时目录；不连接设备、不调用 AsstStart、不预排活跃 Worker 的任务。
加载失败不会停止现有设备 Worker，也不改变当前 epoch。取消或超时会杀死并回收验证进程。
Mock 明确返回 `mock_structural_only`，不冒充原生解析。

解析接受只证明上游接受该输入，不保证干员、练度、技能、地图画面或动作可执行。
上游忽略的额外字段仍保留在文档中；不承诺所有字段都被运行时消费。
根据固定源版本的动作别名表拒绝未知动作，避免上游默认跳过拼写错误。
支持稳定版三段式 `minimum_required`，在解析后核对原生版本；运行时和源提交仍未建立构建证明。

错误：`COPILOT_INVALID`、`COPILOT_VERSION_UNSUPPORTED`、`CAPABILITY_UNSUPPORTED`、
`RESOURCE_TOO_LARGE`、`SESSION_LIMIT`、`VALIDATOR_FAILED`、`RUNTIME_UNVERIFIED`，
以及通用的 `BUSY`、`EPOCH_MISMATCH`、`REQUEST_CONFLICT`、`TIMEOUT`、`CANCELLED`。

## start_copilot

输入：`session_id`、`epoch`、`request_id`、`expected_snapshot_id`、`copilot_id`；
可选 `formation=false`、`hybrid`、`timeout_ms: integer = 600000`，范围 1000–3600000。编队由操作者预先准备。

执行前须加载文档、绑定匹配地图并取得 Agent 控制权。请求引用当前 epoch 下最近一次且不超过 5 秒的截图。运行时需要支持输入安全接口。服务重新截图并识别演习按钮和编队标志，Worker 和原生点击层再次核对。编队界面可能没有关卡编号，因此实际关卡仍由操作者核对。当前实机地图验证范围为普通 1-7。

立即返回 Operation，`operation_id` 同时作为 `run_id`。
运行时独占整个输入通道，Agent 动作和新截图请求返回 BUSY；进度查询读取缓存。
原样写入 Worker 私有文件，执行以下固定原生参数：

```json
{
  "filename": "<private immutable revision file>",
  "formation": false,
  "loop_times": 1,
  "use_sanity_potion": false,
  "add_trust": false,
  "support_unit_usage": 0
}
```

传统和混合 Copilot 都通过 `BattleStartExercise` 启动一次演习。作业加载和混合修订均拒绝原始坐标点击、滑动、移动镜头及覆盖干员位置等动作，执行前还会核对关卡网格。可以通过 `get_screenshot` 的 `exercise_formation_verified` 确认界面是否通过识别。

终态 Operation 包括 `native_task_outcome`、`input_execution`、`game_effect`、前后快照 ID、
文档 ID 和进度。普通战术的 input_execution/game_effect 保持 unknown；
原生 TaskChainCompleted 不证明每步成功，也不证明关卡通关。
完成、失败、取消后旧战术上下文均失效；重新 `set_stage`、取得新 epoch、观察后才能继续 Agent 控制。

取消使用 `cancel_operation(session_id, operation_id)`；紧急停止用 `stop_operations(session_id)`。
两者都不能撤销已经发生的游戏输入。底层 AsstStop 合作取消，无法排空时回收 Worker；
停止输入不会暂停游戏。要保持暂停，应在正常作业结束后单独调用 `pause_battle`，再断开。

错误：`COPILOT_NOT_FOUND`、`STAGE_MISMATCH`、`STAGE_UNSUPPORTED`、
`STALE_OBSERVATION`、`COPILOT_START_PRECONDITION`、`INPUT_GUARD_UNAVAILABLE`、
`INVALID_LOCATION`、`NATIVE_REJECTED`、`NATIVE_TASK_FAILED`、
`DEVICE_DISCONNECTED`，以及通用会话、互斥、超时和取消错误。

## get_copilot_progress

输入为 `session_id: string` 和 `run_id: string`，每秒最多查询 5 次。传统模式读取缓存，混合模式还会查询运行中 Worker 的交权状态。进度查询不发送设备输入。
返回完整 Operation，另含顶层 `run_id` 和 `progress`：

```json
{
  "source": "native_callbacks",
  "announced_action_count": 3,
  "last_announced_action": {"action": "UseSkill", "target": "主力", "elapsed_time": -1},
  "completed_action_count": null,
  "confirmed_action_index": null,
  "native_chain_outcome": "unknown",
  "game_end_state": "unknown",
  "diagnostics": [],
  "updated_at": "2026-11-16T21:58:41.962Z"
}
```

`CopilotAction` 在条件等待、延迟和操作之前发出，没有可靠索引；宣布计数不能当完成百分比。
子任务错误保留最后 20 条诊断，每条 details 至多 4096 字符；过大的诊断只标 truncated。
运行结果最多保留 50 条原生事件，每条超过 8 KiB 时只保留识别字段和 truncated 标记。
TaskChainError 与普通子任务错误分开处理，因为上游某些准备步骤允许失败。
回调诊断测试涵盖真实源码定义的 `OperatorMissing`，其他编队失败通过故障事件注入验证。
无此运行返回 `OPERATION_NOT_FOUND`，超限返回 `RATE_LIMITED`；关闭会话元数据保留 5 分钟。

## 调用顺序

1. `connect_device` → `get_operation` 等待成功。
2. `load_copilot(document=<examples/copilot/1-7-exercise-smoke.json 的对象>)` → 等待验证成功，保存 copilot_id。
3. `set_stage(stage_name="main_01-07")` → 使用结果中的新 epoch。
4. `get_screenshot` → 核对演习编队界面、关卡和干员。
5. `start_copilot(copilot_id, expected_snapshot_id, formation=false)` → 用 operation_id 查询进度。
6. 运行返回后重新观察；在新 epoch 下调用 `pause_battle`，核对暂停，再 `disconnect_device`。

需要可恢复暂停、修订或接管时，使用支持 `hybrid_control_v1` 的运行时和 `start_copilot(hybrid=true)`。[混合控制接口](hybrid-control-interface.md) · [早期传统 Copilot 实机记录](https://github.com/ZZH6821/MaaTactics/blob/f9ae1547559df7a47dcb241a2eeffde978127c1a/docs/validation/p3-copilot-scenario.json)
