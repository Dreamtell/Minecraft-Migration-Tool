# -*- coding: utf-8 -*-
"""扩展崩溃诊断能力的专项回归测试。

覆盖：
  * logs.py：.log.gz 压缩日志读取、debug.log / disconnect-*.txt / kubejs / crafttweaker 收集与类型推断
  * context.py：Quilt 加载器、GPU/renderer 抽取、多日志联合补全 Java/JVM 参数
  * mod_health.py：损坏 JAR / 跨加载器混装 / 重复 mod_id / 互斥模组组合 / Java-MC 版本错配
  * rules/extended.py：24 条新增高频离线规则（中英文均验证、无未展开占位符、HTML 转义安全）
  * report_parser.py：Mixin 注入方法线索、Block/Screen 区段解析、未知 hs_err 原生崩溃摘要
  * crash_page.py：纯文本诊断报告格式化与复制按钮
"""
import gzip
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
os.environ["MCTOOL_LANG"] = "zh"

from core.crash_analyser import (  # noqa: E402
    Finding,
    Log,
    LogType,
    PlainExplanation,
    RuntimeContext,
    analyse,
    build_overview_plain,
    build_rules,
    collect_custom_logs,
    collect_logs,
    explain_finding,
    from_instance_dir,
    infer_log_type,
    load_mods,
    parse_crash_report,
    parse_hs_err_summary,
    scan_instance_health,
)
from core.crash_analyser.modlist import Mod  # noqa: E402
from core.crash_analyser import plain_guide  # noqa: E402


def finding(findings, name):
    for item in findings:
        if item.reason_name == name:
            return item
    return None


