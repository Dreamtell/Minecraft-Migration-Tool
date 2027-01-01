# CurseForge 云端请求接入审查报告

> **快照**：2026-12-27 11:20（+08:00），分支 `feature/qt-update-fixes`，`HEAD = 51d6956`（「按本地 JAR 内容核对模组项目和发布版本，区分精确匹配与候选」）。
> **工作区状态**：写入本报告时，工作区还有另一会话的未提交改动：`Minecraft迁移工具/core/mod_search.py`、`Minecraft迁移工具/core/mod_identify.py`、`tools/test_curseforge_proxy.py`、`tools/test_mod_identify.py`，以及未跟踪目录 `tools/curseforge_proxy/`（其中 `worker.mjs` 于 11:14 新增）。本报告已将这些改动一并核对；仓库仍在变化，引用前请重新核对 `git log -1` 和 `git status --short`。
> **口径**：只读审查 + 本地测试；没有联网核对 CurseForge 官方文档，也没有实际部署或调用 Worker；除本报告文件外未修改任何文件。`sortField` 枚举值依据 CurseForge v1 公开文档，建议发布前再对照官方文档确认。

## 1. 一句话结论

CurseForge 云端请求接入（用户 Key 直连 + Cloudflare Worker 中转 + 构建注入）的主链路已经打通；审查期间刚修掉了几处关键问题（Qt 搜索不认中转、Tk 版本错行、重定向转发凭据、中转指纹查询）。发布前仍建议优先处理：**Qt 设置页「测试」漏判中转、中转 URL/TOKEN 跨来源配对、脱敏对文件/内置 TOKEN 失效、中转 URL 校验偏弱、密钥文件非原子写、打包注入失败仍继续构建**。另有排序字段、放宽重搜与 Worker 错误归因等正确性问题。

## 2. 接入架构（快照）

| 层 | 位置 | 行为 |
| --- | --- | --- |
| 请求客户端 | `Minecraft迁移工具/core/mod_search.py` | `_cf_exchange` / `_cf_get` 统一发请求；`test_curseforge_key`、`search_curseforge`、`fetch_project_latest_curseforge`、`curseforge_hit` 提供业务接口 |
| 路由与优先级 | `curseforge_available()`、`curseforge_uses_proxy()`（`core/mod_search.py:556,562`） | 显式 Key（设置页测未保存输入）> 用户配置的中转 > 用户 Key > 内置中转 > 内置 Key；内置中转让位给用户自己的 Key |
| 凭据 | `Minecraft迁移工具/utils/secrets.py` | 用户 Key 走 `x-api-key`；中转走 `X-MCT-App-Token`；只在请求头，不进 URL、不进主配置 |
| 密钥文件 | `%USERPROFILE%\.minecraft_migrate_secret.json` | 可含 `curseforge_api_key`、`curseforge_proxy_url`、`curseforge_proxy_token`；读取优先级 环境变量 > 密钥文件 > 构建内置 |
| 中转 Worker | `tools/curseforge_proxy/worker.mjs`（未跟踪，11:14 新增） | Cloudflare Worker；真实 CurseForge Key 在 Worker Secret；放行 `/mods/search`、`/mods/{id}/files`、`/fingerprints/432` |
| 界面 | Tk `ui/dialogs.py:1231`、Qt `ui/qt_big_view.py:3335` → `core/mod_identify.py:311` | 两端共用 `search_projects()`；以 `curseforge_available()` 决定是否加入 CurseForge，并按 `curseforge_uses_proxy()` 决定是否用文件指纹核对 |
| 构建注入 | `生成内置Key.py` → `Minecraft迁移工具/utils/_build_seed.py`（gitignore）→ `utils/secrets.py` 解 BLOB | `打包_命令行.bat` 调用；中转两个变量必须成对设置；构建后删除种子文件 |

轮询与超时：搜索默认 `timeout=15`，`_带重试` 最多尝试 2 次（网络抖动才重试，HTTPError 不重试）；搜索带过滤为 0 条时会去掉版本/加载器过滤再查一次。

## 3. 审查期间已确认修复 / 新落地

下列问题在审查开始时存在，但在 `51d6956` 或当前未提交工作区中已修复，记录在此避免重复排查：

