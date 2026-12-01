# scripts/board

CN 语言任务看板的**源码与部署说明**。

- 线上：<https://www.cn-language.com/board/>（服务器 `TX_01`，systemd 服务 `cn-board`，端口 8301）
- **服务器是任务的唯一权威**：任务号只由服务器发号，状态只由服务器记录
- 三维标签（阶段/领域/类型）规则见项目根 `AGENTS.md` §7.2.4

部署与回滚步骤见 [部署.md](部署.md)。
