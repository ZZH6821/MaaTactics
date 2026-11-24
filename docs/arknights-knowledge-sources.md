# 明日方舟作业知识库与信息源

建议从国服普通 1-7 演习开始。仓库维护来源索引、简短的战术笔记和可复核的作业修订结果。运行时坐标沿用已验收的 MAA 资源，账号练度和实机原图从本地读取。AI 可据此解释作业为什么失败、提出具体改动，并用下一轮演习检验改动。调查日期为 2026 年 11 月 24 日。

## 信息源

| 来源 | 用途 | 采用条件 |
| --- | --- | --- |
| [鹰角国服公告][official] | 查更新公告、活动开放与官方确认的修复。 | 用于判断旧笔记是否需要复核，具体引用对应公告。 |
| [MAA 战斗流程协议][maa-protocol]和[本仓库接口](copilot-interface.md) | 写 Copilot JSON，查动作、坐标、条件和练度字段。 | 执行前以本仓库所用 MaaCore 版本的解析结果和[资源锁](../native/maacore/battle-resources.lock.json)为准。 |
| [ArknightsGameData][game-data] | 首选机读研究源。国服关卡配置可查地块、路线、刷怪动作，数据表可查干员、技能和模组。 | 社区解析镜像。更新提交注明客户端版本和数据版本，适合锁定快照。按实际需要读取文件。 |
| [ArknightsAssets/ArknightsGamedata][assets-data] | 自动更新的社区数据镜像，包含 `cn`、`bili`、`en`、`jp`、`kr`、`tw` 目录。可交叉核对关卡、敌人、干员、技能和模组数据。 | 按目标服务器选目录，记录 Git 提交和该服数据版本。国服官方渠道使用 `cn/gamedata`。 |
| [ArknightsGameResource][game-resource] | 补查机读字段、关卡索引或其他镜像缺失的文件。 | 社区镜像。先核对数据版本。可用不同镜像检查解析差异，同源字段的一致性只说明该项解析一致。 |
| [PRTS Wiki 作战机制][prts-mechanics]、[游戏数据基础][prts-data]及对应关卡、干员、敌人页 | 查中文术语、数值算法、难度修正及实战判定。 | [机制笔记](#prts-机制笔记)收录了两页的修订和章节。涉及具体关卡时记录适用难度和例外，影响作业成败的推断用演习确认。 |
| [PRTS.Map][prts-map] | 人工查看地形、敌人路线和布阵。 | 地图覆盖随站点更新。部署动作仍按 MAA 坐标和当前画面确认。 |
| [PRTS Plus][copilots] | 查玩家作业，从中提取部署顺序、分组和触发条件的候选改法。 | 记录作业 ID、作者、关卡和练度要求。用于本机前，核对编队与地图并先跑演习。[MAA 作业说明][maa-manual] |
| [MaaTactics 实机验收](p5-acceptance.md)和[本地干员名册](usage.md#账号干员识别) | 分别确认改动的实际效果和账号可用的干员、精英阶段、等级、潜能。 | OCR 字段可能缺失或误识别。候选作业要求的技能、模组等练度应按实际编队确认。 |

如果以后将刷图收益纳入目标，可用企鹅物流查询玩家上报的掉落统计。记录服务器、统计时段和样本数。它的 API 数据采用 CC BY-NC 4.0。[企鹅物流 API 文档][penguin]

PRTS Wiki 对站点原创内容默认采用 CC BY-NC-SA 4.0，并单列游戏原始素材的权利。ArknightsGameData 和 ArknightsAssets/ArknightsGamedata 的项目首页均未列出许可证，ArknightsGameResource 的 README 另行声明静态资源的权利归属。仓库可保存来源链接、核验日期、版本和项目自写的结论。镜像数据、Wiki 正文、游戏素材和第三方作业按需引用，批量重新分发前逐项确认授权。[PRTS 版权声明][prts-license]、[ArknightsGameData 项目首页][game-data]、[ArknightsAssets 项目首页][assets-data]、[ArknightsGameResource 项目声明][game-resource]

## PRTS 机制笔记

核验于 2026 年 11 月 25 日。下列笔记依据《游戏数据基础》修订 447894 和《作战机制》修订 441625。章节链接指向可浏览的当前页面。用于国服作业时，另记该次使用的客户端数据版本、精确 `stageId` 和难度。[游戏数据基础固定修订][prts-data-rev]、[作战机制固定修订][prts-mechanics-rev]

### 游戏数据基础

- **账号与干员成长。** 博士等级影响理智上限，干员信赖、升级和精英化有各自的规则。排查练度差异时，按实战编队核对精英阶段、等级、信赖、潜能、技能等级和模组。博士等级、经验与基建规则可按原页章节查阅。[博士等级][prts-data-doctor]、[干员信赖][prts-data-trust]、[干员等级][prts-data-level]、[基建][prts-data-base]
- **战斗属性。** 原始属性通常已计入信赖、潜能和模组提供的数值。入场时经过关卡等符文和上下限处理形成基础属性，战斗中再按直接加算、直接乘算、最终加算、最终乘算的顺序计入修饰。核算时要确认每个效果在哪一步生效，以及同类效果的叠加规则。[属性][prts-data-attributes]
- **伤害与治疗。** 伤害计算先求基本伤害，再按类型应用防御、抗性和穿透。物理扣有效防御，法术与元素按对应有效抗性折减，这三类在这一步都以基本伤害的 5% 为下限。真实伤害在这一步沿用基本伤害。最终扣血还受伤判、护盾等影响。治疗量和元素损伤各有独立公式。[伤害公式][prts-data-damage]、[治疗量][prts-data-heal]、[损伤公式][prts-data-injury]、[伤判效果与生命流失][prts-mechanics-damage]
- **攻击间隔与位移。** 攻击速度默认 100，攻击间隔由理论间隔除以攻速相对 100 的倍率得到，同时受数值上下限约束。推拉估算可先看技能力度与敌人重量的差值，再核对方向、接触位置和对应技能的例外。位移表给出近似值。[攻速公式][prts-data-attack-speed]、[重量公式][prts-data-weight]、[敌方的位移][prts-mechanics-displacement]
- **底层判定入口。** 仇恨过滤器先筛出可选目标，再按对应权重排序。核对攻击或技能特例时，还可查弹道是否缓存攻击力，以及异常状态对选取、攻击、移动和阻挡的影响。[仇恨][prts-data-aggro]、[弹道][prts-data-projectiles]、[异常效果][prts-data-status]

### 作战机制

- **索敌与部署顺序。** 常见情况下先考虑阻挡和专属索敌规则。敌方在通常的索敌条件相同时偏向后部署的目标，我方通常偏向剩余路径较短的敌人，仇恨与特殊优先级都可能改变结果。遇到出手后目标离开范围，核对前摇锁定和技能取消条件。[索敌的概念][prts-mechanics-targeting]
- **可选性与判定范围。** 隐匿通常让敌方选择器无法锁定目标，部分能力或范围效果仍可作用。多数有隐匿的敌人会在被阻挡时显形，但要查单位特例。判断边缘命中时，分清界面显示的视野、实际作用范围，以及该效果取碰撞箱、中点还是所在格。[公共机制][prts-mechanics-common]、[碰撞体积与位置识别][prts-mechanics-hitboxes]
- **伤害与状态的交互。** 护盾可按次数抵挡，屏障按数值吸收，闪避、伤害转移等还可能按不同事件优先级处理。排查伤害异常时，结合目标血量变化、伤害类型和效果说明判断，尤其留意有强制红字显示的技能。[伤害、Buff与计算][prts-mechanics-resolution]
- **路线与落点。** 敌人沿关卡路径点执行移动、等待等指令，`ReachOffset` 可让目标点偏离格心，阻挡也可能改变敌人的当前位置。检查是否能下人时看地块部署类型与单位的匹配关系，同时核对费用、待部署区和当前画面。地块高度、部署类型和关卡地形标签分别查证。[敌人类单位行动与坐标][prts-mechanics-movement]、[地块][prts-mechanics-tiles]、[部署费用与待部署区][prts-mechanics-cost]
- **复现偏差。** 游戏内代理按录制帧尝试复现操作并保留随机数序列。练度、费用、技力来源、关键击杀时间、掉帧或版本更新都可能改变重放结果。这些变化也可作为排查 MaaTactics 作业时间轴的线索。MaaTactics 的动作与触发条件以其接口和已确认的运行时观测为准。[代理运行与判定机制][prts-mechanics-replay]、[Copilot 接口](copilot-interface.md)

排查作业时，先定位第一个偏离预期的动作，用上述规则提出可检验的原因。用机读关卡和单位数据核对参数，用 MaaCore 资源确认坐标和动作兼容性，再通过同关卡、同难度的演习观察费用、技能、击杀及结算。将结果填入[作业试验记录](#作业试验记录)。

## 国服普通 1-7 样例

- **关卡身份。** `main_01-07` 是普通，`main_01-07#f#` 是突袭。两者显示代码都是 1-7，且共用 `Obt/Main/level_main_01-07`。作业索引用服务器和精确 `stageId`，另记是否演习，避免把突袭的费用规则用于普通演习。[关卡表快照][pinned-stages]、[MAA CN 资源锁](../native/maacore/battle-resources.lock.json)
- **机读源抽查。** Kengxxiao 的 `7e56005` 和 yuanyan3060 的 `e03bf6e` 均可读取关卡表、1-7 地图、敌人数据库及干员、技能、模组表。两者的 `data_version.txt` 同为 `Change:128540`、`VersionControl:79.4.0`，1-7 地图维度及路线数也相同。后一个提交更新了派生索引，提交日期更新时仍需核对客户端数据版本。[Kengxxiao 提交][keng-commit]、[yuanyan3060 提交][yuan-commit]、[Kengxxiao 数据版本][keng-version]、[yuanyan3060 数据版本][yuan-version]
- **ArknightsAssets 国服快照。** `4cf0cdf` 的 `cn/gamedata` 数据版本同为 `Change:128540`、`VersionControl:79.4.0`。1-7 的两个 `stageId`、共用的 `levelId`、地图维度和路线数与另两份镜像一致。该提交更新的是 `en` 目录，判断国服数据是否更新时应查看 `cn` 的版本文件。[ArknightsAssets 提交][assets-commit]、[国服数据版本][assets-version]
- **游戏状态。** PRTS Wiki 普通难度页修订 445782 记录 41 个待处理目标，P5 演习的 checkpoint 也报告 `total_kills=41`。可把它用作本场景的复核项。实时触发仍使用当前运行中已确认的费用、击杀、技能和画面状态。[PRTS 1-7][prts-17]、[P5 实机记录](validation/p5-device-scenario.json)
- **作业证据。** P5 样例在费用等待处交权，实机观察确认了部署、技能、撤退以及修订后以 2 倍速继续。P3 样例的 `native_task_outcome` 为 `completed`，而视觉复核记录的 `battle_cleared` 为 `false`。动作验证可引用这些记录，通关改进需记录游戏结算证据。[P5 作业样例](../examples/copilot/1-7-hybrid-smoke.json)、[P5 验收](p5-acceptance.md)、[P3 实机记录](validation/p3-copilot-scenario.json)

## 作业试验记录

首批记录可以直接沿用 Markdown。每条记录保留这些内容，后续 Agent 能按关卡和失败现象检索并复跑。

| 内容 | 要记录的值 |
| --- | --- |
| 适用范围 | 服务器、精确 `stageId`、演习或实战、游戏数据版本、MaaCore 版本与资源摘要。 |
| 失败现象 | 原作业路径或 ID、修订号、动作索引、费用或击杀等触发条件、可用干员和关键练度、对应观察证据。 |
| 改动假设 | 引用的原始资料和版本、改哪一步、预期看到的效果。 |
| 验证结果 | 基准和候选各跑几次、用的编队和开局条件、动作效果、游戏结算和失败原因。附仓库验收记录或本地证据摘要。 |

先通过 `load_copilot` 检查作业，并在同一关卡、编队和运行时条件下比较基准与候选。混合运行中可用 `revise_copilot` 修订尚未执行的动作。若只有解析或动作证据，就按该范围记录结果。遇到游戏更新、资源摘要变化或机制冲突时，保留原条目的适用版本，复核影响作业的字段并补记新结论。[Copilot 接口](copilot-interface.md)、[混合控制接口](p5-interface.md)

[official]: https://ak.hypergryph.com/news
[maa-protocol]: https://docs.maa.plus/zh-cn/protocol/copilot-schema.html
[maa-manual]: https://docs.maa.plus/zh-cn/manual/introduction/copilot.html
[game-data]: https://github.com/Kengxxiao/ArknightsGameData
[assets-data]: https://github.com/ArknightsAssets/ArknightsGamedata
[game-resource]: https://github.com/yuanyan3060/ArknightsGameResource#声明
[prts-mechanics]: https://prts.wiki/w/作战机制
[prts-data]: https://prts.wiki/w/游戏数据基础
[prts-data-rev]: https://prts.wiki/index.php?title=游戏数据基础&oldid=447894
[prts-mechanics-rev]: https://prts.wiki/index.php?title=作战机制&oldid=441625
[prts-data-doctor]: https://prts.wiki/w/游戏数据基础#博士等级
[prts-data-trust]: https://prts.wiki/w/游戏数据基础#干员信赖
[prts-data-level]: https://prts.wiki/w/游戏数据基础#干员等级
[prts-data-base]: https://prts.wiki/w/游戏数据基础#基建
[prts-data-attributes]: https://prts.wiki/w/游戏数据基础#属性
[prts-data-damage]: https://prts.wiki/w/游戏数据基础#伤害公式
[prts-data-heal]: https://prts.wiki/w/游戏数据基础#治疗量
[prts-data-injury]: https://prts.wiki/w/游戏数据基础#损伤公式
[prts-data-attack-speed]: https://prts.wiki/w/游戏数据基础#攻速公式
[prts-data-weight]: https://prts.wiki/w/游戏数据基础#重量公式
[prts-data-aggro]: https://prts.wiki/w/游戏数据基础#仇恨
[prts-data-projectiles]: https://prts.wiki/w/游戏数据基础#弹道
[prts-data-status]: https://prts.wiki/w/游戏数据基础#异常效果
[prts-mechanics-targeting]: https://prts.wiki/w/作战机制#索敌的概念
[prts-mechanics-common]: https://prts.wiki/w/作战机制#公共机制
[prts-mechanics-hitboxes]: https://prts.wiki/w/作战机制#碰撞体积与位置识别
[prts-mechanics-resolution]: https://prts.wiki/w/作战机制#伤害、Buff与计算
[prts-mechanics-damage]: https://prts.wiki/w/作战机制#伤判效果与生命流失
[prts-mechanics-movement]: https://prts.wiki/w/作战机制#敌人类单位行动与坐标
[prts-mechanics-tiles]: https://prts.wiki/w/作战机制#扩展阅读：地块
[prts-mechanics-cost]: https://prts.wiki/w/作战机制#部署费用与待部署区
[prts-mechanics-displacement]: https://prts.wiki/w/作战机制#敌方的位移
[prts-mechanics-replay]: https://prts.wiki/w/作战机制#代理运行与判定机制
[prts-map]: https://mapcn.ark-nights.com/
[prts-17]: https://prts.wiki/w/1-7
[prts-license]: https://prts.wiki/w/MediaWiki:Copyright
[copilots]: https://prts.plus/
[penguin]: https://developer.penguin-stats.io/public-api
[keng-commit]: https://github.com/Kengxxiao/ArknightsGameData/commit/7e560050b03c34661db1d322d008733072352b2a
[assets-commit]: https://github.com/ArknightsAssets/ArknightsGamedata/commit/4cf0cdfdfa28e2b30c0c7c87b271073fcb7ec062
[yuan-commit]: https://github.com/yuanyan3060/ArknightsGameResource/commit/e03bf6e75142ef9a45df5c9742c8a037c465d6e7
[pinned-stages]: https://github.com/Kengxxiao/ArknightsGameData/blob/7e560050b03c34661db1d322d008733072352b2a/zh_CN/gamedata/excel/stage_table.json
[keng-version]: https://raw.githubusercontent.com/Kengxxiao/ArknightsGameData/7e560050b03c34661db1d322d008733072352b2a/zh_CN/gamedata/excel/data_version.txt
[assets-version]: https://raw.githubusercontent.com/ArknightsAssets/ArknightsGamedata/4cf0cdfdfa28e2b30c0c7c87b271073fcb7ec062/cn/gamedata/excel/data_version.txt
[yuan-version]: https://raw.githubusercontent.com/yuanyan3060/ArknightsGameResource/e03bf6e75142ef9a45df5c9742c8a037c465d6e7/gamedata/excel/data_version.txt