| 原问题 | 当前状态 | 证据 |
| --- | --- | --- |
| Qt 联网搜索只判断 `secrets.get_key()`，仅中转时跳过 CurseForge | **已修复（51d6956）** | Qt/Tk 统一走 `core/mod_identify.py:311-316`，用 `api.curseforge_available()` 决定来源；`curseforge_uses_proxy()` 控制指纹能力 |
| Tk 搜索结果重复启动两轮版本拉取线程，第二轮按未排序下标写回、版本可能错行 | **已修复（51d6956）** | `ui/dialogs.py:1114-1118` 只保留单轮循环，并带 `search_state["generation"]` 防止旧请求覆盖新结果 |
| `_cf_get` 使用默认 `urlopen`，302 等重定向会把 `x-api-key` / `X-MCT-App-Token` 转发到其他主机（含 https→http） | **工作区已修（未提交）** | 新增 `_cf_exchange`（`core/mod_search.py:568-596`）使用 `build_opener(_NoRedirect())`；测试新增 `test_oversized_discovery_response_and_redirects_never_forward_token` |
| 重试失败后的 `RuntimeError` 可能未覆盖文件/内置中转令牌 | **工作区部分修复（未提交）** | `_cf_get` 的 `except RuntimeError` 分支用 `secrets.redact(str(e), 凭据值)` 再脱敏（`core/mod_search.py:657-659`）；`utils/secrets.py` 自身的缺口见 4.1 |
| 中转不支持 CurseForge 文件指纹查询，重命名 JAR 只能靠文字搜索 | **工作区新增（未提交）** | 客户端先 GET 探测 `singleFingerprint` 能力，再 POST 单个 uint32 指纹（`core/mod_search.py:597-640`）；Worker 对应实现在 `tools/curseforge_proxy/worker.mjs:51-127`；旧中转会自动回退到 `/mods/{id}/files` 核对 |

## 4. 待处理问题

### 4.1 安全与配置

#### S1 [中] Qt 设置页「测试」按钮漏判 `has_proxy()`
- **位置**：`Minecraft迁移工具/ui/qt_main/settings.py:1812`
- **现状**：`if not pending and not secrets.has_key():` 直接提示“先在输入框里粘一个 Key”；Tk 侧 `ui/mw_settings.py:1420` 已包含 `and not secrets.has_proxy()`。
- **影响**：仅配置中转（尤其是发布版内置中转）的用户在 Qt 设置页点「测试」会被拦住，无法确认中转可用性；而状态行通过 `secrets.status_text()` 显示“已配 Cloudflare 中转…不用填 Key”，界面自相矛盾。
- **建议**：条件补上 `and not secrets.has_proxy()`（或直接复用 `curseforge_available()`，保留 pending 优先）；补「只有 proxy、无 key 时 Qt 点测试会调用 `test_curseforge_key(None)`」的用例。

#### S2 [中] 中转 URL 与 TOKEN 按字段独立回退，半配置会跨来源拼接
- **位置**：`Minecraft迁移工具/utils/secrets.py:187-210, 221-240`
- **现状**：`_代理值()` 对 URL 和 TOKEN 各自走 `环境变量 > 密钥文件 > 内置`；`get_proxy_config()` 直接拼接两项；`has_proxy()` 只判断两者非空。
- **影响**：只设 `MCTOOL_CF_PROXY_URL=https://某主机`、而密钥文件或内置里有 TOKEN 时，`has_proxy()` 为真，低优先级来源的 APP_TOKEN 会被发到该 URL；反向也会把用户 TOKEN 发往内置 Worker。运行时行为与打包脚本“两个变量必须一起设”的配对意图、以及 `has_proxy()` 注释“只配一半当没配”不一致。
- **建议**：把 (URL, TOKEN) 作为同一来源的整对解析：环境变量成对非空则整对用环境变量，否则密钥文件成对非空则整对用文件，否则整对用内置；某来源只配一半视为该来源不可用。同步调整 `proxy_source()`/`has_proxy()`，补混合来源测试。

