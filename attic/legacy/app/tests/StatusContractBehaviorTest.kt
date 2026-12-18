
private val controlValues = mapOf(
    "backend" to "k5", "thermal_mode" to "level_2", "thermal_default" to "unlimited", "power_tier" to "inf",
    "battery_supported" to "1", "unlock" to "0", "freepps" to "1", "cloud_guard" to "0", "pss_disable" to "1",
    "cycle_fake" to "", "bypass_manual" to "0", "rearscreen" to "0", "rearscreen_supported" to "1",
)
private val liveCore = mapOf(
    "cap" to "55", "status" to "Charging", "temp" to "300", "volt" to "4000000", "curr" to "-1000000",
)
private var failed = 0
private fun verify(ok: Boolean, name: String) {
    println("${if (ok) "PASS" else "FAIL"} $name")
    if (!ok) failed++
}
private fun flag(status: DeviceStatus, name: String): Boolean? =
    status.javaClass.methods.firstOrNull { it.name == "get$name" }?.invoke(status) as? Boolean

fun main() = runBlocking {
    val empty = mapStatus(emptyMap())
    verify(empty.thermalMode.isEmpty() && empty.gear == "未知", "无控制源温控档位明确未知")
    verify(flag(empty, "ControlConfigLoaded") == false, "无控制源不算配置已加载")
    verify(flag(mapStatus(controlValues), "ControlConfigLoaded") == true, "完整合法配置已加载（允许空循环和电压）")
    verify(flag(mapStatus(controlValues), "FreeppsSupported") == false, "freepps_supported 缺失时按不可用处理")
    val unsupportedPps = mapStatus(controlValues + mapOf("freepps" to "1", "freepps_supported" to "0", "freepps_reason" to "未适配固定路径"))
    verify(!unsupportedPps.freeppsSupported && unsupportedPps.freeppsReason == "未适配固定路径" && unsupportedPps.controlConfigLoaded,
        "FreePPS 未支持及原因不阻塞 ready")
    val ppsWithoutBattery = mapStatus(controlValues + mapOf("battery_supported" to "0", "freepps" to "1", "freepps_supported" to "1"))
    verify(ppsWithoutBattery.freeppsSupported && ppsWithoutBattery.freepps && ppsWithoutBattery.controlConfigLoaded,
        "FreePPS capability 独立于其他电池控制能力")
    for (key in controlValues.keys) {
        verify(flag(mapStatus(controlValues - key), "ControlConfigLoaded") == false, "缺控制字段 $key 不得加载")
    }
    for ((key, bad) in listOf("unlock" to "oops", "power_tier" to "garbage", "thermal_default" to "bad")) {
        verify(flag(mapStatus(controlValues + (key to bad)), "ControlConfigLoaded") == false, "非法控制字段 $key 不得加载")
    }
    verify(flag(mapStatus(controlValues - setOf("unlock", "freepps", "cloud_guard", "pss_disable", "apl_enable", "cycle_fake") + ("battery_supported" to "0")), "ControlConfigLoaded") == true,
        "电池控制不支持时不因电池字段缺失阻塞温控和背屏")
    verify(flag(mapStatus(controlValues + ("power_tier" to "120")), "ControlConfigLoaded") == true,
        "120W自定义档位有效且与全速标识分离")
    for ((tier, watts) in listOf("p90" to 90f, "p67" to 67f, "fast" to 40f, "mid" to 25f, "slow" to 10f, "120" to 120f)) {
        verify(tierToWatts(tier) == watts, "K5功率档位 $tier 映射为 ${watts.toInt()}W")
    }
    val zones = mapStatus(mapOf("tz|conn" to "-273000", "tz|battery" to "-5000", "tz|skin" to "-500", "tz|charger" to "35000", "tz|bad" to "NaN"))
    verify(zones.thermalZones.filter { it.first == "conn" || it.first == "bad" }.all { it.second.isNaN() } &&
        zoneItems(zones.thermalZones).count { it.first == "未知" } == 2, "温区无效哨兵及非有限数显示未知且保留身份")
    verify(zones.thermalZones.contains("battery" to -5f) && zones.thermalZones.contains("skin" to -0.5f), "原始毫℃正常负温及负小数保留")
    verify(zones.thermalZones.contains("charger" to 35f), "原始毫℃正常正温")
    verify(fmt1(-0.5f) == "-0.5" && fmt1(-1.5f) == "-1.5", "负小数符号格式正确")
    verify(pickLiveSource(false, liveCore, controlValues) == LiveSource.ROOT_WITH_LIVE, "完整 live 仍与控制 Root 基底合并")
    liveValues = liveCore
    val reader = ReadHarness()
    reader.rootValues = controlValues + ("cap" to "1")
    val status = reader.readStatus()
    verify(reader.rootCalls == 1 && status.thermalMode == "level_2" && status.soc == 55, "无快照完整 live 也读取控制基底且实时读数优先")
    reader.rootValues = null
    val unknown = reader.readStatus()
    verify(unknown.thermalMode.isEmpty() && flag(unknown, "ControlConfigLoaded") == false && unknown.soc == 55, "Root 失败仍显示 live 且控制未知")
    val nowTs = System.currentTimeMillis() / 1000
    fun snapshot(values: Map<String, String>) = values.entries.joinToString(",", "{", "}") { "\"${it.key}\":\"${it.value}\"" }
    snapshotRaw = snapshot(controlValues + liveCore + ("ts" to (nowTs - 20).toString()))
    val staleReader = ReadHarness().also { it.rootValues = controlValues + ("thermal_mode" to "level_3") }
    verify(staleReader.readStatus().thermalMode == "level_3" && staleReader.rootCalls == 1, "过期快照和完整live必须回退Root控制字段")
    snapshotRaw = snapshot(controlValues + liveCore + ("ts" to nowTs.toString()))
    val lateReader = ReadHarness().also {
        it.minimumSnapshotTs = nowTs
        it.rootValues = controlValues + ("thermal_mode" to "level_4")
    }
    verify(lateReader.readStatus().thermalMode == "level_4" && lateReader.rootCalls == 1, "保存后旧快照晚到不能覆盖新控制基底")
    snapshotRaw = snapshot(controlValues + liveCore + ("ts" to (nowTs + 1).toString()))
    verify(lateReader.readStatus().thermalMode == "level_2" && lateReader.rootCalls == 1, "保存后的更新快照恢复为有效控制源")
    snapshotRaw = ""
    val battery = BatteryHarness(this)
    battery.saveBattery("unlock", "on", "解容") { battery.saved = true }
    verify(!battery.saved && battery.batteryBusy, "保存未完成前开关保持旧值")
    delay(30)
    verify(!battery.saved && !battery.batteryBusy && toast == "失败：解容", "保存失败保持旧值并反馈")
    battery.bridge.response = ExecResult("saved=on", 0)
    battery.saveBattery("unlock", "on", "解容") { battery.saved = true }
    delay(30)
    verify(battery.saved && !battery.batteryBusy, "保存成功才提交开关")
    val rootCache = RootBaseHarness()
    rootCache.response = ExecResult("{\"thermal_mode\":\"level_2\"}", 1)
    verify(rootCache.rootBaseCached() == null, "Root 非零退出即使带JSON也不得冒充有效状态")
    rootCache.response = ExecResult("{\"thermal_mode\":\"level_2\"}", 0)
    verify(rootCache.rootBaseCached() == null && rootCache.calls == 1, "Root失败也限频，缓存期不重复fork")
    rootCache.rootBaseAt = 0
    verify(rootCache.rootBaseCached()?.get("thermal_mode") == "level_2" && rootCache.calls == 2, "限频到期可以恢复有效控制源")
    leaseFile = File.createTempFile("xj-visible-", ".until")
    visibilityScope = this
    try {
        AppVisibility.visible.value = true
        appVisible()
        delay(100)
        verify(leaseFile.readText().toLong() > System.currentTimeMillis() / 1000, "前台写入有效租约")
        AppVisibility.visible.value = false
        appVisible()
        visibilityJob?.join()
        verify(leaseFile.readText() == "0", "转后台取消旧任务并清零租约")
        AppVisibility.visible.value = true
        appVisible()
        delay(100)
        verify(leaseFile.readText().toLong() > System.currentTimeMillis() / 1000, "重新前台恢复租约")
    } finally {
        visibilityJob?.cancelAndJoin()
        leaseFile.delete()
    }
    check(failed == 0) { "$failed 项状态契约失败" }
    println("ALL PASS App 状态契约")
}
