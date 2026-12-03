# 早期开发档案

这里保存 MaaTactics 初期 P0–P6 的源码调查、设计决策、实施过程和验收证据。测试数量、运行时版本和实机场景对应各记录的时间与环境。

- [初期实施计划](implementation-plan.md) · [阶段实施状态](implementation-status.md)
- [P0 原生契约][p0-contract] · [P1 Mock MCP](implementation-status.md) · [P2 首次实机闭环][p2-device] · [P3 传统 Copilot][p3-device]
- [P4 持久上下文与观察验收](p4-acceptance.md)
- [P5 混合控制设计](p5-design.md) · [P5 混合控制验收](p5-acceptance.md)
- [P6 精简战斗运行时验收](p6-acceptance.md) · [P6 验收摘要](validation/p6-checks.json)
- [MuMu 键位和暂停调研](mumu-keymap-research.md)

当前使用方式、代码边界及待验收事项分别见[使用说明](../usage.md)、[现行架构](../architecture.md)和[开发路线图](../roadmap.md)。

完整检出中的验收数据位于 `docs/archive/validation/`。源码包随附 P6 验收摘要，其余报告可按固定提交查阅。[原始验收数据快照](https://github.com/ZZH6821/MaaTactics/tree/f9ae1547559df7a47dcb241a2eeffde978127c1a/docs/validation)

[p0-contract]: https://github.com/ZZH6821/MaaTactics/blob/f9ae1547559df7a47dcb241a2eeffde978127c1a/docs/validation/p0-maacore-contract.json
[p2-device]: https://github.com/ZZH6821/MaaTactics/blob/f9ae1547559df7a47dcb241a2eeffde978127c1a/docs/validation/p2-first-device-scenario.json
[p3-device]: https://github.com/ZZH6821/MaaTactics/blob/f9ae1547559df7a47dcb241a2eeffde978127c1a/docs/validation/p3-copilot-scenario.json