#### S3 [中] `redact()` 不覆盖密钥文件/内置 TOKEN，且 `x-mct-app-token` 正则被 `"key"` 快路径门控
- **位置**：`Minecraft迁移工具/utils/secrets.py:97-98, 370-377, 393-405`
- **现状**：候选只有 `get_key()` 和环境变量里的 `ENV_PROXY_TOKEN`；`if "key" in s.lower():` 才执行 `_RE_HEADER`，而 `X-MCT-App-Token: <token>` 不含 `key`，导致第 97 行已加入的 `x-mct-app-token` 规则不可达。`_RE_HEADER` 也不匹配 JSON 引号形式；`_RE_QUERY` 不覆盖 `token=` / `app_token=`；`scrub_obj` 只处理值，不处理 dict 键。
- **影响**：来自密钥文件或 `_build_seed.py` 的 TOKEN（内置中转正是发布版默认形态）只要以 header 文本或 `token=` 形式进入日志、崩溃记录、Qt 临时请求/结果 JSON，就不会被打码。工作区中 `_cf_get` 已显式传入 `凭据值` 再脱敏，但 `log()`、`scrub_obj()` 等不传额外参数的调用点仍依赖 `redact()` 自身的兜底。
- **建议**：把缓存的 `get_proxy_token()` 纳入候选；把守卫改为 `if "key" in low or "token" in low:`（或无条件执行 header 正则）；补 JSON 引号、`token=`、`Authorization` 形式；`scrub_obj` 递归处理键；用临时密钥文件/内置 TOKEN 写脱敏测试。

#### S4 [中] 中转 URL 仅做 `startswith("https://")` 校验，错误提示可能泄露内嵌密码
- **位置**：`Minecraft迁移工具/core/mod_search.py:618-621`
- **现状**：只检查前缀；`https://user:pass@host` 能通过；报错时 `secrets.redact(代理地址, 代理令牌)` 只替换与令牌字面相同的字符串，不处理 userinfo 或 query；大写 `HTTPS://` 会被误拒。
- **影响**：用户在代理地址里写 Basic Auth 或查询参数凭据时，失败提示会把密码写进 UI/日志；畸形 URL 也可能通过校验。
- **建议**：用 `urllib.parse.urlsplit` 校验 `scheme.lower() == "https"`、`hostname` 非空、无 userinfo/query/fragment（或明确剥离并脱敏）；错误提示只显示 scheme + host；补大写 scheme、userinfo、query、尾部斜杠测试。

#### S5 [中] 密钥文件写入非原子，损坏时可能静默丢失中转字段
- **位置**：`Minecraft迁移工具/utils/secrets.py:167-175, 285-335`
- **现状**：`set_key()` / `clear_key()` 直接 `os.open(..., O_TRUNC, 0o600)` 后 `json.dump`，没有临时文件、fsync、`os.replace`；`_读全部字段()` 遇到损坏 JSON 返回 `{}`，随后 `set_key()` 会用只含 Key 的字典覆盖原文件。
- **影响**：写入中途崩溃会留下截断 JSON；下次启动 Key 和中转配置一起消失；在已损坏文件上保存 Key 会顺带抹掉 `curseforge_proxy_url/token`。项目已有 `utils/file_io.py` 的 `atomic_json` 可参考。
- **建议**：改为临时文件（0600）→ 写入 → flush/fsync → `os.replace`；读取损坏时先备份并向上报告，不要静默返回空字典后覆盖；补损坏文件、写失败、清理失败测试。

#### S6 [中] 打包脚本在注入失败后继续构建，旧种子与 pyc 可能残留
- **位置**：`打包_命令行.bat:79-80, 116`；`生成内置Key.py:79-111`；备用 `打包.bat:1`
- **现状**：`生成内置Key.py` 返回非 0 时只有 `WARNING: key injection failed -- continuing anyway`，仍继续 PyInstaller 构建；`生成内置Key.py` 在编码失败或中途异常路径不会删除旧的 `_build_seed.py`；收尾只删除 `_build_seed.py`，不清理 `Minecraft迁移工具/utils/__pycache__/_build_seed*.pyc`。当前工作区没有 `_build_seed.py`，但有一个 10 月 18 日生成的 230 字节旧 pyc。
- **影响**：注入失败时可能把上一次构建的内置 Key/中转默认值打进新包；备用 `打包.bat` 完全绕过注入与清理流程。
- **建议**：注入失败立即 `exit /b 1`；构建前先清理旧种子和 pyc，构建后再清理两者；种子文件写入使用 0600；统一两个打包入口；确认并清理当前旧 pyc。

