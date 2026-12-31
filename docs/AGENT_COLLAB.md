# 多个 agent 协作与接手指南

> 这份文件写给**下一个接手的 agent**，也写给用户本人。
> 它不是建议，是纪律——这个仓库真的因此出过事（见最后一节）。
> 配套：`AGENTS.md`（环境与硬约束）、`docs/HANDOFF.md`（做到哪了）。

---

## 0. 一句话版本

以仓库根 [AGENTS.md](../AGENTS.md) 为准。**每次写入前都先看板、查目标路径、核对 Git 和文件内容，确认没有冲突再认领**。收工逐文件交接。自己的未提交改动还在工作区或暂存区时，保留对应认领。

---

## 0.5 本机实时互通：工作声明板（`tools/agent_board.py`）

当一台机器上**同时开着多个独立会话**（例如 Antigravity + Claude Code + Codex）共用同一个工作区时，
靠记忆或猜 `git status` 很容易撞车。使用本仓自带的零依赖声明板（数据落在 `.agent_board/<id>.json`，
**每人写自己的文件互不覆盖**，目录已进 `.gitignore` 不入库）：

下面用 `docs/README.md` 演示。将 `agy-docs` 换成自己的唯一 ID，路径从仓库根算起。

```powershell
python tools/agent_board.py status
python tools/agent_board.py check --as agy-docs docs/README.md
git status --short
git diff -- docs/README.md
git diff --cached -- docs/README.md
```

1. 对照上次读写的内容。首次检查先记下已有改动和归属。新建、删除也要检查，重命名检查新旧两条路径。
2. 若他人已认领、文件被别人改过或归属不清，停止操作该文件。查 `python tools/agent_board.py status --json` 的 `notes`，协调或询问用户后重新检查。禁止用 `--force` 抢占。
3. 核对无冲突后首次用 `python tools/agent_board.py claim agy-docs -t "更新导航" -f docs/README.md`。若已有任务要扩大范围，核对新路径后用 `python tools/agent_board.py add-files agy-docs docs/README.md`。已认领的文件仍需在每次写入前重复上面的检查。
4. 需要协商时可以用 `python tools/agent_board.py note agy-docs "请确认文件归属" --to claude-qt`。长任务可用 `python tools/agent_board.py ping agy-docs` 更新心跳。

- **防死锁**：默认 45 分钟无心跳自动标为 `STALE`，不再阻塞后续认领（仍会在 `status` 里提示核实）。
- **未登记告警**：`status` 会比对 `git status`，把没被任何活跃 agent 认领的改动列在 `[WARN]` 里。
- **长任务需要彻底隔离**：如果两个 agent 必须改同一批文件，直接用外部 `git worktree add ../mctool-wt-<名> -b <分支>`，不要把 worktree 建在仓库目录里面。

---

## 1. 先搞清楚代码有几份

跨机器协作时，先分清**本机工作区、本地提交与远端分支**。下面以两台电脑通过 GitHub 交接为例。

```
   那台电脑  ──推 push──▶  GitHub  ──拉 pull──▶  这台电脑
      │                      │                      │
  未提交的活           已合并的主线            各自的本地分支
  只有这里有           大家都能拿              推送了才共享
```

- 共用同一工作区的会话能立即看到彼此未提交的改动，所以每次写入前都要核对文件归属。
- 不同机器或不同克隆之间要靠提交、推送和同步传递改动。`git push` 只上传已提交的内容。检查对方的分支名和提交号，不能只看自己这边有没有文件。
- `git fetch origin` 更新本地对远端分支的记录。接手前还要核对本地分支、工作区和同步方向。

---

## 2. 分支所有权

| 谁 | 在哪条分支上干活 | 规则 |
|---|---|---|
| 每个 agent | **自己一条分支**（例：`feature/qt-*`、`feature/migration-*`） | 只推自己那条 |
| 集成者（一位 agent 或用户本人） | `main` | **只有它能合并进 main 并推送** |

分支隔离提交历史。多个会话若在同一个工作区，切分支会一起改变所有会话看到的文件。先确认工作区和分工，独立开发可用不同的工作树。

**禁止擅自向 `main` 推送或使用 `git push --force`。**

---

## 3. 每次交接的标准动作

### 交棒前（上一棒）