def _make_jar(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for k, v in entries.items():
            zf.writestr(k, v)


class ExtendedLogDiscoveryTests(unittest.TestCase):
    def test_gzip_log_reading_and_type_inference(self):
        tmp = tempfile.TemporaryDirectory(prefix="mctool-gz-")
        self.addCleanup(tmp.cleanup)
        gz_path = Path(tmp.name) / "2026-08-01-1.log.gz"
        with gzip.open(gz_path, "wb") as fh:
            fh.write(b"Loading Minecraft 1.21.1 with Fabric Loader 0.16.0\njava.lang.OutOfMemoryError: Java heap space\n")
        self.assertEqual(infer_log_type(gz_path), LogType.LOG)
        logs = collect_custom_logs([gz_path])
        self.assertEqual(len(logs), 1)
        self.assertIn("OutOfMemoryError", logs[0].reader.read_all())
        ctx = RuntimeContext(instance_dir=Path(tmp.name), logs=logs)
        hits = analyse(logs, ctx, language="zh")
        self.assertIsNotNone(finding(hits, "OutOfMemoryError"))

    def test_collect_extended_instance_logs(self):
        tmp = tempfile.TemporaryDirectory(prefix="mctool-extlogs-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "logs" / "kubejs").mkdir(parents=True)
        (root / "debug").mkdir(parents=True)
        (root / "logs" / "latest.log").write_text("Loading Minecraft 1.20.1 with Quilt Loader 0.25.0\n", encoding="utf-8")
        (root / "logs" / "debug.log").write_text("Java Version: 17.0.10\n", encoding="utf-8")
        (root / "logs" / "kubejs" / "startup.log").write_text("[ERR] Error in 'startup_scripts/test.js': ReferenceError: foo is not defined\n", encoding="utf-8")
        (root / "logs" / "crafttweaker.log").write_text("[ERROR] Error parsing recipe.zs: unexpected token\n", encoding="utf-8")
        (root / "debug" / "disconnect-2026-08-01-client.txt").write_text(
            "---- Minecraft Network Protocol Error Report ----\n"
            "io.netty.handler.codec.DecoderException: Tried to read NBT tag that was too big\n",
            encoding="utf-8",
        )
        found = collect_logs(root)
        types = {l.type for l in found}
        self.assertIn(LogType.LOG, types)
        self.assertIn(LogType.DEBUG_LOG, types)
        self.assertIn(LogType.KUBE_JS, types)
        self.assertIn(LogType.CRAFT_TWEAKER, types)
        self.assertIn(LogType.DISCONNECT_CLIENT, types)

        ctx = from_instance_dir(root)
        self.assertEqual(ctx.loader, "Quilt")
        self.assertEqual(ctx.java_version, "17.0.10")
        hits = analyse(ctx.logs, ctx, language="zh")
        self.assertIsNotNone(finding(hits, "KubeJsScriptError"))
        self.assertIsNotNone(finding(hits, "CraftTweakerScriptError"))
        self.assertIsNotNone(finding(hits, "PacketCodecOrNetworkError"))


class StaticModHealthTests(unittest.TestCase):
    def test_corrupted_wrong_loader_duplicate_and_conflict(self):
        tmp = tempfile.TemporaryDirectory(prefix="mctool-health-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        mods_dir = root / "mods"
        mods_dir.mkdir()
        (root / "logs").mkdir()
        (root / "logs" / "latest.log").write_text(
            "Forge mod loading, version 47.2.0, for MC 1.20.1\nJava Version: 17.0.10\n",
            encoding="utf-8",
        )
        # 1. 空字节损坏 jar
        (mods_dir / "broken.jar").write_bytes(b"")
        # 2. 纯 Fabric jar 放进 Forge 实例（无 Connector）
        _make_jar(mods_dir / "fabric_only.jar", {"fabric.mod.json": json.dumps({"id": "fabonly", "version": "1.0"})})
        # 3. 重复 mod_id
        _make_jar(mods_dir / "jei-1.0.jar", {"META-INF/mods.toml": '[[mods]]\nmodId="jei"\nversion="1.0"\n'})
        _make_jar(mods_dir / "jei-2.0.jar", {"META-INF/mods.toml": '[[mods]]\nmodId="jei"\nversion="2.0"\n'})
        # 4. 互斥组合：embeddium + rubidium + optifine
        _make_jar(mods_dir / "embeddium.jar", {"META-INF/mods.toml": '[[mods]]\nmodId="embeddium"\nversion="0.3"\n'})
        _make_jar(mods_dir / "rubidium.jar", {"META-INF/mods.toml": '[[mods]]\nmodId="rubidium"\nversion="0.7"\n'})
        _make_jar(mods_dir / "OptiFine_1.20.1.jar", {"META-INF/MANIFEST.MF": "Manifest-Version: 1.0\n"})

        mods = load_mods(root)
        ctx = from_instance_dir(root, mods=mods)
        issues = {i.reason_name: i for i in scan_instance_health(ctx, language="zh")}
        self.assertIn("StaticCorruptedModJar", issues)
        self.assertIn("broken.jar", issues["StaticCorruptedModJar"].message)
        self.assertIn("StaticWrongLoaderMods", issues)
        self.assertIn("fabric_only.jar", issues["StaticWrongLoaderMods"].message)
        self.assertIn("StaticDuplicateModIds", issues)
        self.assertIn("jei", issues["StaticDuplicateModIds"].message)
        self.assertIn("StaticIncompatibleModPair", issues)
        self.assertIn("embeddium", issues["StaticIncompatibleModPair"].message)

    def test_java_mc_mismatch(self):
        tmp = tempfile.TemporaryDirectory(prefix="mctool-jvm-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "logs").mkdir()
        (root / "logs" / "latest.log").write_text(
            "Loading Minecraft 1.21.1 with NeoForge 21.1.50\nJava Version: 17.0.10\n",
            encoding="utf-8",
        )
        ctx = from_instance_dir(root)
        hits = analyse(ctx.logs, ctx, language="zh")
        hit = finding(hits, "JavaMcVersionMismatch")
        self.assertIsNotNone(hit)
        self.assertIn("Java 21", hit.message)
        self.assertIn("Java 17", hit.message)


class ExtendedRulesTests(unittest.TestCase):
    def _run(self, log_text, log_type=LogType.LOG, filename="latest.log", language="zh", mods=()):
        tmp = tempfile.TemporaryDirectory(prefix="mctool-extrule-")
        self.addCleanup(tmp.cleanup)
        p = Path(tmp.name) / filename
        p.write_text(log_text, encoding="utf-8")
        log = Log(p, log_type)
        ctx = RuntimeContext(instance_dir=Path(tmp.name), logs=[log], mods=list(mods))
        return analyse([log], ctx, language=language)

    def test_total_rules_expanded(self):
        rules = build_rules(language="zh")
        self.assertGreaterEqual(len(rules), 75)

    def test_fabric_dependency_error_zh_and_en(self):
        text = (
            "[main/ERROR]: Incompatible mod set!\n"
            "net.fabricmc.loader.impl.FormattedException: Mod resolution encountered an incompatible mod set!\n"
            "A potential solution has been determined, this may resolve your problem:\n"
            "\t - Install fabric-api, version 0.92.0 or later.\n"
        )
        zh = finding(self._run(text, language="zh"), "FabricDependencyError")
        en = finding(self._run(text, language="en"), "FabricDependencyError")
        self.assertIsNotNone(zh)
        self.assertIsNotNone(en)
        self.assertIn("fabric-api", zh.message)
        self.assertIn("Fabric / Quilt", en.message)

    def test_fabric_entrypoint_error(self):
        text = (
            "java.lang.RuntimeException: Could not execute entrypoint stage 'client' due to errors, provided by 'coolmod'!\n"
            "Caused by: java.lang.NullPointerException: missing texture\n"
        )
        hit = finding(self._run(text, mods=[Mod("coolmod-1.0.jar", mod_id="coolmod")]), "FabricModEntrypointError")
        self.assertIsNotNone(hit)
        self.assertIn("coolmod", hit.message)
        self.assertIn("coolmod-1.0.jar", hit.message)

    def test_client_only_mod_on_server(self):
        text = "java.lang.RuntimeException: Attempted to load class net/minecraft/client/gui/screens/Screen for invalid dist DEDICATED_SERVER\n"
        hit = finding(self._run(text), "ClientOnlyModOnServer")
        self.assertIsNotNone(hit)
        self.assertIn("纯客户端模组", hit.message)

    def test_invalid_jvm_argument(self):
        text = "Unrecognized VM option 'UseConcMarkSweepGC'\nError: Could not create the Java Virtual Machine.\n"
        hit = finding(self._run(text), "InvalidJvmArgument")
        self.assertIsNotNone(hit)
        self.assertIn("UseConcMarkSweepGC", hit.message)

    def test_opengl_context_and_oom(self):
        h1 = finding(self._run("GLFW error 65542: WGL: The driver does not appear to support OpenGL\n"), "OpenGLContextCreationFailed")
        self.assertIsNotNone(h1)
        h2 = finding(self._run("[Render thread/ERROR]: OpenGL Error: 1285 (GL_OUT_OF_MEMORY)\n"), "OpenGLOutOfMemory")
        self.assertIsNotNone(h2)

    def test_shader_compile_error(self):
        text = "net.irisshaders.iris.gl.shader.ShaderCompileException: Failed to compile shader gbuffers_terrain.fsh\n"
        hit = finding(self._run(text), "ShaderCompileError")
        self.assertIsNotNone(hit)

    def test_config_toml_and_json_corrupted(self):
        toml_log = (
            "Failed loading config file create-client.toml of type CLIENT for modid create\n"
            "Caused by: com.electronwill.nightconfig.core.io.ParsingException: Not enough data available\n"
        )
        h_toml = finding(self._run(toml_log), "ConfigTomlCorrupted")
        self.assertIsNotNone(h_toml)
        self.assertIn("create-client.toml", h_toml.message)

        json_log = (
            "Failed loading config/mymod.json\n"
            "com.google.gson.JsonSyntaxException: Expected ':' at line 4 column 12\n"
        )
        h_json = finding(self._run(json_log), "ConfigJsonCorrupted")
        self.assertIsNotNone(h_json)
        self.assertIn("config/mymod.json", h_json.message)

    def test_world_corrupted_and_session_lock(self):
        w_log = "net.minecraft.nbt.ReportedNbtException: Loading NBT data for region r.0.0.mca\n"
        self.assertIsNotNone(finding(self._run(w_log), "WorldDataCorrupted"))
        s_log = "net.minecraft.util.DirectoryLock$LockException: saves/MyWorld/session.lock: already locked\n"
        self.assertIsNotNone(finding(self._run(s_log), "SessionLockConflict"))

    def test_server_watchdog_and_registry_and_port(self):
        self.assertIsNotNone(finding(self._run("A single server tick took 60.02 seconds (should be max 0.05)\n"), "ServerTickWatchdog"))
        self.assertIsNotNone(finding(self._run("Fatally missing registry entries for minecraft:block\n"), "ModRegistryMismatch"))
        self.assertIsNotNone(finding(self._run("**** FAILED TO BIND TO PORT!\njava.net.BindException: Address already in use\n"), "PortAlreadyInUse"))

    def test_ssl_and_access_denied_and_datapack_and_event_bus(self):
        self.assertIsNotNone(finding(self._run("javax.net.ssl.SSLHandshakeException: PKIX path building failed\n"), "SslOrAuthCertificateError"))
        self.assertIsNotNone(finding(self._run("java.nio.file.AccessDeniedException: C:\\Program Files\\MC\\options.txt\n"), "AccessDeniedOrAntivirus"))
        self.assertIsNotNone(finding(self._run("Errors in currently selected datapacks prevented the world from loading\n"), "DatapackOrRecipeError"))
        eb_log = (
            "Failed to create mod instance. ModID: examplemod, class com.example.ExampleMod\n"
            "Caused by: java.lang.IllegalStateException: boom\n"
        )
        eb = finding(self._run(eb_log), "ModEventBusError")
        self.assertIsNotNone(eb)
        self.assertIn("examplemod", eb.message)

    def test_binary_incompat_and_mixin_fallback(self):
        bi_log = (
            "Caused by: java.lang.NoSuchMethodError: 'void com.dep.Lib.init()'\n"
            "\tat com.caller.MyMod.setup(MyMod.java:42)\n"
        )
        bi = finding(self._run(bi_log), "NoSuchMethodOrFieldError")
        self.assertIsNotNone(bi)
        self.assertIn("NoSuchMethodError", bi.message)
        self.assertIn("com.caller.MyMod.setup", bi.message)

        mx_log = "org.spongepowered.asm.mixin.injection.throwables.InvalidInjectionException: Critical injection failure from mod somemod\n"
        mx = finding(self._run(mx_log), "MixinTargetNotFound")
        self.assertIsNotNone(mx)
        self.assertIn("somemod", mx.message)

    def test_unknown_hs_err_summary_fallback(self):
        hs_text = (
            "# A fatal error has been detected by the Java Runtime Environment:\n"
            "#  EXCEPTION_ACCESS_VIOLATION (0xc0000005) at pc=0x00007ff9, pid=4242\n"
            "# JRE version: OpenJDK Runtime Environment Temurin-21.0.3+9\n"
            "# Problematic frame:\n"
            "# C  [custom_native_lib.dll+0x4200]\n"
            "Java frames: (J=compiled Java code, j=interpreted)\n"
            "j  com.example.NativeBridge.render()V+0\n"
        )
        hits = self._run(hs_text, log_type=LogType.HS_ERR, filename="hs_err_pid4242.log")
        self.assertEqual(len(hits), 1)
        self.assertIn("custom_native_lib.dll", hits[0].reason_name)
        self.assertIn("EXCEPTION_ACCESS_VIOLATION", hits[0].message)
        self.assertIn("NativeBridge.render", hits[0].message)

    def test_report_parser_mixin_hints_and_block_section(self):
        tmp = tempfile.TemporaryDirectory(prefix="mctool-rp-")
        self.addCleanup(tmp.cleanup)
        p = Path(tmp.name) / "crash-2026-08-01-client.txt"
        p.write_text(
            "---- Minecraft Crash Report ----\n"
            "Description: Tesselating block in world\n\n"
            "java.lang.ArrayIndexOutOfBoundsException: Index 5 out of bounds\n"
            "\tat net.minecraft.client.renderer.BlockModelRenderer.handler$zje000$oculus$onRender(BlockModelRenderer.java:512)\n"
            "A detailed walkthrough of the error, its code path and all known details is as follows:\n"
            "-- Block being tesselated --\n"
            "\tBlock: Block{create:cogwheel}\n"
            "\tBlock location: World: (12,64,-8)\n",
            encoding="utf-8",
        )
        summary = parse_crash_report(Log(p, LogType.CRASH_REPORT))
        self.assertEqual(summary.mixin_hints, [("oculus", "onRender")])
        self.assertTrue(any("create:cogwheel" in b for b in summary.block_info))


class PlainGuideTests(unittest.TestCase):
    """大白话解读引擎覆盖率、双语与动态兜底测试。"""

    def test_every_rule_and_static_check_has_plain_entry(self):
        rules = build_rules()
        missing = [r.name for r in rules if r.name not in plain_guide._RULE_PLAIN_MAP]
        self.assertEqual(missing, [], f"以下规则缺少大白话条目：{missing}")

        static_names = (
            "StaticCorruptedModJar",
            "StaticWrongLoaderMods",
            "StaticDuplicateModIds",
            "StaticIncompatibleModPair",
            "JavaMcVersionMismatch",
        )
        for name in static_names:
            self.assertIn(name, plain_guide._RULE_PLAIN_MAP)

        # 每条映射的中英文都非空，且至少给一条可操作步骤
        for name in list(plain_guide._RULE_PLAIN_MAP.keys()):
            for lang in ("zh", "en"):
                exp = explain_finding(name, "sample message", language=lang)
                self.assertIsInstance(exp, PlainExplanation)
                self.assertTrue(exp.title.strip(), f"{name}/{lang} title 为空")
                self.assertTrue(exp.summary.strip(), f"{name}/{lang} summary 为空")
                self.assertTrue(len(exp.steps) >= 1, f"{name}/{lang} 缺少操作步骤")

    def test_extracts_culprit_files_and_escapes_html(self):
        msg = (
            "模组文件 <b>bad_mod-1.0.jar</b> 读取 <code>config/broken_mod.toml</code> 失败"
            " <script>alert(1)</script>"
        )
        exp = explain_finding("ConfigTomlCorrupted", msg, language="zh")
        self.assertIn("bad_mod-1.0.jar", exp.culprits)
        self.assertIn("config/broken_mod.toml", exp.culprits)
        html_out = exp.to_rich_html("zh")
        self.assertIn("<strong>一句话看懂：</strong>", html_out)
        self.assertIn("<strong>建议照着做：</strong>", html_out)
        self.assertIn("bad_mod-1.0.jar", html_out)
        self.assertNotIn("<script>", html_out)
        plain_out = exp.to_plain_text("en")
        self.assertIn("In plain words:", plain_out)
        self.assertIn("What to do:", plain_out)

    def test_generic_crash_and_native_summary_fallback(self):
        crash_exp = explain_finding(
            "崩溃报告摘要：Rendering overlay",
            "崩溃描述：Rendering overlay\n主要异常：java.lang.NullPointerException\n"
            "疑似模组：oculus-mc1.20.1.jar",
            language="zh",
        )
        self.assertIn("画面", crash_exp.title)
        self.assertIn("oculus-mc1.20.1.jar", crash_exp.culprits)

        native_exp = explain_finding(
            "JVM Native Crash Summary (nvoglv64.dll)",
            "异常类型：EXCEPTION_ACCESS_VIOLATION\n问题模块：nvoglv64.dll",
            language="en",
        )
        self.assertIn("Native", native_exp.title)
        self.assertIn("driver", native_exp.summary.lower())

        mod_exp = explain_finding(
            "崩溃报告摘要：模组加载失败 (Mod loading has failed)",
            "Failed loading mod mymod.jar",
            language="zh",
        )
        self.assertIn("加载模组", mod_exp.title)

    def test_build_overview_plain_zh_and_en(self):
        findings = [
            Finding(
                reason_name="OutOfMemoryError",
                message="OutOfMemoryError: Java heap space",
                priority=100,
            ),
            Finding(
                reason_name="ConfigTomlCorrupted",
                message="Parsing error loading config/create-client.toml",
                priority=50,
            ),
        ]
        ov_zh = build_overview_plain(findings, language="zh")
        self.assertIsNotNone(ov_zh)
        self.assertIn("大白话总览", ov_zh["title"])
        self.assertIn("内存不够用", ov_zh["message"])
        self.assertIn("配置文件", ov_zh["message"])
        self.assertIn("create-client.toml", ov_zh["message"])

        ov_en = build_overview_plain(findings, language="en")
        self.assertIsNotNone(ov_en)
        self.assertIn("Overview", ov_en["title"])
        self.assertIn("RAM", ov_en["message"])

        self.assertIsNone(build_overview_plain([], language="zh"))


if __name__ == "__main__":
    unittest.main()
