# Claude Code 项目说明

本仓库的统一智能体规范在仓库根的 [AGENTS.md](AGENTS.md)，协作细则在 [docs/AGENT_COLLAB.md](docs/AGENT_COLLAB.md)，请先完整阅读并严格遵守。

## 改任何文件前必须执行（硬要求）

多个会话可能共享工作区。每次写入前先确认目标文件的归属。以下示例在仓库根运行，先换成自己的唯一 ID 和实际路径。

```powershell
$agentId = 'agy-docs'
$targets = @('docs/README.md')
python tools/agent_board.py status
python tools/agent_board.py check --as $agentId @targets
git status --short
git diff -- @targets
git diff --cached -- @targets
```

逐一对照文件内容和改动归属。确认无冲突后，首次认领用 `python tools/agent_board.py claim $agentId -t "更新导航" -f @targets`。

- 已认领的文件每次写入前也要重复检查。重命名查新旧路径。扩大范围时，将 `$targets` 设为新增路径，核对通过后用 `python tools/agent_board.py add-files $agentId @targets`。
- 他人已认领、内容变化或归属不明时，停止对该文件的操作，先协调或询问用户。确认后重新检查，禁止强行认领。
- **禁止**执行 `git checkout -- .`、`git reset --hard`、不带路径的 `git stash`、`git clean -fd`（会毁掉同伴未提交的改动）。

## 收工与交接

遵守 [AGENTS.md 的收工核对与交接](AGENTS.md#收工核对与交接)。重查看板、工作区、暂存区和本次提交，逐一认领自己改过的已跟踪文件。在看板写明所有相对路径、改动原因、验证结果、提交号或未提交原因。

- 自己的改动已全部提交时，用 `python tools/agent_board.py done <你的id> --note "交接说明"` 释放认领。
- 仍有自己的未提交改动时，只用 `drop-files` 释放已完成的路径，保留未提交文件的认领。用 `python tools/agent_board.py ping <你的id> -s paused --note "交接说明和下一步"` 留言，提交后再执行 `done --note`。