1. 按 [AGENTS.md 的测试范围](../AGENTS.md#测试范围) 评估风险并完成验证。低风险小改动默认跳过全量测试。需要全量时默认跑 Qt 版（`python tools/run_all.py qt`）。
2. 对照开工记录，按文件复查 `git diff` 与 `git diff --cached`，只提交自己的改动。需要跨机器共享时，按用户授权推送约定分支。交接时区分本地提交与已推送状态。
3. 在[总交接](HANDOFF.md)或 [Qt 分册](HANDOFF-qt-main.md)写清进度、已知问题和下一步。`QT_MAIN_STATUS.md` 只作历史存档。
4. 重跑 `python tools/agent_board.py status` 和 `git status --short --untracked-files=no`。核对工作区、暂存区和 `git show --name-status <提交号>`，确保自己改过的每个已跟踪文件都已认领，包括暂存新增、删除和重命名的两端。漏领按上面的检查流程补齐。
5. 看板留言列全相对路径、改动原因、验证结果、提交号或未提交原因。按实际状态选择一种收工方式。

| 自己的改动 | 看板操作 |
| --- | --- |
| 全部已提交 | `python tools/agent_board.py done <id> --note "交接说明"`，保留可按路径查找的留言 |
| 有未提交项 | 用 `python tools/agent_board.py drop-files <id> <可释放的路径...>` 释放已完成的部分。保留未提交文件的认领，用 `python tools/agent_board.py ping <id> -s paused --note "交接说明、接手人和下一步"` 留言，之后提交完再 `done --note` |

### 接棒时（下一棒）

1. 在仓库根查看 `python tools/agent_board.py status`、`git status --short`、`git log --oneline -5` 和交接文档。共享工作区中有未说明的改动时先核实归属，禁止为追求干净状态而清空其他人的工作。
2. `git branch -vv` 显示本地保存的跟踪信息。需要确认远端进度时，先 `git fetch origin`，再核对当前分支、上游和预期提交。
3. 需要同步时先确认工作区干净、看板无重叠，检查待更新路径并协调认领。确认上游正确且能快进时可用 `git pull --ff-only`。有分叉先查清双方提交，再决定如何合并。

---

## 4. 同一个文件不能两个人同时写

这个环境**没有文件锁**：

| 工具 | 行为 |
|---|---|
| `write` | **整文件覆盖**，别人刚写的直接消失 |
| `edit` | 按原文锚点替换，锚点不存在就报错 |

### 三种结局

1. **改了不同区域** → 两个人都"活下来"（最常见）。危险在于**语义冲突**：
   A 把函数改成返回 `None`，B 的新代码还在用返回值；两边各自测试都过，合起来是坏的。
2. **改了同一段** → 后写的**静默覆盖**前者（最危险）。没有报错，几天后才发现「我明明改过」。
3. **锚点文字已不存在** → `edit` 报错（**这反而是好事**，至少你知道撞了）。
   ⚠️ 绝不要用 `write` 整文件重写去"绕过"它——那会把结局 3 变成结局 2。

### 纪律

- 一个文件一个写者。
- 优先小范围 `edit` + **唯一锚点**；改完立刻 `git diff <文件>` 复查。
- 非改不可：一个人写，另一个人给 diff/patch，由写者应用。

---

## 5. git 挡得住什么、挡不住什么

| 挡得住 | 挡不住 |
|---|---|
| `merge` / `rebase` / `cherry-pick` 的**行级冲突** | 两个 agent 在同一分支各自 commit（不冲突，只是历史一前一后） |
| 已提交内容的丢失（历史里有） | **工作区里未提交的改动**——没人保护它 |

### 危险命令黑名单

| 命令 | 会毁掉什么 |
|---|---|
| `git checkout -- .` | 所有人未提交的改动 |
| `git reset --hard` | 同上（还移动分支指针） |
| `git stash`（不带路径） | 会把**别人**的改动一起 stash 走，别人看起来像凭空消失 |
| `git clean -fd` | 未跟踪的新文件（别人刚写的新模块） |
| `git push --force` | 远端别人的提交 |

**要回退就逐文件还原**：`git checkout -- <单个文件>`，或
`git stash push -- <自己的文件>`。看到别人的文件也别碰。

### 误删了怎么找回

- 未提交但曾 `git add` 过：`git fsck --lost-found` 找 dangling blob
- 已提交被 reset 掉：`git reflog`，找到提交后用 `git branch rescue <sha>` 保留引用，先查看内容
- 删掉的分支：`git branch 名字 <sha>`（`reflog` 里一般还有）

---

## 6. 合并的固定流程（集成者用）

以集成到 `main` 为例。先确认当前就在约定的目标分支，把示例来源换成实际远端跟踪分支。

```powershell
$sourceBranch = 'origin/feature/qt-example'
git fetch origin
git status -sb
git log --oneline "HEAD..$sourceBranch"
git diff --name-status "HEAD...$sourceBranch"
```

1. 确认来源、目标、提交范围与工作区状态。按第 0.5 节检查并认领涉及的路径，重命名须覆盖新旧路径。
2. 确认无冲突后运行 `git merge --no-ff $sourceBranch`。出现冲突时先停止后续操作，核实归属、协调解决后再继续。
3. 检查 `git log --oneline --graph -5`、`git status --short` 和合并结果。按实际影响范围验证。
4. 只有集成者获得推送授权且确认目标为 `main` 后才执行 `git push origin main`。按第 3 节交接。

**合并顺序**：先合**离 main 最远/最容易冲突**的，或按时间先后合。
一次合一条，出问题好定位；别把自己三条分支压成一个大合并。

---

## 7. 常见故障速查

| 症状 | 原因 | 处理 |
|---|---|---|
| `fatal: Unable to create '.git/index.lock': File exists` | 另一个 Git 操作正在运行，或上次操作中断留下锁 | 先核对其他会话、IDE 和 Git 进程。用 `git rev-parse --git-path index.lock` 找到当前工作树的锁，确认已失效才清理 |
| `! [rejected] ... non-fast-forward` | 远端有你没有的提交 | 先 `git fetch origin` 核对分叉和未提交改动，按约定合并，**别用 `--force`** |
| `git status` 突然一片「全部被修改」 | 两台机器的行尾规则不一致 | 两边都确认已拉到含 `.gitattributes` 的提交；别手改行尾 |
| 工作区的改动不见了 | 别人跑了 `checkout -- .` / `reset --hard` / `stash` | 查 `git reflog`、`git stash list`；以后逐文件操作 |
| 合并冲突 | 两人改了同一段 | 只解冲突区，跑测试后再 commit；拿不准就问用户 |
| 测试单跑全过、Qt 全量挂 | Qt 窗口/定时器互相干扰 | 用 `python tools/run_all.py qt -j 1` 串行排查（每文件独立进程） |

---

## 8. 一页检查表

**每次改文件前**

- [ ] `status` 看认领与留言，`check --as` 检查所有目标路径
- [ ] `git status --short` 加上文件内容对照，确认归属，无冲突再 `claim` 或 `add-files`
- [ ] 已认领的文件同样复查，使用唯一锚点修改，随后查看 `git diff`

**收工前**

- [ ] 按风险完成验证，交接文档记录进度、已知问题和下一步
- [ ] 只提交自己的改动，写清提交号、是否推送或未提交原因
- [ ] 对照看板、工作区、暂存区和本次提交，逐一核对路径与认领
- [ ] 已全部提交用 `done --note`，有未提交项则保留对应认领并 `ping -s paused --note`

---

## 9. 这个仓库真实踩过的坑

1. **同一条分支一星期没提交**：1,320 行改动晾在工作区，导致另一台机器的人误判
   「这是未完成的活」，白做了一个重复提交又删掉。**小步提交**就是为此。
2. **`git status` 里 12 个 `M` 文件是另一个 agent 的产物**：差点被当成自己的活提交。
3. **陈旧 `.git/index.lock`**：0 字节、进程早没了，却挡住所有 git 写操作；
   另一个 agent 因为它在 Linux 沙箱里报错，还把原因误判成「权限不足」。
4. **`.claude/worktrees/` 下留了 19 MB 的整份仓库副本**（两个 worktree），
   污染全局搜索，且让 `git status` 变慢。清理前先核对工作树归属和未提交内容。
5. **没有 `.gitattributes` 时**：同一份代码在一台机器上显示 17 个文件改动，
   在另一台上显示 143 个；1,296 行真改动被显示成 16,925 行。
   现在有了行尾契约（`* text=auto eol=crlf`），**任何人都不要手改行尾**。

---

## 10. 给用户的提醒（人这一侧）

- 换机前确认要转移的工作已提交并推送，记下分支名与提交号。看板和本机配置不会跟随 Git 同步。
- 换机后先查看工作区和看板，再按第 3 节核对远端、同步分支并对照提交号。
- 一台机器上同时开多个 agent 时，按目录或功能分工，避免同时写同一文件。
- 需要核实推送结果时，先 `git fetch origin` 再检查 `git log origin/<分支>`。
