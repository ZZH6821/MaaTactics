# 使用说明

当前实机验证环境为 Windows x64、MuMu 和 ADB，关卡为国服普通 1-7 演习。

## 无设备快速开始

在 MaaTactics 源码目录中执行。需要 [uv](https://docs.astral.sh/uv/) 和 Python 3.12。

```powershell
uv sync --locked --python 3.12
uv run --locked pytest -q tests/test_mcp_protocol.py
```

该测试会启动真实 stdio MCP 会话，验证工具发现、Mock 截图、图像 Resource 和连续动作。将以下配置加入支持 `mcpServers` 的客户端，并替换为源码目录的绝对路径。客户端启动进程后，在工具中选择 `device_profile` 为 `mock`。若客户端找不到 `uv`，将 `command` 改为 `uv.exe` 的绝对路径。

```json
{
  "mcpServers": {
    "maatactics": {
      "command": "uv",
      "args": ["--directory", "C:/path/to/MaaTactics", "run", "--locked", "maatactics-mcp", "--mock"]
    }
  }
}
```

## Windows 实机配置

准备已安装国服《明日方舟》的 MuMu 实例、可用的 `adb.exe` 和兼容的 [MAA 安装](https://github.com/MaaAssistantArknights/MaaAssistantArknights/releases)。用 `adb devices -l` 查看连接地址。示例配置使用 `127.0.0.1:16384`，以本机实例实际地址为准。

```powershell
Copy-Item configs/example.toml configs/mumu.local.toml
```

编辑 `configs/mumu.local.toml`，保留 `[devices.mumu]` 并设置 `adb_path` 和 `address`。按所需能力选择一种运行时。

| 运行时 | 用途 | 配置 |
| --- | --- | --- |
| 完整 MAA | 连接、截图、游戏唤醒、账号干员识别和离线作业校验。 | `runtime_root` 指向包含 `MaaCore.dll` 和 `resource/` 的 MAA 安装目录。`expected_sha256` 取下方探针报告。 |
| `battle-v1` 精简运行时 | 战斗控制、结构化观察、演习 Copilot 和混合接管。战斗输入要求 `runtime_fingerprint.input_guard_version=1`。 | 构建 `v6.22.0-maatactics-p6.1` 或支持同一安全接口的战斗 DLL，并配置 DLL 和资源清单的 SHA-256。 |

### 使用完整 MAA

将命令中的目录替换为本机 MAA 安装位置。探针只加载资源和测试任务入队，无需启动游戏。成功后从 `artifacts/probe/report.json` 复制 `library_sha256` 到 `expected_sha256`。

```powershell
uv run --locked maatactics-probe --runtime-root 'C:\path\to\MAA' --output-dir artifacts/probe
```

#### 升级后准备实机测试

完整 MAA 升级后，用已有本机配置生成本轮测试配置。命令在独立进程中加载当前安装并只验证任务入队，按配置补查启动渠道和名单输入守卫。指定一个新目录存放配置、探针和预检报告。

```powershell
$runDir = 'artifacts/full-maa-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
uv run --locked python tools/prepare_full_device_test.py `
  --config configs/mumu.local.toml --profile mumu --output-dir $runDir
uv run --locked python tools/capture_device.py `
  --config "$runDir/device.local.toml" --profile mumu --client-type Official `
  --output "$runDir/capture.png"
```

后续 MCP 调用使用同一份生成的 `device.local.toml`。生成配置沿用原配置的 `data_root`，名单测试应使用测试账号别名和测试数据目录。每份 `preflight.json` 记录 MaaCore 版本、核心库、同目录原生库和资源的指纹。可通过 `--previous-report <上一次的 preflight.json>` 比较设备运行时与独立唤醒运行时。预检失败时查看输出目录中的探针报告；安装在测试期间更新时，先结束旧会话，再为新安装生成新配置。

如选用带完整 MAA 唤醒配置的 `battle-v1`，预检校验已有的战斗 DLL 与资源清单指纹，仅为该完整唤醒运行时生成新的核心库指纹。成功预检与只读取图提供了兼容和接入证据，按[实机测试指引](device-testing.md#按改动选择测试)选择并记录后续场景。

### 构建 `battle-v1`

Windows x64 实测工具链为 Visual Studio 2026 C++ 和 CMake 4.4.5。构建脚本会从固定 MaaCore 提交导出源码，应用战斗和输入安全补丁并校验 MaaUtils 和 MaaDeps。下列命令在源码目录执行，构建和缓存都位于 Git 忽略的 `build/`。

```powershell
$maaCommit = '67478591379d441e25a59156047c3f6163520fb7'
git init build/maa-reference
git -C build/maa-reference fetch --depth=1 https://github.com/MaaAssistantArknights/MaaAssistantArknights.git $maaCommit

uv run --locked python tools/build_battle_core.py `
  --reference build/maa-reference --work-dir build/battle-core --cache-dir build/native-downloads
uv run --locked python tools/prepare_battle_resources.py `
  --maa-root 'C:\path\to\MAA' --output runtime/battle-v1
```

在本机配置中设置以下字段。构建和资源准备的输出目录须是新目录。

- `runtime_root` 指向 `build/battle-core/stage` 的绝对路径。运行其中的 Release DLL 需要对应的 Microsoft Visual C++ x64 运行库。
- `expected_sha256` 取 `build/battle-core/native-build.json` 的 `library.sha256`。
- `resource_root` 和 `expected_resource_sha256` 取资源准备工具的输出。[资源配方](../native/maacore/battle-resources.lock.json)锁定已验收的 MAA 国服资源。若输入摘要发生变化，先使用完整 MAA 方案验证设备连接。

完整 MAA 使用完整资源，精简运行时使用 `battle-v1` 资源。混用时返回 `RESOURCE_UNVERIFIED`。精简模式检查资源清单及各文件的大小和 SHA-256。更新时生成新目录，配置对应的 DLL 和资源清单摘要，关闭旧会话后重连。保留旧目录和对应配置可用于回滚。

按名称部署依赖干员头像识别。可将同一套资源下、与当前皮肤匹配的 MaaCore 头像缓存放到配置的 `data_root/cache/avatars/`。`battle-v1` 会把该目录复制到每个新 Worker 的独立用户目录。

### 验证连接并接入 MCP 客户端

以下命令通过 MCP 连接、保存截图并断开，只用于检查设备接入。传入实际渠道后，`capture.json` 同时保存目标 Android 实例的包名、版本号、版本代码和可读到的安装更新时间。用新目录保存每轮截图与清理回执。

```powershell
$runDir = 'artifacts/device-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
uv run --locked python tools/capture_device.py `
  --config configs/mumu.local.toml --profile mumu --client-type Official `
  --output "$runDir/capture.png"
```

也可在目标 ADB 设备已在线时单独读取包信息，例如人工操作前后或断连场景恢复后。命令只查询已安装的包。

```powershell
uv run --locked python tools/game_client.py `
  --config configs/mumu.local.toml --profile mumu --client-type Official `
  --output "$runDir/game-client.json"
```

连接成功后，将快速开始的客户端参数末尾从 `--mock` 改为 `"--config", "configs/mumu.local.toml"`。实机调用使用 `device_profile` 为 `mumu`。建议 MCP 客户端读超时至少 40 秒，冷启动时要加载识别模型。

### 开始唤醒

在设备的本机配置中添加 `[devices.mumu.startup]`，按实际游戏渠道设置 `client_type`。可选值为 `Official`、`Bilibili`、`txwy`、`YoStarEN`、`YoStarJP` 和 `YoStarKR`。外服唤醒需要完整 MAA 安装中的对应渠道资源。`battle-v1` 的战斗资源仍以已配置的国服关卡为准。

```toml
[devices.mumu.startup]
client_type = 'Official'
emulator_path = 'C:\path\to\MuMu Player 12\nx_main\mumu-cli.exe'
emulator_args = ['control', '-v', '0', 'launch']
```

- `emulator_path` 和 `emulator_args` 用于设备离线时启动模拟器。示例选择 MuMu 12 的第 0 个实例，实例编号和设备配置中的 ADB 地址须对应。设备已运行时可以省略这两项。
- `start_game_enabled` 默认为 `true`，允许通过 ADB 打开已确认停止的客户端。设为 `false` 时，要求客户端已在首页。已运行但首页识别失败会返回 `STARTUP_PRECONDITION`，可手动回到首页后重试。可用 `account_name` 指定 MAA 已保存的登录账号，省略时沿用当前账号。`roster_account` 应对应该账号。
- 设备使用 `battle-v1` 时，在启动配置中额外设置 `runtime_root` 和 `expected_sha256`，分别指向完整 MAA 安装目录和该安装的探针报告中的 `library_sha256`。唤醒使用单独的完整 MaaCore 进程，后续操作沿用设备配置里的 `battle-v1` 会话。设备使用完整 MaaCore 时，可以复用现有运行时。

调用 `start_game`，传入 `device_profile` 和唯一的 `request_id`。工具会在需要时启动模拟器、等待 Android 就绪、执行 MAA `StartUp` 并识别游戏首页。用回执中的 `session_id` 和 `operation_id` 调用 `get_operation`。完成回执中的 `home_verified=true` 表示已识别首页，`result.epoch` 可用于后续截图或绑定关卡。已有同配置的空闲会话会被复用，并清除之前的战斗上下文。默认超时 5 分钟，可用 `timeout_ms` 覆盖，或用 `cancel_operation` 停止此次唤醒。

2026-12-03 在 Windows x64、MuMu 12、国服客户端 `2.8.01` 和完整 MaaCore `v6.23.3` 上实机确认，`start_game` 能从停止的 Android 游戏进程启动客户端并识别首页，再次唤醒可复用同一会话。

## MCP 会话操作

1. 对已运行的设备调用 `connect_device`，或用 `start_game` 唤醒游戏。传入 `device_profile` 和唯一的 `request_id`。用回执中的 `session_id`、`operation_id` 调用 `get_operation`，等到 `lifecycle` 为 `completed`。
2. 调用 `set_stage`，用 `get_session_status` 获得当前 epoch，实机普通 1-7 使用精确的 `stage_name` 值 `main_01-07`。作业或动作继续使用完成回执里的最新 epoch。`set_stage` 只绑定坐标，进入演习编队需要在游戏界面操作。
3. 调用 `get_screenshot` 或 `get_battle_state` 查看战场。截图可读取 Image Content 或回执中的 `image_uri`，识别字段可能为 `unknown`。
4. 已进入匹配的演习编队时，可调用 `start_battle`，默认在识别到普通战斗 HUD 后暂停。继续使用 `resume_battle` 后再发战术操作。动作使用当前 `session_id`、epoch、新 `request_id` 和 5 秒以内的 `expected_snapshot_id`。截图过期时重新观察。开始战斗或上下文重置后重新读取 epoch。
5. 观察动作前后截图核验游戏效果。`accepted` 表示请求入队，`completed` 表示任务结束，`game_effect=unknown` 时由客户端判断是否生效。
6. 结束时先按需调用 `pause_battle` 并确认生效，再执行 `disconnect_device`。`stop_operations` 和断开只停止自动输入，游戏会保持当前状态。

头像、技能就绪和暂停识别受画面条件影响。暂停状态未知时，服务会拒绝切换。自动释放 Ready 技能和精确过帧的验证进度见 [开发路线图](roadmap.md)。

通过 `load_copilot` 校验作业后，手动进入匹配的演习编队，用 `start_copilot` 执行，用 `get_copilot_progress` 查询进度。混合模式使用 `start_copilot(hybrid=true)`，通过 `pause_copilot`、`revise_copilot` 和 `resume_copilot` 接管、修订和交还作业。详细契约见 [Copilot 接口](copilot-interface.md)、[战场观察与控制接口](battle-interface.md)和 [Copilot 混合控制接口](hybrid-control-interface.md)。

### 设备输入安全

| 风险 | 保障及剩余限制 |
| --- | --- |
| 黑屏、弹窗、错页或类似暂停图标 | 战斗操作要求原生 HUD 证据，暂停还核对播放或暂停图标。识别冲突或取图失败时拒绝输入。进入演习要求蓝色演习按钮模板和编队标志，原生点击前再次核对。 |
| 普通出击、补理智、自动修改编队 | 自动开战只允许演习。Copilot 禁用自动编队、补理智、循环、任意坐标点击和滑动，也拒绝越界动作和伪造位置的作业。演习仍可产生游戏内消耗。 |
| 错关卡或错账号 | 执行前核对作业关卡与地图绑定及坐标范围。编队截屏可能不显示关卡编号，当前账号也未从干员扫描独立认证，因此调度前仍需人工核对关卡及设备配置中的账号。唤醒只启动所配置的客户端，运行中的客户端需先识别到首页。 |
| 干员扫描时切换界面 | 每次翻页前核对列表标志，保存前再次确认。守卫无法加载或扫描结束时列表已丢失会拒绝保存。 |
| 切屏、并发、超时或取消 | 快照和会话版本校验、设备输入互斥、混合检查点和 Worker 内复核缩短误操作窗口。截图与触控间仍可能发生切屏。停止或断开会阻止后续输入并使上下文失效，已经发出的触控无法撤回。 |
| 运行时或测试工具绕过保障 | 战斗输入要求支持输入安全接口的固定哈希运行时及资源清单。缺少支持时返回 `INPUT_GUARD_UNAVAILABLE`。实机准备脚本只采集屏幕，由操作者手动准备游戏。 |

## 账号干员识别

在完整 MAA 设备配置中设置 `roster_account = 'main'`。这是本地账号别名，以小写字母或数字开头，之后可用小写字母、数字、下划线和连字符，最多 64 个字符。切换游戏账号时使用相应别名的设备配置。

1. 通过 `connect_device` 连接。回到游戏首页后，用 `get_screenshot` 获取最新截图。MaaCore 会识别首页、进入未筛选的干员列表，并在每次翻页前重新匹配列表标志。
2. 用同一会话的 `session_id`、`epoch`、新的 `request_id` 和 5 秒内的 `expected_snapshot_id` 调用 `scan_operator_roster`。用 `get_operation` 等待完成。扫描会翻页并独占设备输入，默认超时 5 分钟。可用 `cancel_operation` 取消。
3. 用 `get_operator_roster(account_key="main")` 离线读取。UTF-8 JSON 保存在 `data_root/rosters/account-main.json`，包含账号别名、扫描时间、来源、MaaCore 版本以及 `operators`。每个条目包含 `id`、`name`、`rarity`（星级）、`elite`（精英阶段）、`level`（等级）和 `potential`（潜能）。使用 `battle-v1` 的服务可通过同一 `data_root` 读取快照。

每次成功扫描更新该账号最近一份快照。识别或保存失败、取消、超时时保留上一份。如果扫描结果缺少已保存的干员，操作返回 `ROSTER_INCOMPLETE` 并保留旧快照，请回到首页重扫。扫描结束后使用新的 `epoch` 重新观察，战术操作需要重新绑定关卡。字段取自 MaaCore 的截图识别，可能有漏项或误识别，等级 OCR 失败时上游可能回填 1。

## 本地测试

```powershell
uv run --locked ruff check src tests tools
uv run --locked pytest -m 'not native and not device'
```

原生回归须显式配置本机运行时。

### 混合控制实机复验

使用支持混合控制的 `battle-v1` 设备配置，在 MuMu 中手动进入国服普通 1-7，确认当前账号、关卡和演习编队。随后显式启用实机脚本，按本机配置替换路径和设备名。

```powershell
$runDir = 'artifacts/hybrid-device-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
uv run --locked python tools/verify_hybrid_device.py `
  --config configs/mumu.local.toml --profile mumu --client-type Official `
  --output $runDir --confirmed-exercise-formation
```

脚本在演习前及清理后读取包信息，记录战术引用帧的年龄、动作终态、停止和断开回执。包信息变化时，保留本轮证据供排查。脚本成功后仍需核对关键截图、原生日志中的停止后输入和 Worker 退出情况，再将本轮计入实机结果。[游戏客户端更新后的复验](device-testing.md#游戏客户端更新后的复验) · [P5 实机验收档案](archive/p5-acceptance.md)
