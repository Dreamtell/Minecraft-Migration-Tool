# 模组跨版本迁移 · 演示（只读）

一个独立 demo，用来验证「把整个 mods 目录从 1.19.2 换到 1.20.1」这件事能不能自动做。

**它不依赖产品代码，也不写任何文件**——只读 jar、只查接口。

## 跑起来

```bash
# Qt 界面（推荐，支持深浅色切换）
python demo_qt.py
python demo_qt.py --scan "D:\你的\.minecraft\mods" --target 1.20.1 --loader forge --theme dark

# Tk 界面（卡片式布局，主题跟随产品配置：~/.minecraft_migrate_config.json 的 theme，
# 读不到就看 Windows 的深浅色设置）
python demo.py
python demo.py --gui --scan "D:\你的\.minecraft\mods" --target 1.20.1 --loader fabric --theme light

# 纯命令行（适合贴日志）
python demo.py --scan "D:\mods" --target 1.20.1 --loader fabric

# 不联网自检
python demo.py --selftest

# 界面自检（离屏渲染，不弹窗；断言行高、徽章不出界、能存 PNG）
python check_ui.py --theme dark
```

可选参数：`--target`（目标 MC 版本，默认 1.20.1）、`--loader`（fabric / forge / neoforge / quilt）、
`--theme`（auto / light / dark，只影响界面）。

`--loader` 只是**读不出加载器时的兜底**：每个 jar 会先看自己带的是 `fabric.mod.json`、
`META-INF/mods.toml` 还是 `neoforge.mods.toml` 来判加载器，所以 Fabric 和 Forge 模组混在同一个
`mods` 目录里也能正确处理（同一个 jar 声明了两种加载器的，优先按 `--loader` 选的那种查）。

## 原理

1. `zipfile` + `tomllib` 读 jar 里的 `fabric.mod.json` / `META-INF/mods.toml` / `neoforge.mods.toml`，拿 modid 与版本
   （`Minecraft迁移工具/core/scanner.py:221` 的 `get_mod_metadata()` 已有同类实现）
2. 算文件 sha1，`POST /v2/version_files` → 这是哪个项目的哪一版
3. `POST /v2/version_files/update` → **该 jar 自己的加载器**下应该换哪一版（按加载器分组批量查）
4. 比对 version id：可升级 / 已最新 / 无目标版本 / 未识别
5. 哈希没认出来的，按 modid/标题去 Modrinth 搜一次（要求 slug 或标题完全一致）→ 「按名字匹配」
6. 还认不出的，算 CurseForge 指纹（剥掉 `\t \n \r 空格` 后做 murmur2，种子 1），
   `POST /v1/fingerprints` 批量比对 → 「CurseForge」

CurseForge 的 Key 按顺序从 `CURSEFORGE_API_KEY` 环境变量、`~/.minecraft_migrate_secret.json` 读取，
**只在本机用，不打印、不落盘**；没 Key 时自动跳过第 6 步。

## 这一版没做

- **依赖图**：只列模组本身，不会自动补 Fabric API 之类的前置（虽然它也在结果里）
- **下载与替换**：故意不做，先确认识别率
- **整合包**：没有读 `manifest.json` / `modrinth.index.json`

## 实测（77 个真实 Forge 1.20.1 模组）

| 阶段 | 识别 | 未识别 |
|---|---|---|
| 只有 Modrinth 哈希 | 64 | 13 |
| + 按名字兜底 | 67 | 10 |
| + CurseForge 指纹 | **76** | **1** |

剩下的 constancy 在 Modrinth 上只有 fabric 版、CurseForge 也没有，属于「确实没有 forge 1.20.1 构建」。

## 已知边界

- 手改过 jar 或作者重打包的模组，哈希对不上 → 显示「未识别」
- 模组改名/合并时，Modrinth 的哈希匹配仍然能认出来（这正是指纹法的好处）
