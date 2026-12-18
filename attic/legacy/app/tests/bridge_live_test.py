#!/usr/bin/env python3
import importlib.util
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RUNTIME = ROOT / "ToolboxApp/app/src"
spec = importlib.util.spec_from_file_location("runner", ROOT / "scripts/status_source_test.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

FIXTURE = '''package com.hyperos.xj.runtime
import java.io.FileNotFoundException
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.delay
import kotlin.system.measureTimeMillis

object AppVisibility {
    object visible { var value = true }
    object statusRevision { var intValue = 0 }
}
object Fixture {
    var direct = false
    var fail = false
    var partial = false
    var slow = false
    var cancelled = false
    var calls = 0
    var current = 1000000
    var voltage = 4200000
    var cell = 4200000
    val core get() = "cap=85\\nstatus=Discharging\\ntemp=390\\nvolt=$voltage\\ncell=$cell\\ncurr=$current"
    val snapshot get() = "{\\"cap\\":\\"85\\",\\"status\\":\\"Discharging\\",\\"temp\\":\\"390\\",\\"volt\\":\\"4200000\\",\\"cell\\":\\"4200000\\",\\"curr\\":\\"999000\\",\\"ts\\":\\"${System.currentTimeMillis()/1000}\\",\\"module_version\\":\\"3.1.69\\",\\"power_tier\\":\\"40\\",\\"device_name\\":\\"Test Device\\",\\"backend\\":\\"k5\\",\\"thermal_mode\\":\\"default\\",\\"thermal_default\\":\\"default\\",\\"battery_supported\\":\\"1\\",\\"unlock\\":\\"1\\",\\"freepps\\":\\"0\\",\\"cloud_guard\\":\\"1\\",\\"pss_disable\\":\\"1\\",\\"bypass_manual\\":\\"0\\",\\"rearscreen\\":\\"0\\",\\"rearscreen_supported\\":\\"1\\",\\"cycle_fake\\":\\"\\"}"
    fun read(file: java.io.File): String {
        if (file.path.endsWith("status.json")) return snapshot
        if (!direct) throw FileNotFoundException("EACCES Permission denied")
        return when(file.name) {
            "capacity" -> "85"
            "status" -> "Discharging"
            "temp" -> "390"
            "voltage_now", "voltage_avg" -> "4200000"
            "current_now" -> current.toString()
            else -> throw FileNotFoundException("ENOENT")
        }
    }
}
fun main() = runBlocking {
    val bridge = createToolboxBridge()
    for (current in listOf(1000000, 500000, -500000, 0)) {
        Fixture.current = current
        val status = bridge.readStatus()
        check(status.currentMa == -current/1000) { "fresh snapshot hid live current: $status" }
        check(status.moduleVersion == "3.1.69" && status.powerTier == "40")
        check(status.voltageMv == 4200)
        check(kotlin.math.abs(status.powerW - (-current/1000000f*4.2f)) < 0.001f)
    }
    check(Fixture.calls == 4)
    Fixture.voltage = 8400000
    Fixture.current = -1000000
    val dual = bridge.readStatus()
    check(dual.voltageMv == 4200 && dual.powerW == 8.4f && dual.currentMa == 1000)
    Fixture.voltage = 4200000
    Fixture.current = 0
    Fixture.partial = true
    val partial = createToolboxBridge()
    check(partial.readStatus().currentMa == 0)
    Fixture.partial = false
    Fixture.slow = true
    val slow = createToolboxBridge()
    val elapsed = measureTimeMillis { check(slow.readStatus().currentMa == -999) }
    check(elapsed in 1_800..2_800 && Fixture.cancelled) { "live timeout failed: $elapsed" }
    val beforeRetry = Fixture.calls
    slow.readStatus()
    check(Fixture.calls == beforeRetry)
    Fixture.slow = false
    Fixture.fail = true
    val failed = createToolboxBridge()
    val beforeFailure = Fixture.calls
    check(failed.readStatus().currentMa == -999)
    failed.readStatus()
    check(Fixture.calls == beforeFailure+1) { "failed root read did not cool down" }
    Fixture.fail = false
    Fixture.direct = true
    val direct = createToolboxBridge()
    val beforeDirect = Fixture.calls
    check(direct.readStatus().currentMa == 0)
    check(Fixture.calls == beforeDirect) { "read root despite complete direct data" }
    AppVisibility.visible.value = false
    direct.readStatus()
    check(Fixture.calls == beforeDirect) { "read root while hidden" }
    println("PASS live current including zero, voltage/power mapping, snapshot metadata, failure cooldown, direct source and background stop")
}
'''

bridge = (RUNTIME / "androidMain/kotlin/com/hyperos/xj/runtime/ToolboxRuntimeBridge.android.kt").read_text()
assert bridge.count("StatusSourceCache()") == 1
bridge = bridge.replace("StatusSourceCache()", "StatusSourceCache(readText = { Fixture.read(it) })")
assert bridge.count("    private suspend fun readRootStatus(") == 1
start = bridge.index("    private suspend fun readRootStatus(")
end = bridge.index("    private fun invalidateRootBase()", start)
bridge = bridge[:start] + '''    private suspend fun readRootStatus(command: String = Engine.status()): ExecResult {
        check(command == Engine.readLive()) { "unexpected full status request" }
        Fixture.calls++
        if (Fixture.slow) {
            try { kotlinx.coroutines.delay(10_000L) } finally { Fixture.cancelled = true }
        }
        return when {
            Fixture.fail -> ExecResult("denied", 1)
            Fixture.partial -> ExecResult(Fixture.core.lineSequence().filterNot { it.startsWith("temp=") }.joinToString("\\n"), 0)
            else -> ExecResult(Fixture.core, 0)
        }
    }

''' + bridge[end:]
assert bridge.count("    private suspend fun runAsRoot(") == 1
start = bridge.index("    private suspend fun runAsRoot(")
end = bridge.index("\n}\n\n/**", start)
bridge = bridge[:start] + '''    private suspend fun runAsRoot(command: String): ExecResult = error("fixture禁止执行真实命令")
''' + bridge[end:]
assert "ProcessBuilder(" not in bridge and "Runtime.getRuntime().exec" not in bridge
bridge = bridge.replace("actual fun createToolboxBridge", "fun createToolboxBridge")
bridge = bridge.replace(
    'parse = { raw -> if (raw.trimStart().startsWith("{")) parseFlatJson(raw) else emptyMap() },',
    'parse = { raw -> if (raw.trimStart().startsWith("{")) parseFlatJson(raw) + mapOf("backend" to "k5", "thermal_mode" to "default", "thermal_default" to "default", "power_tier" to "40", "battery_supported" to "1", "unlock" to "1", "freepps" to "0", "cloud_guard" to "1", "pss_disable" to "1", "bypass_manual" to "0", "rearscreen" to "0", "rearscreen_supported" to "1", "cycle_fake" to "") else emptyMap() },',
)
common = (RUNTIME / "commonMain/kotlin/com/hyperos/xj/runtime/ToolboxRuntimeBridge.kt").read_text()
common = common.replace("expect fun createToolboxBridge(): ToolboxRuntimeBridge", "")
jars = [runner.newest_jar(g, a) for g, a in [
    ("org.jetbrains.kotlin", "kotlin-compiler-embeddable"),
    ("org.jetbrains.kotlin", "kotlin-stdlib"),
    ("org.jetbrains.kotlin", "kotlin-reflect"),
    ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm"),
    ("org.jetbrains", "annotations"),
]]
assert all(jars), "Missing cached Kotlin compiler dependencies"
classpath = runner.compiler_classpath(jars)
with tempfile.TemporaryDirectory(prefix="xj-bridge-live-") as directory:
    work = Path(directory)
    (work / "Bridge.kt").write_text(bridge)
    (work / "Common.kt").write_text(common)
    (work / "Fixture.kt").write_text(FIXTURE)
    (work / "Cache.kt").write_text(runner.SOURCE.read_text())
    for mutation in (False, True):
        candidate = bridge.replace('if (snap != null && !hasLiveCore', 'if (snap == null && !hasLiveCore') if mutation else bridge
        assert not mutation or candidate != bridge
        (work / "Bridge.kt").write_text(candidate)
        out = work / ("mutant" if mutation else "classes")
        compiled = subprocess.run(["java", "-cp", classpath, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-classpath", classpath, "-d", str(out), *map(str, work.glob("*.kt"))], capture_output=True, text=True)
        assert compiled.returncode == 0, compiled.stderr
        result = subprocess.run(["java", "-cp", str(out)+":"+classpath, "com.hyperos.xj.runtime.FixtureKt"], capture_output=True, text=True)
        if mutation:
            assert result.returncode != 0 and "fresh snapshot hid live current" in result.stderr, result.stderr
            print("PASS mutation: disabling live fallback is detected")
        else:
            assert result.returncode == 0, result.stderr
            print(result.stdout.strip())

concurrency_bridge = bridge.replace("StatusSourceCache(readText = { Fixture.read(it) })", "StatusSourceCache(readText = { ConcurrencyFixture.read(it) })")
concurrency_bridge = concurrency_bridge.replace("Dispatchers.Main", "Dispatchers.Unconfined")
start = concurrency_bridge.index("    private suspend fun readRootStatus(")
end = concurrency_bridge.index("    private fun invalidateRootBase()", start)
concurrency_bridge = concurrency_bridge[:start] + '''    private suspend fun readRootStatus(command: String = Engine.status()): ExecResult =
        ConcurrencyFixture.readRootStatus(command)

''' + concurrency_bridge[end:]
assert concurrency_bridge.count("    private suspend fun runAsRoot(") == 1
start = concurrency_bridge.index("    private suspend fun runAsRoot(")
end = concurrency_bridge.index("\n}\n\n/**", start)
concurrency_bridge = concurrency_bridge[:start] + '''    private suspend fun runAsRoot(command: String): ExecResult =
        ConcurrencyFixture.runCommand(command)
''' + concurrency_bridge[end:]
concurrency_bridge = concurrency_bridge.replace("actual fun createToolboxBridge", "fun createToolboxBridge")
concurrency_test = Path(__file__).with_name("BridgeConcurrencyTest.kt").read_text()
with tempfile.TemporaryDirectory(prefix="xj-bridge-concurrency-") as directory:
    work = Path(directory)
    for name, content in (("Bridge.kt", concurrency_bridge), ("Common.kt", common), ("Cache.kt", runner.SOURCE.read_text()), ("ConcurrencyFixture.kt", concurrency_test)):
        (work / name).write_text(content)
    out = work / "classes"
    compiled = subprocess.run(["java", "-cp", classpath, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-classpath", classpath, "-d", str(out), *map(str, work.glob("*.kt"))], capture_output=True, text=True)
    assert compiled.returncode == 0, compiled.stderr
    result = subprocess.run(["java", "-cp", str(out)+":"+classpath, "com.hyperos.xj.runtime.ConcurrencyFixtureKt"], capture_output=True, text=True)
    if result.stdout.strip():
        print(result.stdout.strip())
    assert result.returncode == 0, result.stderr

fallback_bridge = (RUNTIME / "androidMain/kotlin/com/hyperos/xj/runtime/ToolboxRuntimeBridge.android.kt").read_text()
assert fallback_bridge.count("StatusSourceCache()") == 1
fallback_bridge = fallback_bridge.replace("StatusSourceCache()", "StatusSourceCache(readText = { FallbackFixture.read(it) })")
assert fallback_bridge.count("    private suspend fun readRootStatus(") == 1
start = fallback_bridge.index("    private suspend fun readRootStatus(")
end = fallback_bridge.index("    private fun invalidateRootBase()", start)
fallback_bridge = fallback_bridge[:start] + '''    private suspend fun readRootStatus(command: String = Engine.status()): ExecResult = FallbackFixture.root(command)

''' + fallback_bridge[end:]
assert fallback_bridge.count("    private suspend fun runAsRoot(") == 1
start = fallback_bridge.index("    private suspend fun runAsRoot(")
end = fallback_bridge.index("\n}\n\n/**", start)
fallback_bridge = fallback_bridge[:start] + '''    private suspend fun runAsRoot(command: String): ExecResult = error("fixture禁止执行真实命令")
''' + fallback_bridge[end:]
fallback_bridge = fallback_bridge.replace("actual fun createToolboxBridge", "fun createToolboxBridge")
assert "ProcessBuilder(" not in fallback_bridge and "Runtime.getRuntime().exec" not in fallback_bridge
assert fallback_bridge.count('parse = { raw -> if (raw.trimStart().startsWith("{")) parseFlatJson(raw) else emptyMap() },') == 1
mapper = 'private fun mapStatus(map: Map<String, String>, environment: String = "Root · 模块在线"): DeviceStatus {\n'
assert fallback_bridge.count(mapper) == 1
fallback_bridge = fallback_bridge.replace(mapper, mapper + "    FallbackFixture.mapped = map\n")
controls = Path(__file__).with_name("StatusContractBehaviorTest.kt").read_text().split("private var failed =", 1)[0]
fallback_fixture = '''package com.hyperos.xj.runtime
import java.io.File
import java.io.FileNotFoundException
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking

object AppVisibility {
    object visible { var value = true }
    object statusRevision { var intValue = 0 }
}
''' + controls + '''
object FallbackFixture {
    var rootCalls = 0
    var liveCalls = 0
    var snapshotValues: Map<String, String>? = null
    var rootValues: Map<String, String>? = controlValues
    var liveValues: Map<String, String>? = null
    var rootExit = 0
    var snapshotTs = ""
    var mapped: Map<String, String> = emptyMap()
    val rootTelemetry = mapOf("cap" to "12", "status" to "Charging", "temp" to "300", "volt" to "4000000", "cell" to "4000000", "curr" to "-1000000", "full" to "6000000", "design" to "7000000", "module_version" to "Root版本", "ts" to "1")
    val snapshotTelemetry = mapOf("cap" to "85", "status" to "Discharging", "temp" to "390", "volt" to "4200000", "cell" to "4200000", "curr" to "999000", "module_version" to "快照版本")
    fun json(values: Map<String, String>) = values.entries.joinToString(",", "{", "}") { "\\\"${it.key}\\\":\\\"${it.value}\\\"" }
    fun read(file: File): String {
        if (file.path.endsWith("status.json")) {
            val values = snapshotValues ?: throw FileNotFoundException("fixture ENOENT")
            snapshotTs = (System.currentTimeMillis() / 1000).toString()
            return json(values + snapshotTelemetry + ("ts" to snapshotTs))
        }
        throw FileNotFoundException("fixture EACCES Permission denied")
    }
    fun root(command: String): ExecResult {
        if (command == Engine.readLive()) {
            liveCalls++
            return liveValues?.let { ExecResult(it.entries.joinToString("\\n") { entry -> "${entry.key}=${entry.value}" }, 0) }
                ?: ExecResult("fixture拒绝live", 1)
        }
        check(command == Engine.status()) { "fixture拒绝未知Root命令" }
        rootCalls++
        return rootValues?.let { ExecResult(json(it + rootTelemetry), rootExit) } ?: ExecResult("fixture Root拒绝", 1)
    }
}

fun main(args: Array<String>) = runBlocking {
    val name = args.single()
    var expectedReady = true
    var expectedRootCalls = 1
    val fullSnapshot = controlValues + mapOf("unlock" to "1", "thermal_mode" to "level_3", "power_tier" to "40", "cycle_fake" to "12")
    FallbackFixture.snapshotValues = fullSnapshot
    when (name) {
        "完整有效快照" -> expectedRootCalls = 0
        "仅缺unlock字段" -> FallbackFixture.snapshotValues = fullSnapshot - "unlock"
        "unlock空字符串" -> FallbackFixture.snapshotValues = fullSnapshot + ("unlock" to "")
        "unlock非法非空" -> FallbackFixture.snapshotValues = fullSnapshot + ("unlock" to "oops")
        "thermal_mode空字符串" -> FallbackFixture.snapshotValues = fullSnapshot + ("thermal_mode" to "")
        "power_tier非法非空" -> FallbackFixture.snapshotValues = fullSnapshot + ("power_tier" to "garbage")
        "允许为空的历史字段" -> {
            FallbackFixture.snapshotValues = fullSnapshot + mapOf("cycle_fake" to "")
            expectedRootCalls = 0
        }
        "仅完整Root无快照" -> FallbackFixture.snapshotValues = null
        "非法快照Root读取失败" -> {
            FallbackFixture.snapshotValues = fullSnapshot + ("unlock" to "oops")
            FallbackFixture.rootValues = null
            expectedReady = false
        }
        "非法快照Root缺必要字段" -> {
            FallbackFixture.snapshotValues = fullSnapshot + ("unlock" to "oops")
            FallbackFixture.rootValues = controlValues - "unlock"
            expectedReady = false
        }
        "非法快照Root自身也非法" -> {
            FallbackFixture.snapshotValues = fullSnapshot + ("unlock" to "oops")
            FallbackFixture.rootValues = controlValues + ("unlock" to "bad")
            expectedReady = false
        }
        "两个不完整来源不得混拼" -> {
            FallbackFixture.snapshotValues = fullSnapshot - "unlock"
            FallbackFixture.rootValues = controlValues - "freepps"
            expectedReady = false
        }
        "Root非零退出带完整JSON" -> {
            FallbackFixture.snapshotValues = fullSnapshot + ("unlock" to "oops")
            FallbackFixture.rootExit = 1
            expectedReady = false
        }
        "Root控制回退保留Live遥测" -> {
            FallbackFixture.snapshotValues = fullSnapshot + ("unlock" to "")
            FallbackFixture.liveValues = mapOf("cap" to "86", "status" to "Charging", "temp" to "410", "curr" to "-2300000", "volt" to "4300000", "cell" to "4300000")
        }
        "Root非控制字段补缺保留快照优先" -> {
            FallbackFixture.snapshotValues = fullSnapshot + mapOf("unlock" to "", "full" to "5000000")
        }
        else -> {
            check(name.startsWith("缺控制键:")) { "未知case: $name" }
            val key = name.removePrefix("缺控制键:")
            check(key in controlValues)
            FallbackFixture.snapshotValues = fullSnapshot - key
        }
    }
    val bridge = createToolboxBridge()
    val readySequence = mutableListOf<Boolean>()
    val rootSequence = mutableListOf<Int>()
    val status = bridge.readStatus()
    readySequence += status.controlConfigLoaded
    rootSequence += FallbackFixture.rootCalls
    check(FallbackFixture.rootCalls == expectedRootCalls) { "Root调用数异常：${FallbackFixture.rootCalls}" }
    if (name == "unlock空字符串") {
        readySequence += bridge.readStatus().controlConfigLoaded
        rootSequence += FallbackFixture.rootCalls
        check(FallbackFixture.rootCalls == 1) { "1秒内Root缓存未命中" }
        delay(1_100L)
        readySequence += bridge.readStatus().controlConfigLoaded
        rootSequence += FallbackFixture.rootCalls
        check(FallbackFixture.rootCalls == 2) { "缓存到期未重读Root" }
    }
    println("CASE=$name expectedReady=$expectedReady ready=$readySequence rootCalls=$rootSequence soc=${status.soc} currentMa=${status.currentMa} voltageMv=${status.voltageMv} thermalMode=${status.thermalMode} unlock=${status.unlock}")
    check(readySequence.all { it == expectedReady }) { "readiness错误：expected=$expectedReady actual=$readySequence" }
    if (expectedRootCalls > 0 && FallbackFixture.rootValues != null && FallbackFixture.rootExit == 0) {
        check(status.fullMah == if (name == "Root非控制字段补缺保留快照优先") 5000 else 6000) { "非控制full补缺或快照优先级被改变" }
        check(status.designMah == 7000) { "Root非控制design补缺丢失" }
        check(FallbackFixture.mapped["design"] == "7000000")
    }
    val expectedControls = if (expectedReady && expectedRootCalls == 1) controlValues else FallbackFixture.snapshotValues.orEmpty()
    check(controlValues.keys.all { FallbackFixture.mapped[it] == expectedControls[it] }) { "控制配置未整组采用同一有效来源" }
    if (name == "仅完整Root无快照") {
        check(status.soc == 12 && status.currentMa == 1000 && status.voltageMv == 4000)
    } else {
        val expectedTelemetry = FallbackFixture.snapshotTelemetry + FallbackFixture.liveValues.orEmpty()
        check(expectedTelemetry.all { FallbackFixture.mapped[it.key] == it.value }) { "快照或Live遥测被Root旧值覆盖" }
        check(FallbackFixture.mapped["ts"] == FallbackFixture.snapshotTs) { "快照timestamp被Root旧值覆盖" }
        check(status.moduleVersion == "快照版本")
        if (FallbackFixture.liveValues != null) {
            check(FallbackFixture.liveCalls == 1 && status.soc == 86 && status.currentMa == 2300 && status.voltageMv == 4300)
        } else {
            check(status.soc == 85 && status.currentMa == -999 && status.voltageMv == 4200)
        }
    }
    println("PASS $name")
}
'''

cases = ["完整有效快照", "仅缺unlock字段", "unlock空字符串", "unlock非法非空", "thermal_mode空字符串", "power_tier非法非空", "允许为空的历史字段", "仅完整Root无快照", "非法快照Root读取失败", "非法快照Root缺必要字段", "非法快照Root自身也非法", "两个不完整来源不得混拼", "Root非零退出带完整JSON", "Root控制回退保留Live遥测", "Root非控制字段补缺保留快照优先"]
for mutation in (False, True):
    fixture_bridge = fallback_bridge
    if mutation:
        fixed_merge = '''else -> if (controlConfigLoaded(rootBase)) {
                    rootBase + snap.filterKeys { it !in controlConfigKeys }
                } else {
                    rootBase.filterKeys { it !in controlConfigKeys } + snap
                }'''
        assert fixture_bridge.count(fixed_merge) == 1
        fixture_bridge = fixture_bridge.replace(fixed_merge, "else -> rootBase + snap")
    with tempfile.TemporaryDirectory(prefix="xj-bridge-control-") as directory:
        work = Path(directory)
        for name, content in (("Bridge.kt", fixture_bridge), ("Common.kt", common), ("Cache.kt", runner.SOURCE.read_text()), ("FallbackFixture.kt", fallback_fixture)):
            (work / name).write_text(content)
        out = work / "classes"
        compiled = subprocess.run(["java", "-cp", classpath, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-classpath", classpath, "-d", str(out), *map(str, work.glob("*.kt"))], capture_output=True, text=True, timeout=180)
        assert compiled.returncode == 0, compiled.stderr
        probe = ["java", "-cp", str(out)+":"+classpath, "com.hyperos.xj.runtime.FallbackFixtureKt"]
        for case in (["unlock空字符串"] if mutation else cases):
            result = subprocess.run([*probe, case], capture_output=True, text=True, timeout=30)
            if result.stdout.strip():
                print(result.stdout.strip())
            if mutation:
                assert result.returncode != 0 and "readiness错误" in result.stderr, result.stderr
                print("PASS mutation: old control merge is rejected")
            else:
                assert result.returncode == 0, result.stderr
        if not mutation:
            for key in ("backend", "thermal_mode", "thermal_default", "power_tier", "battery_supported", "unlock", "freepps", "cloud_guard", "pss_disable", "cycle_fake", "bypass_manual", "rearscreen", "rearscreen_supported"):
                result = subprocess.run([*probe, "缺控制键:" + key], capture_output=True, text=True, timeout=30)
                assert result.returncode == 0, result.stdout + result.stderr
            print("PASS all 13 missing K5 control keys recover only from a complete Root group")
