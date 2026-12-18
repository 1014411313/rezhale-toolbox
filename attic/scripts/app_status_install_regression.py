#!/usr/bin/env python3
"""App 状态读源 + 模块安装判定的回归。

两部分：
1) 源码级检查 ToolboxRuntimeBridge.android.kt + StatusSourceCache.kt：面板 700ms 读状态时先取共享快照，
   读不到的 sysfs 节点/快照文件要进冷却，不再每拍刷 SELinux denial；有权限时仍直读。
   NodeDenied/冷却等策略已移到 StatusSourceCache.kt，断言跟着读两个文件。
2) 用真实 JVM 跑 scripts/status_source_test.py（动态行为，替代纯文本检查），并隔离运行
   从 bridge 提取的 runAsRoot：su 替为 sh，验证退出码和真实 30 秒超时终止，不执行 root。
3) 沙箱里跑真实 customize.sh：pm/dumpsys 用桩，路径改到临时目录，断言安装失败/
   版本不一致/读不到版本时都不报「已安装且与模块版本一致」，且绝不自动卸载旧 App。

用法：python3 scripts/app_status_install_regression.py
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "ToolboxApp/app/src/androidMain/kotlin/com/hyperos/xj/runtime/ToolboxRuntimeBridge.android.kt"
STATUS_CACHE = ROOT / "ToolboxApp/app/src/androidMain/kotlin/com/hyperos/xj/runtime/StatusSourceCache.kt"
STATUS_TEST_DRIVER = ROOT / "scripts/status_source_test.py"
CUSTOMIZE = ROOT / "dist/HyperOS_XJ_New/customize.sh"
SESSION_ROOT = None

PM_STUB = """#!/bin/sh
echo "pm $*" >> "$CALL_LOG"
case "$1" in
  install)
    echo "${PM_INSTALL_OUT:-Success}"
    [ "${PM_INSTALL_OK:-1}" = "1" ] && exit 0
    exit 1 ;;
  path)
    [ "${PM_PATH_OK:-1}" = "1" ] || exit 1
    echo "package:/data/app/~~x/com.hyperos.xj-y/base.apk"
    exit 0 ;;
esac
exit 0
"""

DUMPSYS_STUB = """#!/bin/sh
echo "dumpsys $*" >> "$CALL_LOG"
[ "${DUMPSYS_OK:-1}" = "1" ] || exit 0
[ "$1" = "package" ] || exit 0
[ "$2" = "com.hyperos.xj" ] || exit 0
echo "Packages:"
echo "  Package [com.hyperos.xj] (8f2a):"
echo "    versionCode=${DUMPSYS_VC:-368} minSdk=23 targetSdk=37"
echo "    versionName=${DUMPSYS_VN:-3.1.58}"
exit 0
"""

GETPROP_STUB = """#!/bin/sh
case "$1" in ro.board.platform) echo "${TEST_PLATFORM:-}";; esac
exit 0
"""

NOOP_STUB = """#!/bin/sh
exit 0
"""

CP_STUB = """#!/bin/sh
case "$*" in
  *"${MIGRATION_CP_FAIL:-/__never__}"*) exit 1 ;;
