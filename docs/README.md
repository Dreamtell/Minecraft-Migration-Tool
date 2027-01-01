# 项目文档导航

当前版本 **v6.0.0** 使用 PySide6 / Qt。使用问题先查用户指南，开发与排障先查开发者指南，接手改动时再看交接记录。

- **下载安装与外观**　[选择 Windows 版本](../README.zh-CN.md#-下载与安装) · [启用内置视频或换成自己的背景](../README.zh-CN.md#使用内置视频背景)
- **第一次迁移**　[选择实例、填写清单和模拟运行](../README.zh-CN.md#基本流程) · [选择差异项](../README.zh-CN.md#如何读懂模组差异) · [还原清单或回滚磁盘文件](../README.zh-CN.md#还原清单与回滚文件)
- **本地开发**　[安装依赖](DEVELOPMENT.md#安装依赖) · [启动分流](DEVELOPMENT.md#启动分流) · [独立动效实验台](DEVELOPMENT.md#独立动效实验台) · [配置写入](DEVELOPMENT.md#本地文件与配置写入)
- **验证与发布**　[按范围运行测试](DEVELOPMENT.md#按范围运行) · [常见排障](DEVELOPMENT.md#常见排障) · [构建目录版](DEVELOPMENT.md#打包) · [封装免安装版和安装版](DEVELOPMENT.md#封装免安装版和安装版)
- **v6.0.0 发布**　[GitHub Release 正文与 Windows 文件校验值](RELEASE_v6.0.0_body.md) · [详细更新记录与历史版本](../Minecraft迁移工具/RELEASE_NOTES.md)

## 先看哪一份

| 你的目标 | 推荐文档 |
| --- | --- |
| 安装并使用工具 | [中文用户指南](../README.zh-CN.md) |
| Read the guide in English | [English README](../README.md) |
| 查看产品目录内的详细说明和历史记录 | [产品目录 README](../Minecraft迁移工具/README.md) |
| 搭建开发环境、运行测试、定位启动问题 | [开发者指南](DEVELOPMENT.md) |
| 接手当前实现、了解已知坑 | [总交接文档](HANDOFF.md) |
| 只处理 Qt 主界面 | [Qt 主界面分册](HANDOFF-qt-main.md) |
| 了解多 agent 协作规则 | [仓库规范](../AGENTS.md)与[协作流程](AGENT_COLLAB.md) |
| 维护崩溃分析模块 | [崩溃分析集成说明](CRASH_ANALYSER_INTEGRATION.md) |
| 维护区域文件和区块 NBT 读写 | [core/mca 模块说明](MCA_MODULE.md) · [区块备份与手动恢复](MCA_MODULE.md#7-备份与手动恢复) |
| 排查联网匹配、密钥来源或中转 | [卡片后台匹配](DEVELOPMENT.md#卡片后台匹配)与 [CurseForge 连接和构建](DEVELOPMENT.md#curseforge-连接和构建) |
| 维护窗口背景与交互 | [Qt 模块地图](HANDOFF-qt-main.md#2-模块地图)、[动画与帧](HANDOFF-qt-main.md#10-动画与帧)、[弹窗背景与圆角](HANDOFF-qt-main.md#1712-弹窗的静态模糊背景与圆角) |

## 历史记录与方案

| 主题 | 查阅范围 |
| --- | --- |
| 早期界面 | [Tk 存档](../archive/tk/README.md)、[Tk 性能笔记](tk-perf-notes.md)、[早期单文件版本](../legacy/README.md) |
| 独立实验 | [互动背景创作提示](BACKGROUND_FX_PROMPTS.md)、[跨版本模组迁移演示](../_demo_modmig/README.md)。演示与正式迁移流程分开 |
| 早期交接 | [12 月 13 日简报](HANDOFF-antigravity-2026-12-13.md)、[12 月 22 日简报](HANDOFF-update-2026-12-22.md) |
| 专项评估 | [CurseForge 接入审查快照](CURSEFORGE-REVIEW-2026-12-27.md)、[库方案对照](../Minecraft迁移工具/库方案对照.md)。待处理项以当前代码和测试为准 |
| 界面设计沿革 | [设置背景记录](HANDOFF-settings-bg.md)、[翻转按钮记录](HANDOFF-flip-button.md) |
| 性能与阶段记录 | [性能笔记](perf-notes.md)、[Qt 第一阶段状态](QT_MAIN_STATUS.md)、[重构审计](REFACTOR-AUDIT-2026-12-16.md) |
| 设计方案 | [Qt 智能日志](PLAN-qt-smart-log.md)、[Qt 视觉打磨](PLAN-qt-visual-polish.md)。落地情况以相应代码和测试为准 |
| 旧版发布 | [v5.0.0 发布说明](RELEASE_v5.0.0.md)和[当时的发布正文模板](RELEASE_v5.0.0_body.md) |

## 文档边界

- `README.md` 和 `README.zh-CN.md` 描述用户能看到的功能、安装方式和使用流程。
- `DEVELOPMENT.md` 描述当前代码的启动分流、配置隔离、测试入口和开发排障。它应与脚本的实际行为一起更新。
- `HANDOFF.md` 和 `HANDOFF-qt-main.md` 记录当前维护入口和排障经验。日期简报、旧版记录和 [Tk 快照](../archive/tk/README.md) 按当时的目录结构解读，快照里的相对链接以旧仓库根为准。
- `PLAN-*.md` 是方案文档。除非代码和测试已经落地，不要把方案里的内容写成已实现功能。
- `QT_MAIN_STATUS.md` 和日期命名的审计文档属于历史记录。要描述当前状态时，优先更新交接文档或开发者指南。

## 维护约定

新增功能时，请检查以下三处是否需要同步更新。

1. 用户可见行为是否需要同步到根目录中英文指南和[产品目录 README](../Minecraft迁移工具/README.md)。
2. 启动参数、环境变量、测试命令是否需要补充到 [开发者指南](DEVELOPMENT.md)。
3. 接手者是否需要知道线程、窗口、配置兼容或回退行为。需要时补充到对应的交接文档。

文档修改也要遵守 [AGENTS.md](../AGENTS.md) 的协作流程。每次写入前复查看板、检查目标路径和 Git 状态，确认归属后再认领。收工时逐文件核对并留言交接。