#### S7 [低] 中转模式下网络探测仍直连 `api.curseforge.com`
- **位置**：`Minecraft迁移工具/ui/mw_net.py:17`
- **现状**：延迟曲线/TCP 探测固定连 `api.modrinth.com` 与 `api.curseforge.com`，不会走中转。
- **影响**：中转可用但直连 CurseForge 被墙/不稳定时，延迟图会显示 CurseForge 不可达，与实际搜索能力不一致。
- **建议**：探测目标随 `secrets.has_proxy()` 切换为代理 host（或明确在界面标注“直连探测”）。

#### S8 [低] 中转响应未限制大小/类型，返回链接未做协议白名单
- **位置**：`core/mod_search.py:587`（非指纹请求 `resp.read()` 无上限）、`core/mod_search.py:725`（`project_url` 直取 `links.websiteUrl`）、`core/mod_search.py:867-870`（拼接 `website/files/<id>`）；`ui/dialogs.py:1257,1282` 点击后直接 `webbrowser.open`（Qt 侧同类）
- **影响**：中转地址可由用户配置为任意 HTTPS 主机，恶意或异常响应可能占用内存，或返回 `file://`/自定义协议链接；直连官方时属于可信数据，中转引入了新的信任边界。
- **建议**：对非指纹响应也加字节上限与 `application/json` 检查；只接受 `https://` 且属于 `curseforge.com` / `modrinth.com` 的展示/打开链接。

### 4.2 功能正确性

#### C1 [中] 搜索排序字段疑似写错：`_CF_SORT_DOWNLOADS = 2`
- **位置**：`Minecraft迁移工具/core/mod_search.py:549, 752`
- **现状**：常量注释写“总下载量”，但按 CurseForge v1 `SortField` 枚举，2 是 Popularity，6 才是 TotalDownloads。
- **影响**：结果未按界面展示的 `downloadCount` 排序，与 Modrinth 的 `index=downloads` 不一致；下载量更高的项目可能排在后面。
- **建议**：对照官方文档确认后改为 6（若确实要按 Popularity，则改常量名、注释和界面说明）；在 `tools/test_curseforge_proxy.py` 断言 `/mods/search` 查询串包含 `sortField=6&sortOrder=desc`。

#### C2 [中] 带过滤 0 条时放宽重搜，但界面不再筛选，且重搜异常被吞
- **位置**：`Minecraft迁移工具/core/mod_search.py:766-777`
- **现状**：带 `gameVersion`/`modLoaderType` 搜到 0 条时去掉过滤重搜；注释称“多出来的候选由界面上的‘只看’再筛”，但 Tk/Qt 都只把过滤条件用于后续版本查询，不筛结果行；第二次请求异常被 `except Exception: pass` 吞掉。
- **影响**：用户限定 1.20.1 + Fabric 时，会看到任意版本/加载器项目，随后版本列大多显示“无 1.20.1 · Fabric 的版本”；每次放宽多消耗一次每日额度，重搜失败时静默返回空列表。
- **建议**：去掉服务端放宽重搜，或在结果上打 `relaxed` 标记并在界面明确提示、客户端按兼容性筛选；重搜失败应抛出或记录；补“带过滤 0 条”的搜索测试。

#### C3 [低] `_带重试` 在网络重试后再遇 HTTPError 会包成通用 `RuntimeError`
- **位置**：`Minecraft迁移工具/core/mod_search.py:61-87`
- **现状**：第一次因网络抖动失败、第二次收到 HTTP 4xx/5xx 时，走 `用过重试` 分支统一包成 `RuntimeError("...（已自动重试 1 次仍然失败）")`，绕过 `_cf_get` 的 401/403/404/429/5xx 专门提示。
- **建议**：在重试包装前判断 `HTTPError`，保留原始异常或把状态码带入同一套文案；补“先网络失败、后 429”测试。

#### C4 [低] `fetch_project_latest_curseforge` 直接取 `files[0]`，并吞掉所有异常
- **位置**：`Minecraft迁移工具/core/mod_search.py:839-874`
- **现状**：不按日期或 `releaseType` 选择；`/mods/{id}/files` 任意异常都返回 `status: error`。
- **影响**：若接口默认排序变化或返回非最新文件，版本号可能不准；限流/中转错误只显示“获取失败”，排障困难。
- **建议**：按 `fileDate` 取最新或使用明确的排序；错误保留简短原因（脱敏后）供日志/提示；补测试或真实响应 fixture。