esac
exec /bin/cp "$@"
"""

UI_PRINT_STUB = """#!/bin/sh
printf '%s\n' "$*"
"""

# 隔离旧 daemon 扫描：默认用宿主 timeout 执行沙箱脚本，支持注入 timeout 失败。
TIMEOUT_STUB = """#!/bin/sh
[ "${TIMEOUT_FORCE_RC:-0}" = "0" ] || exit "$TIMEOUT_FORCE_RC"
exec /usr/bin/timeout "$@"
"""

STUBS = {
    "pm": PM_STUB,
    "dumpsys": DUMPSYS_STUB,
    "getprop": GETPROP_STUB,
    "set_perm": NOOP_STUB,
    "set_perm_recursive": NOOP_STUB,
    "ui_print": UI_PRINT_STUB,
    "timeout": TIMEOUT_STUB,
    "cp": CP_STUB,
}

MODULE_PROP = "id=rezhale_toolbox\nname=热炸了工具箱\nversion=3.1.58\nversionCode=368\n"
SETTINGS_CONF = "dev_code=\n"


class Case:
    def __init__(self, sb, proc):
        self.sb = sb
        self.out = proc.stdout
        self.fails = []

    def calls(self, prefix):
        log = (self.sb / "calls.log").read_text(errors="replace").splitlines()
        return [line for line in log if line.startswith(prefix)]

    def has(self, text, what):
        if text not in self.out:
            self.fails.append("%s（输出缺少 %r）\n--- 输出 ---\n%s" % (what, text, self.out))

    def lacks(self, text, what):
        if text in self.out:
            self.fails.append("%s（输出不应含 %r）\n--- 输出 ---\n%s" % (what, text, self.out))

    def eq(self, got, want, what):
        if got != want:
            self.fails.append("%s（期望 %s，实际 %s）" % (what, want, got))


def run_installer(name, env_extra=None, drop_apk=False, existing_settings=None, existing_data=None,
                  existing_data_symlinks=None, legacy_data=None, legacy_data_symlinks=None,
                  legacy_data_root_file=False, legacy_module_prop=None, legacy_module_files=None,
                  old_dir_data=None, old_dir_prop="id=rezhale_toolbox\n", old_dir_symlinks=None,
                  proc_cmdlines=None,
                  uninstalling=False):
    sb = SESSION_ROOT / name
    if sb.exists():
        shutil.rmtree(sb)
    (sb / "bin").mkdir(parents=True)
    (sb / "moddir/app").mkdir(parents=True)
    (sb / "moddir/battery/config").mkdir(parents=True)
    (sb / "calls.log").write_text("")
    proc_root = sb / "proc"
    proc_root.mkdir()
    for pid, args in (proc_cmdlines if proc_cmdlines is not None else {"99999998": b"unrelated\\0worker\\0"}).items():
        proc_dir = proc_root / str(pid)
        proc_dir.mkdir()
        args = args.replace(b"__OLD_DIR_ENGINE__", str(sb / "data/adb/modules/rezhale_toolbox/engine/xjdaemon.sh").encode())
        (proc_dir / "cmdline").write_bytes(args)
    for stub, text in STUBS.items():
        p = sb / "bin" / stub
        p.write_text(text)
        p.chmod(0o755)
    (sb / "moddir" / "module.prop").write_text(MODULE_PROP)
    (sb / "moddir" / "battery/config/settings.conf").write_text(SETTINGS_CONF)
    for template in ("default_settings.json", "default_settings.mtk.json"):
        shutil.copyfile(CUSTOMIZE.parent / template, sb / "moddir" / template)
    if existing_settings is not None:
        config = sb / "data/adb/rezhale_toolbox/config"
        config.mkdir(parents=True)
        (config / "settings.json").write_text(existing_settings)
    for relative, value in (existing_data or {}).items():
        path = sb / "data/adb/rezhale_toolbox" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else value.encode())
    for relative, target in (existing_data_symlinks or {}).items():
        path = sb / "data/adb/rezhale_toolbox" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(target)
    if legacy_data is not None or legacy_data_symlinks or legacy_data_root_file:
        old_root = sb / "data/adb/HyperOS_XJ"
        if legacy_data_root_file:
            old_root.parent.mkdir(parents=True, exist_ok=True)
            old_root.write_text("not a directory")
        for relative, value in (legacy_data or {}).items():
            path = old_root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value if isinstance(value, bytes) else value.encode())
        for relative, target in (legacy_data_symlinks or {}).items():
            path = old_root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(target)
    if old_dir_data is not None or old_dir_symlinks:
        old_dir = sb / "data/adb/modules/rezhale_toolbox"
        old_dir.mkdir(parents=True, exist_ok=True)
        (old_dir / "module.prop").write_text(old_dir_prop)
        for relative, value in (old_dir_data or {}).items():
            path = old_dir / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value if isinstance(value, bytes) else value.encode())
        for relative, target in (old_dir_symlinks or {}).items():
            path = old_dir / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(target)
    if legacy_module_prop is not None:
        legacy_module = sb / "data/adb/modules/HyperOS_XJ"
        legacy_module.mkdir(parents=True)
        (legacy_module / "module.prop").write_text(legacy_module_prop)
        for relative, value in (legacy_module_files or {}).items():
            path = legacy_module / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value if isinstance(value, bytes) else value.encode())
    if uninstalling:
        marker = sb / "data/adb/rezhale_toolbox/state/uninstalling"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("1")
    if not drop_apk:
        (sb / "moddir/app/rezhale_toolbox.apk").write_text("fake apk")

    # 绝对路径全部落到沙箱：绝不碰真实 /data/adb。
    script = CUSTOMIZE.read_text()
    script = script.replace("/data/adb", str(sb / "data/adb"))
    script = script.replace("/proc/", str(sb / "proc") + "/")
    target = sb / "customize.sh"
    target.write_text(script)

    env = dict(os.environ)
    env["PATH"] = "%s:%s" % (sb / "bin", env.get("PATH", "/usr/bin:/bin"))
    env["MODPATH"] = str(sb / "moddir")
    env["CALL_LOG"] = str(sb / "calls.log")
    if "TIMEOUT_FORCE_RC" in (env_extra or {}):
        env["TIMEOUT_FORCE_RC"] = str(env_extra["TIMEOUT_FORCE_RC"])
    _cp_fail = (env_extra or {}).get("MIGRATION_CP_FAIL")
    if _cp_fail == "old_dir":
        env["MIGRATION_CP_FAIL"] = str(sb / "data/adb/modules/rezhale_toolbox")
    elif _cp_fail == "old_module":
        env["MIGRATION_CP_FAIL"] = str(sb / "data/adb/modules/HyperOS_XJ")
    else:
        env["MIGRATION_CP_FAIL"] = str(sb / "data/adb/HyperOS_XJ") if _cp_fail else "/__never__"
    env.update({key: value for key, value in (env_extra or {}).items() if key != "MIGRATION_CP_FAIL"})
    proc = subprocess.run(["sh", str(target)], env=env, capture_output=True, text=True)
    case = Case(sb, proc)
    case.returncode = proc.returncode
    case.stderr = proc.stderr
    return case


def check_bridge_source():
    """读源策略：bridge 负责三路取舍，StatusSourceCache.kt 负责读/冷却，两个文件一起查。"""
    fails = []
    bridge = BRIDGE.read_text()
    cache = STATUS_CACHE.read_text() if STATUS_CACHE.is_file() else ""
    if not cache:
        fails.append("缺少数据源策略文件 StatusSourceCache.kt")

    def need(text, what, haystack=None):
        if text not in (haystack if haystack is not None else bridge):
            fails.append("缺少：%s" % what)

    read_status = bridge.split("override suspend fun readStatus()", 1)
    if len(read_status) != 2:
        fails.append("bridge 找不到 readStatus 实现")
    else:
        head = read_status[1].split("private fun rootBaseCached", 1)[0]
        snap_at = head.find("sourceCache.readSnapshot(")
        live_at = head.find("readSysfsLive(sourceCache)")
        if snap_at < 0 or live_at < 0:
            fails.append("readStatus 里没有同时读快照和 sysfs")
        elif snap_at > live_at:
            fails.append("readStatus 应先读共享快照再读 sysfs（当前 sysfs 更早）")
        need("pickLiveSource(", "三路数据源取舍", head)
        need("ROOT_WITH_LIVE", "缺字段实时值与 root 基底合并", head)
        need("PARTIAL_LIVE", "无基底时明确标部分字段", head)
        need("hasLiveCore(live)", "关键字段齐全判定", head)
        need("rootBaseCached()", "root 基底限频缓存", head)
        need("if (out.isEmpty()) cache.markUnreadable(bat, SOURCE_RETRY_MS)", "整组不可读时整组退避")

    if "file.isFile" in bridge:
        fails.append("bridge 不应再用 File.isFile 预检（会把 EACCES 吞成不存在）")
    if "File(bat).isDirectory" in bridge:
        fails.append("bridge 不应再用 isDirectory 预检目录（会吞权限）")
    if "permissive" in bridge or "setenforce" in bridge:
        fails.append("不允许通过 SELinux permissive 绕过")
    if "pm uninstall" in bridge:
        fails.append("bridge 不应卸载 App")

    root_marker = "    private suspend fun runAsRoot("
    if root_marker not in bridge:
        fails.append("runAsRoot 必须可挂起，阻塞读取不能直接包 withTimeout")
    else:
        root = bridge.split(root_marker, 1)[1].split("\n}\n", 1)[0]
        need("withTimeout(30_000L) {", "一般 Root 命令 30 秒超时", root)
        need("suspendCancellableCoroutine { continuation ->", "阻塞读取与可取消等待分离", root)
        need("Dispatchers.IO.dispatch(continuation.context, Runnable {", "阻塞读取在 IO 工作线程运行", root)
        need("continuation.invokeOnCancellation { processRef.get()?.destroy() }",
             "超时取消销毁已启动的进程", root)
        need("processRef.set(process)", "记录待销毁进程", root)
        need("if (!continuation.isActive) {\n                                process.destroy()\n",
             "超时与进程启动竞争时销毁新进程", root)
        need("val code = process.waitFor()", "正常结束读取真实退出码", root)
        need("continuation.resume(ExecResult(output.trim(), code))", "正常结果保留输出与退出码", root)
        need("catch (_: kotlinx.coroutines.TimeoutCancellationException)", "超时转为失败结果", root)
        need('ExecResult("Root 命令超时（30 秒）", -1)', "超时返回明确失败而非成功", root)
        if "destroyForcibly" in root:
            fails.append("runAsRoot 不应调用 API26 才有的 destroyForcibly（App 支持 API23）")

    need("class NodeDenied", "权限拒绝时中断本轮采样的标记", cache)
    need("fun readNode(", "节点读取策略", cache)
    need("fun readSnapshot(", "快照读取策略", cache)
    need("fun isDenied(", "EACCES/SecurityException 判定", cache)
    need('msg.contains("EACCES")', "SELinux 拒绝的 EACCES 识别", cache)
    need("fun isMissing(", "ENOENT 与权限拒绝区分", cache)
    need("hasLiveCore(", "关键字段齐全判定", cache)
    need("pickLiveSource(", "三路取舍函数", cache)
    need(
        "markUnreadable(path, if (isMissing(t)) missingRetryMs else deniedRetryMs)",
        "快照异常按 ENOENT/其它分别退避（权限拒绝的 60s 不会被 5s 覆盖）",
        cache,
    )
    if "it.readText()" not in cache:
        fails.append("StatusSourceCache 应直接 readText（否则 EACCES 被预检吞掉）")
    if cache.count("markUnreadable(") < 4:
        fails.append("冷却登记点太少（节点/快照/异常都要覆盖）")
    return fails


def check_status_source_behavior():
    """用真实 JVM 跑 StatusSourceCache 行为测试，代替纯文本断言。"""
    if not STATUS_TEST_DRIVER.is_file():
        return ["缺少 scripts/status_source_test.py"]
    proc = subprocess.run(
        [sys.executable, str(STATUS_TEST_DRIVER)], capture_output=True, text=True,
    )
    out = (proc.stdout + proc.stderr).strip()
    if proc.returncode != 0:
        return ["动态行为测试未通过（rc=%d）：\n%s" % (proc.returncode, out[-2000:])]
    if "ALL PASS" not in out:
        return ["动态行为测试未输出 ALL PASS：\n%s" % out[-2000:]]
    return []


def check_root_command_behavior():
    """缓存编译器编译真实方法体；仅替换 su 为 sh，保留完整 30 秒定时。"""
    from status_source_test import compiler_classpath, newest_jar

    jars = [newest_jar(group, artifact) for group, artifact in [
        ("org.jetbrains.kotlin", "kotlin-compiler-embeddable"),
        ("org.jetbrains.kotlin", "kotlin-stdlib"),
        ("org.jetbrains.kotlin", "kotlin-reflect"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm"),
        ("org.jetbrains", "annotations"),
    ]]
    java = shutil.which("java")
    if not java or not all(jars):
        return ["SKIP 缺少缓存 Kotlin 编译器/JVM，无法实测 Root 超时"]
    bridge = BRIDGE.read_text()
    marker = "    private suspend fun runAsRoot("
    if marker not in bridge:
        return ["找不到可挂起的 runAsRoot，无法实测 Root 超时"]
    method = marker + bridge.split(marker, 1)[1].split("\n}\n", 1)[0]
    if method.count('ProcessBuilder("su",') != 1:
        return ["无法确认唯一 su 启动点，拒绝运行非隔离 Root 测试"]
    method = method.replace('ProcessBuilder("su",', 'ProcessBuilder("sh",')
    common = BRIDGE.parents[6] / "commonMain/kotlin/com/hyperos/xj/runtime/ToolboxRuntimeBridge.kt"
    common_source = common.read_text()
    result_type = "data class ExecResult(" + common_source.split("data class ExecResult(", 1)[1].split("expect fun", 1)[0]
    engine = "object Engine {" + common_source.split("object Engine {", 1)[1].split("internal fun parseKv", 1)[0]
    source = r'''
import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.util.concurrent.atomic.AtomicReference
import kotlinx.coroutines.*
import kotlin.coroutines.resume

object AppVisibility { object visible { val value = true } }
''' + result_type + engine + method + r'''

fun main(args: Array<String>) = runBlocking {
    for ((command, code, output) in listOf(
        Triple("printf '  ok  \n'; exit 0", 0, "ok"),
        Triple("printf failure >&2; exit 7", 7, "failure"),
    )) {
        val result = runAsRoot(command)
        check(result.exitCode == code && result.output == output) { result }
        check(result.success == (code == 0)) { result }
        println("PASS Root 正常结束：退出码 $code，输出及 success 正确")
    }
    val pidFile = File(args.single())
    val started = System.nanoTime()
    val result = runAsRoot("echo \$\$ > '${pidFile.absolutePath}'; exec sleep 60")
    val elapsedMs = (System.nanoTime() - started) / 1_000_000
    val process = ProcessHandle.of(pidFile.readText().trim().toLong()).orElse(null)
    try {
        check(result.exitCode == -1 && !result.success) { result }
        check(result.output == "Root 命令超时（30 秒）") { result }
        check(elapsedMs in 29_000L..35_000L) { "超时耗时异常：${elapsedMs}ms" }
        withTimeout(2_000L) {
            while (process?.isAlive == true) delay(10L)
        }
        println("PASS Root 超时：${elapsedMs}ms，进程已终止，返回 -1/失败结果")
    } finally {
        if (process?.isAlive == true) process.destroyForcibly()
    }
    println("ALL PASS Root 命令行为 3/3")
}
'''
    with tempfile.TemporaryDirectory(prefix="xj-root-test-") as tmp:
        out = Path(tmp)
        test = out / "RootCommandTest.kt"
        test.write_text(source)
        runtime_cp = compiler_classpath([jars[1], jars[3], jars[4]])
        compiled = subprocess.run([
            java, "-cp", compiler_classpath(jars), "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",
            "-no-stdlib", "-no-reflect", "-classpath", runtime_cp,
            "-d", str(out), str(test),
        ], capture_output=True, text=True, timeout=60)
        if compiled.returncode != 0:
            return ["Root 隔离 JVM 编译失败：\n" + compiled.stdout + compiled.stderr]
        ran = subprocess.run([
            java, "-cp", str(out) + os.pathsep + runtime_cp,
            "RootCommandTestKt", str(out / "command.pid"),
        ], capture_output=True, text=True, timeout=45)
        output = (ran.stdout + ran.stderr).strip()
        if ran.returncode != 0 or "ALL PASS Root 命令行为 3/3" not in output:
            return ["Root 隔离 JVM 行为失败（rc=%d）：\n%s" % (ran.returncode, output)]
        print(output)
    return []


def _run_cases():
    results = []

    c = run_installer("install_fail", env_extra={
        "PM_INSTALL_OK": "0",
        "PM_INSTALL_OUT": "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE]",
        "DUMPSYS_VC": "368",
        "DUMPSYS_VN": "3.1.58",
    })
    c.has("App 安装失败", "安装失败：要报失败")
    c.has("INSTALL_FAILED_UPDATE_INCOMPATIBLE", "安装失败：要显示 pm 的失败原因")
    c.lacks("与模块版本一致", "安装失败：不能报已装好")
    c.eq(len(c.calls("pm uninstall")), 0, "安装失败：不得自动卸载旧 App")
    c.eq(len(c.calls("pm install")), 1, "安装失败：pm install 只尝试一次（不静默重试）")
    results.append(("pm install 失败：原因可见、不卸载、不报成功", c))

    c = run_installer("install_ok_match", env_extra={
        "PM_INSTALL_OK": "1", "DUMPSYS_VC": "368", "DUMPSYS_VN": "3.1.58",
    })
    c.has("与模块版本一致", "版本一致：应报一致")
    c.has("3.1.58 (368)", "版本一致：应显示实际版本")
    c.has("LSPosed", "版本一致：应保留 LSPosed 提示")
    results.append(("安装成功且版本与 module.prop 一致", c))

    c = run_installer("install_ok_stale", env_extra={
        "PM_INSTALL_OK": "1", "DUMPSYS_VC": "367", "DUMPSYS_VN": "3.1.57",
    })
    c.has("版本与模块不一致", "包没被替换：要报不一致")
    c.has("367", "包没被替换：要显示已装版本")
    c.lacks("与模块版本一致", "包没被替换：不能报一致")
    results.append(("安装返回成功但版本是旧的", c))

    c = run_installer("install_no_dumpsys", env_extra={
        "PM_INSTALL_OK": "1", "DUMPSYS_OK": "0",
    })
    c.has("读不到已装版本", "dumpsys 不可用：要说读不到版本")
    c.lacks("与模块版本一致", "dumpsys 不可用：不能报一致")
    results.append(("dumpsys 不可用不假称成功", c))

    c = run_installer("install_apk_missing", drop_apk=True, env_extra={"PM_INSTALL_OK": "1"})
    c.has("模块内缺少 APK", "缺 APK：要提示包不完整")
    c.lacks("与模块版本一致", "缺 APK：不能报已装好")
    c.eq(len(c.calls("pm install")), 0, "缺 APK：不应调 pm install")
    results.append(("模块内缺 APK 不报成功", c))

    c = run_installer("install_ok_no_path", env_extra={
        "PM_INSTALL_OK": "1", "PM_PATH_OK": "0",
    })
    c.has("查不到 com.hyperos.xj", "pm path 查不到：要提示手动安装")
    c.lacks("与模块版本一致", "pm path 查不到：不能报成功")
    results.append(("pm 报成功但查不到包", c))

    for name, platform, existing in [
        ("mtk_first", "mt6989", None),
        ("mtk_upgrade", "mt6989", '{"charge_mode":true,"charge_level":"level_4"}'),
        ("qcom_first", "sm8750", None),
    ]:
        c = run_installer(name, {"TEST_PLATFORM": platform}, existing_settings=existing)
        settings = (c.sb / "data/adb/rezhale_toolbox/config/settings.json").read_text()
        expected = existing or (CUSTOMIZE.parent / (
            "default_settings.mtk.json" if platform.startswith("mt") else "default_settings.json"
        )).read_text()
        c.eq(json.loads(settings), json.loads(expected), "实际配置采用平台模板，升级保留用户配置")
        results.append((name + " 配置初始化", c))

    c = run_installer("legacy_module_valid", legacy_module_prop="id=HyperOS_XJ\nname=old\n")
    c.eq((c.sb / "data/adb/modules/HyperOS_XJ").exists(), False,
         "旧模块 module.prop 精确 id 匹配时应清理")
    results.append(("旧模块目录仅精确 id 匹配才清理", c))

    c = run_installer("legacy_module_fake", legacy_module_prop="id=not_HyperOS_XJ\nname=other\n")
    c.eq(c.returncode, 1, "旧模块 ID 不匹配需 fail-closed")
    c.eq((c.sb / "data/adb/modules/HyperOS_XJ").exists(), True,
         "旧模块 module.prop 伪 id 必须保留")
    c.eq((c.sb / "data/adb/modules/HyperOS_XJ/disable").exists(), False,
         "不得为伪 ID 旧模块写 disable")
    c.eq(len(c.calls("pm install")), 0, "伪 ID 旧模块不得继续安装 APK")
    c.has("未删除/禁用", "伪 id 应明确未删除或禁用")
    results.append(("伪旧模块 id 保留目录", c))

    module_dtbo = b"module DTBO bytes\x00protected"
    c = run_installer(
        "legacy_module_dtbo", legacy_module_prop="id=HyperOS_XJ\n",
        legacy_module_files={"battery/state/dtbo_backup/image.bin": module_dtbo},
    )
    module_dtbo_path = c.sb / "data/adb/rezhale_toolbox/battery/state/dtbo_backup/image.bin"
    c.eq(c.returncode, 0, "准确 ID 的旧模块 DTBO backup 应迁移后清理")
    c.eq((c.sb / "data/adb/modules/HyperOS_XJ").exists(), False,
         "DTBO backup 校验迁移后才删除准确 ID 的旧模块目录")
    c.eq(module_dtbo_path.read_bytes(), module_dtbo, "旧模块 DTBO bytes 不变")
    c.eq(hashlib.sha256(module_dtbo_path.read_bytes()).hexdigest(),
         hashlib.sha256(module_dtbo).hexdigest(), "旧模块 DTBO SHA-256 不变")
    c.has("DTBO 备份迁移校验完成", "备份迁移完成应提示")
    results.append(("旧模块 DTBO backup 校验迁移后删除旧目录", c))

    dtbo_bytes = b"DTBO backup bytes\x00unchanged"
    legacy_files = {
        "config/settings.json": '{"old":true}',
        "state/legacy.state": "legacy-state",
        "battery/state/dtbo_backup/image.bin": dtbo_bytes,
        "battery/config/settings.conf": "battery_old=1\n",
        "backup/thermal-config/thermal.conf": "thermal-backup",
    }
    c = run_installer("legacy_data_dtbo", legacy_data=legacy_files)
    old_root = c.sb / "data/adb/HyperOS_XJ"
    old_dtbo = c.sb / "data/adb/rezhale_toolbox/battery/state/dtbo_backup/image.bin"
    c.eq(c.returncode, 0, "旧数据 DTBO/thermal backup 验证成功后应完成迁移")
    c.eq((c.sb / "data/adb/rezhale_toolbox/config/settings.json").read_text(),
         '{"old":true}', "旧配置缺项应迁移")
    c.eq((c.sb / "data/adb/rezhale_toolbox/state/legacy.state").read_text(),
         "legacy-state", "旧 state 缺项应迁移")
    c.eq((c.sb / "data/adb/rezhale_toolbox/battery/settings.conf").read_text(),
         "battery_old=1\n", "旧 battery settings.conf 缺项应迁移")
    c.eq((c.sb / "data/adb/rezhale_toolbox/backup/thermal-config/thermal.conf").read_text(),
         "thermal-backup", "旧 thermal backup 缺项应迁移")
    c.eq(old_dtbo.read_bytes(), dtbo_bytes, "DTBO backup 迁移后 bytes 不变")
    c.eq(hashlib.sha256(old_dtbo.read_bytes()).hexdigest(),
         hashlib.sha256(dtbo_bytes).hexdigest(), "DTBO backup 迁移后 SHA-256 不变")
    c.eq(old_root.exists(), False, "迁移验证成功后清理旧数据根")
    c.has("迁移校验完成并清理", "旧数据清理应提示")
    results.append(("旧数据缺项与 DTBO/thermal backup 完整迁移", c))

    c = run_installer("legacy_data_copy_failure", legacy_data={"state/missing.state": "old"},
                      env_extra={"MIGRATION_CP_FAIL": "1"}, uninstalling=True)
    c.eq(c.returncode, 1, "旧数据复制失败应停止安装且返回非零")
    c.eq((c.sb / "data/adb/HyperOS_XJ").exists(), True, "迁移失败必须保留源根")
    c.eq(len(c.calls("pm install")), 0, "旧数据复制失败必须阻止 APK 安装")
    c.eq((c.sb / "data/adb/rezhale_toolbox/state/uninstalling").exists(), True,
         "迁移失败时不得提前清除 uninstalling marker")
    c.has("迁移失败", "迁移失败应提示")
    c.eq((c.sb / "data/adb/rezhale_toolbox/state/missing.state").exists(), False,
         "失败复制不应生成伪成功文件")
    results.append(("旧数据迁移失败提示并保留源目录", c))

    c = run_installer("legacy_data_root_regular_file", legacy_data_root_file=True)
    c.eq(c.returncode, 1, "旧数据根为普通文件必须 fail-closed")
    c.eq((c.sb / "data/adb/HyperOS_XJ").is_file(), True,
         "旧数据根普通文件必须保留")
    c.eq(len(c.calls("pm install")), 0, "非目录旧数据根必须阻止 APK 安装")
    c.has("旧数据根不是安全目录", "非目录旧数据根应说明中止")
    results.append(("旧数据根非目录保留并中止", c))

    c = run_installer("legacy_proc_empty", legacy_data={"state/legacy.state": "keep"},
                      proc_cmdlines={})
    c.eq(c.returncode, 1, "proc 无任何可扫描进程时应 fail-closed")
    c.eq((c.sb / "data/adb/HyperOS_XJ").exists(), True,
         "proc 扫描为空时保留旧数据源")
    c.eq(len(c.calls("pm install")), 0, "proc 扫描为空必须阻止 APK 安装")
    c.has("无法确认旧引擎已停止", "proc 扫描为空须报告无法确认")
    results.append(("proc 为空时不假定旧 daemon 已停止", c))

    c = run_installer("legacy_daemon_kill_failure", legacy_data={"state/legacy.state": "keep"},
                      old_dir_data={"state/active.state": "keep"},
                      proc_cmdlines={"99999999": b"sh\\0__OLD_DIR_ENGINE__\\0"})
    c.eq(c.returncode, 1, "精确旧 daemon TERM 失败时应 fail-closed")
    c.eq((c.sb / "data/adb/HyperOS_XJ").exists(), True,
         "TERM 失败时保留旧数据源")
    c.eq((c.sb / "data/adb/modules/rezhale_toolbox").exists(), True,
         "TERM 失败时保留活动模块根")
    c.eq(len(c.calls("pm install")), 0, "TERM 失败必须阻止 APK 安装")
    c.has("无法确认旧引擎已停止", "TERM 失败须报告无法确认")
    results.append(("精确旧 daemon TERM 失败保留来源并中止", c))

    c = run_installer("legacy_daemon_stop_failure", legacy_data={"state/legacy.state": "keep"},
                      old_dir_data={"state/active.state": "keep"},
                      env_extra={"TIMEOUT_FORCE_RC": "124"})
    c.eq(c.returncode, 1, "旧 daemon 扫描/停止 timeout 非零必须 fail-closed")
    c.eq((c.sb / "data/adb/HyperOS_XJ").exists(), True,
         "停止确认失败时保留旧数据根")
    c.eq((c.sb / "data/adb/modules/rezhale_toolbox").exists(), True,
         "停止确认失败时保留活动模块根")
    c.eq(len(c.calls("pm install")), 0, "旧 daemon 停止确认失败必须阻止 APK 安装")
    c.has("无法确认旧引擎已停止", "停止确认失败应提示")
    results.append(("旧 daemon 停止确认失败保留所有源并中止", c))

    c = run_installer("legacy_data_clean", legacy_data={"state/missing.state": "old"})
    c.eq((c.sb / "data/adb/rezhale_toolbox/state/missing.state").read_text(), "old",
         "安全数据应先复制并验证")
    c.eq((c.sb / "data/adb/HyperOS_XJ").exists(), False,
         "迁移成功且无重要剩余内容时删除旧根")
    c.has("迁移校验完成并清理", "旧根清理应提示")
    results.append(("旧数据迁移成功且无剩余重要子树时清根", c))

    c = run_installer("legacy_data_config_conflict", legacy_data={
        "config/settings.json": '{"legacy":true}',
        "state/keep.state": "keep",
    }, existing_settings='{"current":true}')
    c.eq(c.returncode, 1, "配置冲突应停止安装，不静默覆盖或继续")
    c.eq((c.sb / "data/adb/HyperOS_XJ").exists(), True, "冲突时保留旧数据源")
    c.eq((c.sb / "data/adb/rezhale_toolbox/config/settings.json").read_text(),
         '{"current":true}', "配置冲突不得覆盖现有配置")
    c.eq(len(c.calls("pm install")), 0, "迁移冲突必须阻止 APK 安装")
    results.append(("旧配置冲突不覆盖并 fail-closed", c))

    old_dtbo = b"old module backup\\x00bytes"
    old_thermal = b"thermal backup\\x00bytes"
    c = run_installer("old_dir_full_migration", old_dir_data={
        "config/old.json": "old-config",
        "state/old.state": "old-state",
        "battery/state/dtbo_backup/image.bin": old_dtbo,
        "backup/thermal-config/thermal.conf": old_thermal,
        "engine/xjdaemon.sh": "active-engine-resource",
    })
    dest = c.sb / "data/adb/rezhale_toolbox"
    old_module_root = c.sb / "data/adb/modules/rezhale_toolbox"
    c.eq(c.returncode, 0, "正确 module.prop ID 的旧路径迁移应成功")
    c.eq(old_module_root.is_dir(), True,
         "活动模块根必须保留给 Magisk/KSU 完成 modules_update 生命周期")
    c.eq((old_module_root / "module.prop").read_text(), "id=rezhale_toolbox\n",
         "升级安装阶段不得删除活动模块 module.prop")
    c.eq((old_module_root / "engine/xjdaemon.sh").read_text(), "active-engine-resource",
         "升级安装阶段不得删除活动模块 engine 资源")
    c.eq((dest / "config/old.json").read_text(), "old-config", "旧模块路径 config 缺项迁移")
    c.eq((dest / "state/old.state").read_text(), "old-state", "旧模块路径 state 缺项迁移")
    c.eq((dest / "battery/state/dtbo_backup/image.bin").read_bytes(), old_dtbo,
         "旧同 ID 模块 DTBO backup 字节不变")
    c.eq(hashlib.sha256((dest / "battery/state/dtbo_backup/image.bin").read_bytes()).hexdigest(),
         hashlib.sha256(old_dtbo).hexdigest(), "旧同 ID 模块 DTBO backup SHA-256 不变")
    c.eq((dest / "backup/thermal-config/thermal.conf").read_bytes(), old_thermal,
         "旧模块 thermal backup 字节不变")
    results.append(("旧同 ID module data/DTBO/thermal backup 验证迁移且保留活动模块根", c))

    c = run_installer("old_dir_dtbo_collision", old_dir_data={
        "battery/state/dtbo_backup/image.bin": b"source-bytes",
    }, existing_data={"battery/state/dtbo_backup/image.bin": b"different-target"})
    c.eq(c.returncode, 1, "DTBO 同名异内容必须 fail-closed")
    c.eq((c.sb / "data/adb/modules/rezhale_toolbox").exists(), True,
         "DTBO 冲突时必须保留旧模块源")
    c.eq((c.sb / "data/adb/rezhale_toolbox/battery/state/dtbo_backup/image.bin").read_bytes(),
         b"different-target", "DTBO 冲突不得覆盖目标")
    c.eq(len(c.calls("pm install")), 0, "DTBO 冲突必须阻止 APK 安装")
    results.append(("DTBO 目标同名冲突保留两端并中止", c))

    c = run_installer("old_dir_destination_symlink", old_dir_data={"config/settings.json": "source"},
                      existing_data_symlinks={"config/settings.json": "/etc/passwd"})
    target_link = c.sb / "data/adb/rezhale_toolbox/config/settings.json"
    c.eq(c.returncode, 1, "目标文件 symlink 不得被读取/覆盖")
    c.eq(target_link.is_symlink(), True, "保留原目标 symlink")
    c.eq((c.sb / "data/adb/modules/rezhale_toolbox").exists(), True,
         "目标 symlink 冲突时保留旧模块源")
    c.eq(len(c.calls("pm install")), 0, "目标 symlink 冲突必须阻止 APK 安装")
    results.append(("迁移目标 symlink 保留且不跟随", c))

    c = run_installer("old_dir_fake_id", old_dir_data={"state/old.state": "old"},
                      old_dir_prop="id=other_module\n")
    c.eq(c.returncode, 1, "旧同名路径 ID 不匹配时 fail-closed")
    c.eq((c.sb / "data/adb/modules/rezhale_toolbox").exists(), True,
         "伪 ID 模块目录不得删除")
    c.eq(len(c.calls("pm install")), 0, "伪 ID 模块必须阻断 APK 安装")
    results.append(("旧同名模块伪 ID 保留且阻止安装", c))

    c = run_installer("old_dir_copy_failure", old_dir_data={"state/failed.state": "old"},
                      env_extra={"MIGRATION_CP_FAIL": "old_dir"})
    c.eq(c.returncode, 1, "旧模块源 copy 失败应返回非零")
    c.eq((c.sb / "data/adb/modules/rezhale_toolbox").exists(), True,
         "旧模块 copy 失败时必须保留旧模块")
    c.has("迁移未完整验证", "copy 失败需输出错误记录")
    c.eq(len(c.calls("pm install")), 0, "copy 失败必须阻止 APK 安装")
    results.append(("旧同 ID 模块 copy fail 保留源并中止", c))

    c = run_installer("old_dir_symlink", old_dir_data={"state/old.state": "old"},
                      old_dir_symlinks={"state/linked": "old.state"})
    c.eq(c.returncode, 1, "源树含 symlink 时应 fail-closed")
    c.eq((c.sb / "data/adb/modules/rezhale_toolbox/state/linked").is_symlink(), True,
         "不迁移或跟随旧源 symlink")
    c.eq((c.sb / "data/adb/modules/rezhale_toolbox").exists(), True,
         "symlink 检测失败时保留旧模块目录")
    c.eq(len(c.calls("pm install")), 0, "symlink fail-closed 必须阻止 APK 安装")
    results.append(("旧同 ID 源 symlink 保留并中止", c))

    c = run_installer("legacy_data_symlink", legacy_data={"state/old.state": "old"},
                      legacy_data_symlinks={"state/linked": "old.state"})
    c.eq(c.returncode, 1, "旧数据源树含 symlink 时应 fail-closed")
    c.eq((c.sb / "data/adb/HyperOS_XJ/state/linked").is_symlink(), True,
         "旧数据源 symlink 不跟随且保留")
    results.append(("旧数据源 symlink 保留并中止", c))

    c = run_installer("upgrade_clears_uninstalling", uninstalling=True)
    state = c.sb / "data/adb/rezhale_toolbox/state"
    c.eq((state / "uninstalling").exists(), False, "升级完成应清本模块停机标记")
    c.eq((state / "other-state").exists(), False, "fixture 中不存在其他 state 标记")
    c.has("清理本模块卸载停机标记", "清标记应提示升级可启动")
    results.append(("升级只清理本模块 uninstalling 标记", c))

    return results


def uninstall_cases():
    source = (CUSTOMIZE.parent / "uninstall.sh").read_text()
    helper_start = source.index("hash_tree() (")
    helper_end = source.index("cleanup_state_markers() {")
    helpers = source[helper_start:helper_end]
    restore_start = source.index('if sh "$MODDIR/engine/xjdaemon.sh" --uninstall-restore; then')
    restore_end = source.index("  if make_user_backup; then", restore_start)
    restore_flow = source[restore_start:restore_end]
    cleanup_start = helper_end
    cleanup_end = source.index("\n}\n", cleanup_start) + 3
    cleanup = source[cleanup_start:cleanup_end]
    gate_start = source.index('if [ -z "$_restore_failed" ] && [ "$_backup_ok" = 1')
    report_start = source.index('\n_rep=', gate_start)
    gate = source[gate_start:report_start]
    report_flow = source[report_start:]
    results = []
    for name, failed_step, backup_mode, fail_mode in [
        ("all_ok", "", "ok", ""),
        ("apply_failed", "apply", "ok", ""),
        ("all_failed", "all", "ok", ""),
        ("tar_fallback", "", "zip_fail", ""),
        ("backup_failed", "", "all_fail", ""),
        ("report_failed", "", "ok", "report"),
        ("marker_failed", "", "ok", "marker"),
    ]:
        sb = SESSION_ROOT / name
        data = sb / "data"
        (data / "config").mkdir(parents=True)
        (data / "config/settings.json").write_text('{"preserve":true}')
        dtbo = data / "battery/state/dtbo_backup/image.bin"
        dtbo.parent.mkdir(parents=True)
        dtbo.write_bytes(b"keep DTBO bytes")
        state = data / "state"
        state.mkdir()
        for marker in ("uninstalling", "uninstall.started", "daemon.pid"):
            (state / marker).write_text("keep until cleanup gate")
        download = sb / "Download"
        download.mkdir()
        recovery = sb / "recovery"
        recovery.mkdir()
        module_root = sb / "modules"
        module = module_root / "rezhale_toolbox"
        (module / "engine").mkdir(parents=True)
        (module / "module.prop").write_text("id=rezhale_toolbox\\n")
        (module / "uninstall.sh").write_text("fixture")
        engine = module / "engine/xjdaemon.sh"
        engine.write_text("""#!/bin/sh
