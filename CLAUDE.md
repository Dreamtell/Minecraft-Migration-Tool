# Claude Code 项目说明

本仓库的统一智能体规范在仓库根的 [AGENTS.md](AGENTS.md)，协作细则在 [docs/AGENT_COLLAB.md](docs/AGENT_COLLAB.md)，请先完整阅读并严格遵守。

## 改任何文件前必须执行（硬要求）

本仓库常有多个 agent（Claude Code / Antigravity / Codex 等）同时在同一个工作区并行工作。**动手改任何文件之前，必须先检查有没有别的 agent 正在动它**：

```bash
python tools/agent_board.py status
python tools/agent_board.py claim <你的id> -t "任务简介" -f <要改的文件...>
git status --short
```

- **中途扩大改动范围**前，先跑 `python tools/agent_board.py check --as <你的id> <新文件>` 和 `add-files`。
- 若目标文件已被其他活跃 agent 认领，或 `git status` 显示未认领的 `M` 状态 / 刚被外部修改，**不要动该文件，先停手询问用户或换文件**。
- **禁止**执行 `git checkout -- .`、`git reset --hard`、不带路径的 `git stash`、`git clean -fd`（会毁掉同伴未提交的改动）。
- **收工前**跑 `python tools/agent_board.py done <你的id> --note "交接说明"` 释放认领。