#### C5 [低] Worker 把上游鉴权错误原样透传，客户端会误归因到 APP_TOKEN
- **位置**：`tools/curseforge_proxy/worker.mjs:67-69, 198-200`；`Minecraft迁移工具/core/mod_search.py:641-646`
- **现状**：`/mods/search` 与 `/mods/{id}/files` 收到上游非 2xx 时返回 `json(response.status, {error:"upstream_unavailable"})`；客户端对代理模式的 401/403 统一提示“中转拒绝了 APP_TOKEN”。指纹路径则把非 429 映射成 502。
- **影响**：Worker 里的 `CURSEFORGE_API_KEY` 失效/被吊销时，用户被引导去检查 `MCTOOL_CF_PROXY_TOKEN`，排查方向错误；两条路径错误语义不一致。
- **建议**：Worker 把上游 401/403 映射为 502 + 独立 `error` 码（如 `upstream_auth`），其余路径也统一错误体；客户端根据响应体区分“APP_TOKEN 不对”与“Worker 上游 Key 不可用”。

### 4.3 构建、文档与测试

#### D1 [低] 文档仍按“只有填了自己的 Key 才查 CurseForge”描述，且未披露中转隐私面
- **位置**：`README.md:115-117`、`README.zh-CN.md`、`Minecraft迁移工具/README.md`、`AGENTS.md:93,153`、`docs/HANDOFF.md:77`、`docs/DEVELOPMENT.md:120`、`打包_命令行.bat:36-40`
- **现状**：只有 `docs/DEVELOPMENT.md` 记录了中转变量与配对规则，但其中“Worker 只放行 `/mods/search` 与 `/mods/{id}/files`”已落后于新增的 `/fingerprints/432`（以及 Worker 上游调用的 `/mods/{id}`）；README 仍称“只有你自己填 Key 才会查 CurseForge”；密钥文件说明只提 API Key；没有告知搜索词、项目 ID、源 IP、User-Agent 会经过第三方 Worker。
- **建议**：同步更新上述文档与注释：中转配置来源与优先级、URL/TOKEN 配对规则、内置中转在用户填 Key 时退让、Worker 实际端点、隐私披露。

#### D2 [低] 英文 i18n 缺少中转相关文案；界面没有中转配置入口
- **位置**：`Minecraft迁移工具/utils/secrets.py:411-413`、`ui/mw_settings.py`、`ui/qt_main/settings.py`、`utils/i18n.py`
- **现状**：`status_text()` 等新增中转文案没有英文翻译；两套设置页都只有 API Key 输入框，没有中转 URL/Token 输入、校验、清除入口，也没有展示 `proxy_source()`（内置/环境变量/用户设置）。
- **建议**：补 i18n；至少把中转来源显示在状态行。若中转只面向高级用户，文档需明确说明配置路径与风险。

#### D3 [低] 测试覆盖仍有缺口
- **当前通过**：`python tools/run_all.py curseforge`（`test_curseforge_proxy`，28 项）、`python tools/run_all.py identify`（3 个文件，23 项）、`python tools/run_all.py settings_parity`（`test_qt_main_settings_parity`，40 项，改设置页前运行；该文件当前未变）。工作区新增测试已覆盖：重定向不转发令牌、指纹 GET→POST 能力探测、单 uint32 与参数校验、超长发现响应、文件令牌重试脱敏、缺一半代理不发送、旧中转回退。
- **缺口**：
  - Qt 设置页仅中转模式点「测试」；
  - 中转 URL/TOKEN 混合来源配对（env URL + 文件/内置 TOKEN）；
  - `redact()` 对文件/内置 TOKEN 的 header/`token=` 形式（不经过 `_cf_get` 的调用点）；
  - `sortField` 查询串断言、带过滤 0 条的放宽重搜；
  - Worker 端没有任何自动化测试，也没有 `wrangler.toml`/部署说明。
- **建议**：上述各项补回归；Worker 用 `vitest`/`wrangler dev` 或抽出纯函数测 token 校验、参数白名单、指纹解析与错误映射。

