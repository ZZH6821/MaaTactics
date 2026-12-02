# 明日方舟通用作战机制知识库草稿

状态 **待人工核查**。外链复核日期为 2026 年 12 月 3 日。以国服常规关卡为复核起点。遇到群攻漏判、传送后站位变化、推拉距离偏差或代理跑偏时，先确定最早发生变化的判定，再选可复现的对照。

## PRTS 原始页面

| 知识库原始页面 | 固定修订 | 该修订的 B 站视频外链 |
| --- | --- | --- |
| [作战机制][prts-combat] | 455975 | 15 个链接，含同一投稿的不同分 P。群攻、路径、位移和代理有对应的视频引用。 |
| [游戏数据基础][prts-data] | 455974 | 3 个链接。重量公式与作战机制共引一条位移测量视频，另两条位于基建章节。 |
| [特殊机制][prts-special] | 455866 | 0 个链接。阻挡资格、攻击切换及效果条件可查原文。 |

## B 站视频

| 通用机制 | 投稿与定位 | 作者与日期 | PRTS 引用位置 |
| --- | --- | --- | --- |
| 入场状态与群攻取目标 | [物 理 闪 避][bili-aoe] P2，入场状态与 AOE 机制介绍，03:07 | 没有-MeiYou，2020-03-03 | [作战机制 · AOE 伤害判定的本质逻辑][prts-aoe]的作战记录 |
| 路径、位置判定与阻挡 | [有的人，走着走着就没了][bili-route-test] P2，路径、判定点与阻挡研究，06:07 | 没有-MeiYou，2020-01-15 | [作战机制 · 传送][prts-teleport]的作战记录 |
| 推拉距离的测量与校验 | [纸上谈舟 1][bili-weight]，正片修订 #2，07:11 | 他的十天Histensky，2021-11-21 | [游戏数据基础 · 重量公式][prts-weight]的数据源，[作战机制 · 敌方的位移][prts-displace]的参考 |
| 游戏内代理的操作回放 | [空良空影想过平静的生活][bili-replay] P2，代理学：从入门到精通，16:22 | 没有-MeiYou，2019-09-30 | [作战机制 · 玩家操作的代理原理][prts-replay]的理论参考 |

已核对 Wiki 引用位置和 B 站公开投稿信息、简介及分 P。视频画面和具体论证时点留待复核。有关当前版本的候选规则以相应 Wiki 修订为起点，并用演习检查。位移视频从单个技能切入，可用来复核位移测量方法和误差。

## B 站图文

- **路径与移动。** 等--等灯等灯，2024-02-22 编辑。核对检查点、通行条件和重新寻路的条件。[路径／移动系统全解析][bili-route-text]
- **减速与控制。** 細雨暝烟，2020-07-10 投稿。第一至三部分比较控制范围、目标数、持续和间隔。[缚足的艺术][bili-control]

## 群攻取目标与伤害时点

排查群攻少打时，分别记录抬手、取目标和伤害结算。PRTS 列出三种常见行为。带弹道的范围攻击通常在命中时圈定溅射目标。锁定人数的无弹道攻击可在抬手时选好目标，到前摇结束再结算。按范围取目标的无弹道攻击可在前摇结束时检查当时的覆盖范围。入场状态或其他可选性变化也应记入时间线。[群攻 P2][bili-aoe]、[PRTS AOE 伤害判定][prts-aoe]

- [ ] 选会在前摇期间进入或离开范围的敌人，分别用一项锁定人数的攻击和一项按范围取目标的攻击做对照。固定站位与波次，记录抬手、目标跨过范围边缘和实际掉血的时点。

## 路径检查点、传送与阻挡

按敌人的移动模式排查起点、检查点与终点，记录等待、传送和通行条件。漏怪时核对敌人实际经过的位置、当前能否被阻挡、移动方式与阻挡模式是否匹配，以及剩余阻挡数能否满足该敌人的占用。范围边缘还要检查效果采用碰撞体积、中点还是所在格。旧视频中的传送边界行为按当前版本复测。[路径与阻挡 P2][bili-route-test]、[PRTS 传送][prts-teleport]、[PRTS 碰撞体积与位置识别][prts-hitbox]、[PRTS 阻挡][prts-block]、[路径与移动图文][bili-route-text]

- [ ] 在有同类敌人经过的关卡中，比较空路与加入阻挡后的敌人落点和通过时点。另选有传送的路线，记录进入、消失和重新出现，标出重新获得目标或形成阻挡的位置。

## 推拉力度、重量与终点测量

同一力度遇到不同重量的目标时，实际位移可能不同。先记录技能力度、目标重量和可能改变受力的条件，再按同一地图坐标基准量起止位置。推拉方向、重复受力、地形和收尾时点都会影响读数。判断战术效果时，核对敌人是被推离原路线、进入地穴，还是恢复行进后重新经过阻挡点。[位移测量案例][bili-weight]、[PRTS 重量公式][prts-weight]、[PRTS 敌方的位移][prts-displace]

