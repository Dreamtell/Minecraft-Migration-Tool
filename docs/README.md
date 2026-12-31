# 项目文档导航

这里按读者和任务整理项目文档。根目录的 README 面向使用者，`docs/` 里的内容面向开发、排障和交接。

## 先看哪一份

| 你的目标 | 推荐文档 |
| --- | --- |
| 安装并使用工具 | [中文用户指南](../README.zh-CN.md) |
| Read the guide in English | [English README](../README.md) |
| 查看产品目录内的详细说明和历史记录 | [产品目录 README](../Minecraft迁移工具/README.md) |
| 搭建开发环境、运行测试、定位启动问题 | [开发者指南](DEVELOPMENT.md) |
| 接手当前实现、了解已知坑 | [总交接文档](HANDOFF.md) |
| 只处理 Qt 主界面 | [Qt 主界面分册](HANDOFF-qt-main.md) |
| 了解多 agent 协作规则 | [协作与接手指南](AGENT_COLLAB.md) |
| 维护崩溃分析模块 | [崩溃分析集成说明](CRASH_ANALYSER_INTEGRATION.md) |
| 维护区域文件和区块 NBT 读写 | [core/mca 模块说明](MCA_MODULE.md) |
| 回看已退役的 Tk 界面 | [Tk 纪念存档](../archive/tk/README.md)，仅供查阅，正式运行与构建不依赖它 |
| 查性能经验 | [Tk 性能笔记](tk-perf-notes.md) 与 [通用性能笔记](perf-notes.md) |
| 查看尚未实施的设计方案 | [Qt 智能日志方案](PLAN-qt-smart-log.md) 与 [Qt 视觉打磨方案](PLAN-qt-visual-polish.md) |
| 查历史阶段记录 | [Qt 第一阶段状态](QT_MAIN_STATUS.md) 与 [重构审计报告](REFACTOR-AUDIT-2026-12-16.md) |
| 准备发布说明 | [v5.0.0 发布说明](RELEASE_v5.0.0.md) 与 [发布正文模板](RELEASE_v5.0.0_body.md) |

## 文档边界

- `README.md` 和 `README.zh-CN.md` 描述用户能看到的功能、安装方式和使用流程。
- `DEVELOPMENT.md` 描述当前代码的启动分流、配置隔离、测试入口和开发排障。它应与脚本的实际行为一起更新。
- `HANDOFF*.md` 记录接手时需要保留的实现细节和已知陷阱。它们不是功能承诺，也不替代用户指南。
- `PLAN-*.md` 是方案文档。除非代码和测试已经落地，不要把方案里的内容写成已实现功能。
- `QT_MAIN_STATUS.md` 和日期命名的审计文档属于历史记录。要描述当前状态时，优先更新交接文档或开发者指南。

## 维护约定

新增功能时至少检查以下三处是否需要同步

1. 用户可见行为是否需要补充到两个语言版本的 README。
2. 启动参数、环境变量、测试命令是否需要补充到 [开发者指南](DEVELOPMENT.md)。
3. 接手者是否需要知道线程、窗口、配置兼容或回退行为。需要时补充到对应的交接文档。

文档修改也要遵守仓库根目录 `AGENTS.md` 的协作检查流程。改文件前先查看工作声明板和 `git status`，收工时记录改动原因与验证结果。