#### D4 [低] 旧构建种子 pyc 残留
- **位置**：`Minecraft迁移工具/utils/__pycache__/_build_seed.cpython-312.pyc`（230 字节，10 月 18 日）；当前无 `utils/_build_seed.py`
- **影响**：`_build_seed.py` 删除后，`__pycache__` 里的旧 pyc 不会参与常规导入，但可能被误打包或在排查时造成混淆。
- **建议**：确认来源并删除；打包脚本统一清理 `__pycache__` 中的同名 pyc。

## 5. Worker 端评审（`tools/curseforge_proxy/worker.mjs`）

**做得好的部分**
- 常量时间比较 `X-MCT-App-Token`（`worker.mjs:13-22, 142-145`），未配置 `APP_TOKEN`/`CURSEFORGE_API_KEY` 时返回 500。
- 方法白名单：仅 GET，指纹路径额外允许 POST（`worker.mjs:134-136`）。
- 路径白名单：`/mods/search` 固定 `gameId=432&classId=6`，只透传允许参数并钳制 `pageSize` 1–50；`/mods/(\d+)/files` 用数字正则避免路径穿越（`worker.mjs:24-49, 163-196`）。
- 指纹接口：仅接受 `{"fingerprints":[uint32]}`，128 字节上限、严格正则拒绝额外字段/重复键；上游 `/fingerprints/432` 后仅对 CurseForge 返回的 `modId` 查项目，最多 3 个，过滤字段后再返回（`worker.mjs:51-127`）。
- 上游 `fetch` 使用 `redirect: "error"`（`worker.mjs:61-64`）；响应 `cache-control: no-store`。

**待改进**
- 上游 401/403 原样透传导致客户端误判为 APP_TOKEN 问题（见 C5）；建议统一错误体。
- 没有速率限制/来源限制或令牌轮换机制；APP_TOKEN 会被反编译提取，文档已有说明，但建议至少在 Cloudflare 侧加 WAF/rate limit。
- `constantTimeEqual` 先比较长度并提前返回，会暴露令牌长度（轻微）。
- 无自动化测试与部署配置。
- `docs/DEVELOPMENT.md`、打包脚本注释仍只提两个端点，未同步指纹路径。

## 6. 验证记录

| 命令 | 结果 | 备注 |
| --- | --- | --- |
| `python tools/run_all.py curseforge -v` | 1 文件，28 项通过 | 含工作区新增的重定向/指纹/重试脱敏测试 |
| `python tools/run_all.py identify -v` | 3 文件，23 项通过（`test_mod_identify` 13、`test_qt_mod_identify` 5、`test_tk_mod_identify` 3） | 工作区改动后的复测 |
| `python tools/run_all.py settings_parity -v` | 1 文件，40 项通过 | 审查早期（`HEAD 04a1574`，早于 51d6956 的后续提交）运行；`ui/qt_main/settings.py` 此后未变 |
| `python -` 检查 `urllib.request.HTTPRedirectHandler.redirect_request` 源码 | 确认会复制除 `content-length`/`content-type` 外的请求头 | 用于佐证原重定向问题；工作区已用 `_NoRedirect` 修复 |

未运行：全量测试、真实 CurseForge/Worker 联网验证、Worker 本地运行、打包验证。

## 7. 建议修复顺序

1. `ui/qt_main/settings.py:1812` 补 `not secrets.has_proxy()` 并加 Qt 仅中转测试（改动最小、影响发布版默认路径）。
2. `utils/secrets.py`：按来源成对解析中转配置；修复 `redact()` 的候选与 `"key"` 门控；密钥文件改原子写。
3. `core/mod_search.py:618` 用 `urlsplit` 强化中转 URL 校验，错误提示只显示脱敏 host。
4. `打包_命令行.bat` / `生成内置Key.py`：注入失败立即失败、构建前后清理 `_build_seed.py` 与 pyc、统一备用打包入口；清理现有旧 pyc。
5. Worker：统一上游错误语义（区分 APP_TOKEN 与上游 Key 失效），同步端点文档，补测试与限流说明。
6. `_CF_SORT_DOWNLOADS` 核对并修正；处理放宽重搜与 `fetch_project_latest_curseforge` 的版本选择/异常；补对应测试。
7. 更新 README / README.zh-CN / AGENTS / HANDOFF 与英文 i18n，补充中转隐私披露。

---

*本报告由只读审查生成；审查期间仓库持续变化，落地修改前请以最新 `git log -1` / `git status --short` 为准。*
