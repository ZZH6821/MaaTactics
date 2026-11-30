# MaaTactics

An agent-ready tactical combat engine for Arknights, powered by MAA and exposed through MCP.

MaaTactics 通过本地 MCP 服务将《明日方舟》的战场观察和战斗操作开放给外部 Agent。Agent 可以唤醒游戏、获取截图和结构化战场状态，部署干员、释放技能、撤退、暂停战斗和调整倍率。Copilot 从已识别的演习编队启动，并支持在安全同步点接管和交还控制权。战斗输入需要本地构建的受保护 MaaCore，战术推理由客户端完成。

## 文档

- [使用说明](docs/usage.md)
- [现行架构](docs/architecture.md)
- [版本更新](docs/changelog.md)
- [开发路线图](docs/roadmap.md)
- [实施状态与验收](docs/implementation-status.md)
- [明日方舟作业知识库与信息源](docs/arknights-knowledge-sources.md)
- [Agent 分支与提交流程](AGENTS.md)

源码采用 [AGPL-3.0-only](LICENSE)。上游代码、依赖和资源的来源见 [第三方声明](THIRD_PARTY_NOTICES.md)。