- [ ] 固定施力方式、技能等级和地形，对两个不同重量档位的目标分别记录受力前位置、停止位移位置和恢复行进位置。每个目标各留一轮无位移基准，核对测量误差及战术目标是否达成。

## 代理回放与首次偏离

PRTS 记录了游戏内代理按保存的时间顺序复现手动操作，以及条件变化后重试待执行动作的行为。复盘先找第一次因费用、部署位、技能就绪或单位状态而偏离的操作，并记录是否伴随随机事件发生时点变化。MaaTactics 作业的动作条件与观测字段以仓库接口为准。[代理 P2][bili-replay]、[PRTS 玩家操作的代理原理][prts-replay]、[PRTS 随机事件的代理原理][prts-rng]、[Copilot 接口](copilot-interface.md)

- [ ] 用现有游戏内代理重放并记录第一个偏离的部署、撤退或开技动作，包括预期时点、执行时点、费用、占用部署位及技能状态。若同时复核 MaaTactics 作业，记下对应动作索引和触发条件。

## 补充核查项

- [ ] **索敌与部署顺序。** 两个候选都在普通远程攻击的可选范围，且嘲讽、阻挡和特殊优先级相同或无影响时，交换部署顺序，看首发目标是否随之变化。[PRTS 索敌的概念][prts-target]
- [ ] **技力与轮转。** 对照自动回复与攻回样本，记录技能触发、阻回结束和下次就绪。对攻回样本增加无目标空窗，核对实际攻击事件数。[PRTS 技能][prts-skill]、[控场图文第三部分][bili-control]
- [ ] **防抗、增伤与攻速。** 分开记录每次结算伤害和输出窗口内的命中数。物理减防、法术减抗、攻击力变化与攻击间隔分别按对应规则估算，演习每轮改变一种辅助条件。[PRTS 伤害][prts-damage]、[PRTS 攻击间隔公式][prts-attack-interval]
- [ ] **减速与控制。** 分别对照无控制、限制移动和晕眩，记录敌人离开火力范围的时点及已经开始的攻击是否完成。另查敌人对相应状态的免疫或抵抗。[控场图文第一至三部分][bili-control]、[PRTS 战斗术语][prts-status]

## 人工核查记录

每条记录保留服务器、客户端或数据版本、精确 `stageId`、难度与演习状态、单位配置、唯一改变的条件和观测结果。附 Wiki 修订与章节、视频分 P 与时间点、图文章节或演习录像位置。核查结果记为通过、需限定条件或待补证。[作业知识库与信息源](arknights-knowledge-sources.md)

[bili-aoe]: https://www.bilibili.com/video/av93302459?p=2
[bili-route-test]: https://www.bilibili.com/video/av83526052?p=2
[bili-weight]: https://www.bilibili.com/video/BV1bL4y1i7hz
[bili-replay]: https://www.bilibili.com/video/BV1bE411X7fW/?p=2
[bili-route-text]: https://www.bilibili.com/read/cv31743470/
[bili-control]: https://www.bilibili.com/read/cv6720004/
[prts-combat]: https://prts.wiki/index.php?title=作战机制&oldid=455975
[prts-aoe]: https://prts.wiki/index.php?title=作战机制&oldid=455975#AOE伤害判定的本质逻辑
[prts-teleport]: https://prts.wiki/index.php?title=作战机制&oldid=455975#传送
[prts-hitbox]: https://prts.wiki/index.php?title=作战机制&oldid=455975#碰撞体积与位置识别
[prts-displace]: https://prts.wiki/index.php?title=作战机制&oldid=455975#敌方的位移
[prts-replay]: https://prts.wiki/index.php?title=作战机制&oldid=455975#玩家操作的代理原理
[prts-rng]: https://prts.wiki/index.php?title=作战机制&oldid=455975#随机事件的代理原理
[prts-target]: https://prts.wiki/index.php?title=作战机制&oldid=455975#索敌的概念
[prts-data]: https://prts.wiki/index.php?title=游戏数据基础&oldid=455974
[prts-weight]: https://prts.wiki/index.php?title=游戏数据基础&oldid=455974#重量公式
[prts-damage]: https://prts.wiki/index.php?title=游戏数据基础&oldid=455974#伤害
[prts-attack-interval]: https://prts.wiki/index.php?title=游戏数据基础&oldid=455974#攻击间隔公式
[prts-special]: https://prts.wiki/index.php?title=特殊机制&oldid=455866
[prts-block]: https://prts.wiki/index.php?title=特殊机制&oldid=455866#阻挡
[prts-skill]: https://prts.wiki/w/技能
[prts-status]: https://prts.wiki/w/术语释义#战斗术语