printf '%s\n' "$*" >> "$CALL_LOG"
printf '%s\n' "$RESTORE_RESULTS" > "$STATE/uninstall.restore.results"
exit 0
""")
        engine.chmod(0o755)
        (sb / "bin").mkdir()
        zip_stub = sb / "bin/zip"
        zip_stub.write_text("""#!/bin/sh
printf '%s\\n' "zip" >> "$BACKUP_LOG"
case "$BACKUP_MODE" in
  zip_fail|all_fail) printf partial > "$2"; exit 1 ;;
esac
exec /usr/bin/zip "$@"
""")
        zip_stub.chmod(0o755)
        tar_stub = sb / "bin/tar"
        tar_stub.write_text("""#!/bin/sh
if [ "$1" = "-czf" ]; then
  printf '%s\n' "tar" >> "$BACKUP_LOG"
  case "$BACKUP_MODE" in all_fail) printf partial > "$2"; exit 1 ;; esac
fi
exec /usr/bin/tar "$@"
""")
        tar_stub.chmod(0o755)
        restore_labels = ["背屏叠加/时钟", "BAA挂载与PSS", "smart_fv与循环计数", "充电节点",
                          "禁用引擎", "温控默认", "公版PPS验证节点"]
        restore_rc = {label: "0" for label in restore_labels}
        if failed_step == "all":
            restore_rc = {label: "1" for label in restore_labels}
        elif failed_step == "apply":
            restore_rc["温控默认"] = "1"
        restore_results = "\n".join("%s|%s" % (label, restore_rc[label]) for label in restore_labels)
        isolated_gate = gate.replace("/data/adb/modules_update", str(module_root)).replace(
            "/data/adb/modules", str(module_root)
        )
        isolated_report_flow = report_flow.replace("/data/adb/modules_update", str(module_root)).replace(
            "/data/adb/modules", str(module_root)
        )
        isolated_cleanup = cleanup.replace(
            "cleanup_state_markers() {",
            'cleanup_state_markers() {\n  [ "${FAIL_MARKER_CLEANUP:-0}" != 1 ] || return 1',
        )
        isolated_report_flow = isolated_report_flow.replace(
            "write_uninstall_report() {",
            'write_uninstall_report() {\n  [ "${FAIL_REPORT_WRITE:-0}" != 1 ] || return 1',
        )
        script = '''log_failure() {
  _restore_failed="${_restore_failed}${_restore_failed:+、}$1"
  echo "还原失败：$1" >&2
}
''' + helpers + restore_flow + 'if make_user_backup; then :; else log_failure "用户配置备份：$_backup_msg"; fi\n' + isolated_cleanup + '\n' + isolated_gate + '\n' + isolated_report_flow + '\n'
        env = dict(os.environ, MODDIR=str(module), DATA_DIR=str(data),
                   STATE=str(state), DOWNLOAD=str(download),
                   BACKUP_BASE=str(download / "rezhale_toolbox_uninstall_test"),
                   RECOVERY_DIR=str(recovery), CALL_LOG=str(sb / "calls.log"),
                   FAILED_STEP=failed_step, BACKUP_LOG=str(sb / "backup_calls.log"),
                   FAIL_REPORT_WRITE="1" if fail_mode == "report" else "0",
                   FAIL_MARKER_CLEANUP="1" if fail_mode == "marker" else "0",
                   BACKUP_MODE=backup_mode,
                   PATH=str(sb / "bin") + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
                   _restore_failed="", _recovery_ok="1", _backup_ok="0",
                   _module_clean="0", _module_contents_msg="未处理",
                   _module_remove_msg="未启动", _module_cleanup_msg="尚未处理",
                   _recovery_msg="已准备", RESTORE_RESULTS=restore_results)
        proc = subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True)
        c = Case(sb, proc)
        c.stderr = proc.stderr
        c.eq(proc.returncode, 0, "备份与清理门片段应正常结束")
        calls = c.calls("")
        c.eq(calls, ["--uninstall-restore"], "卸载恢复通过模块引擎入口仅执行一次")
        backup_ok = backup_mode in ("ok", "zip_fail")
        c.eq(data.exists(), True, "无论清理门结果如何都必须保留用户数据目录")
        c.eq((data / "config/settings.json").read_text(),
             '{"preserve":true}', "保留原始用户配置")
        c.eq(dtbo.read_bytes(), b"keep DTBO bytes", "卸载备份流程不得修改 DTBO 回退备份")
        if backup_ok:
            suffix = "tar.gz" if backup_mode == "zip_fail" else "zip"
            archive = download / ("rezhale_toolbox_uninstall_test." + suffix)
            c.eq(archive.is_file() and archive.stat().st_size > 0, True, "成功备份产物存在且非空")
            c.eq(Path(str(archive) + ".verified").is_file(), True, "成功归档应有大小/SHA 校验清单")
            c.has("已验证：", "成功备份应报告已验证归档")
        else:
            c.has("校验失败", "归档失败应明确报告")
        backup_calls = (sb / "backup_calls.log").read_text().splitlines()
        c.eq(backup_calls, ["zip"] if backup_mode == "ok" else ["zip", "tar"],
             "zip 失败或产物无效时尝试 tar")
        should_cleanup = backup_ok and not failed_step and not fail_mode
        for marker in ("uninstalling", "uninstall.started", "daemon.pid"):
            expected_exists = True if fail_mode == "marker" else not should_cleanup
            c.eq((state / marker).exists(), expected_exists,
                 "仅完整报告与模块清理成功后清理白名单状态标记：" + marker)
        report = download / "rezhale_toolbox_uninstall_test_report.txt"
        if should_cleanup:
            c.eq(module.exists(), False, "成功路径必须验证移除模块目录")
            c.eq(recovery.exists(), False, "成功路径必须在最终报告后清理恢复包")
            c.eq(report.is_file(), True, "成功路径必须生成最终卸载报告")
            if report.is_file():
                content = report.read_text(errors="replace")
                c.eq("停机标记清理: 成功" in content, True,
                     "最终报告必须记录停机标记清理成功")
        elif fail_mode == "report":
            c.eq(module.exists(), False, "报告写入失败发生于模块内容已清理之后")
            c.eq(recovery.exists(), True, "报告失败时保留独立恢复包")
            c.eq((state / "uninstalling").exists(), True, "报告写入失败必须保留停机标记")
            c.has("卸载报告无法写入或验证", "初始报告写入失败必须进入保护路径")
        elif fail_mode == "marker":
            c.eq(module.exists(), False, "marker 清理失败发生于模块内容已清理之后")
            c.eq(recovery.exists(), True, "marker 清理失败时保留独立恢复包")
            c.eq((state / "uninstalling").exists(), True, "marker 删除失败必须恢复停机标记")
            c.has("已尝试恢复卸载停机标记", "marker 清理失败必须报告恢复标记动作")
        else:
            c.eq(module.exists(), True, "卸载失败时模块目录必须保留")
            c.eq(recovery.exists(), True, "卸载失败时独立恢复包必须保留")
        if failed_step:
            c.eq("还原失败：" in (proc.stdout + proc.stderr), True, "失败还原步骤必须报告失败")
        results.append((name + " 卸载归档/还原门与数据保留", c))
    return results

def main():
    global SESSION_ROOT
    bridge_fails = check_bridge_source()
    SESSION_ROOT = Path(tempfile.mkdtemp(prefix="xj-install-check-"))
    try:
        results = _run_cases() + uninstall_cases()
    finally:
        shutil.rmtree(SESSION_ROOT, ignore_errors=True)
    behavior_fails = check_status_source_behavior()
    root_fails = check_root_command_behavior()

    failed = 0
    if bridge_fails:
        failed += 1
        print("FAIL bridge+StatusSourceCache 读源策略")
        for item in bridge_fails:
            print("     - %s" % item)
    else:
        print("PASS bridge+StatusSourceCache 读源策略（快照优先 / 冷却 / 三路取舍 / 无 permissive）")

    if behavior_fails:
        failed += 1
        print("FAIL 数据源动态行为（真实 JVM）")
        for item in behavior_fails:
            print("     - %s" % item)
    else:
        print("PASS 数据源动态行为（真实 JVM：EACCES/ENOENT/60不被5覆盖/部分live/真0/恢复）")

    if root_fails:
        failed += 1
        print("FAIL Root 命令动态行为（隔离 JVM）")
        for item in root_fails:
            print("     - %s" % item)
    else:
        print("PASS Root 命令动态行为（隔离 JVM：退出码 / 30 秒超时 / 进程终止 / 失败结果）")

    for name, case in results:
        if case.fails:
            failed += 1
            print("FAIL %s" % name)
            for item in case.fails:
                print("     - %s" % item)
        else:
            print("PASS %s" % name)

    total = len(results) + 3
    print("%d/%d 通过" % (total - failed, total))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
