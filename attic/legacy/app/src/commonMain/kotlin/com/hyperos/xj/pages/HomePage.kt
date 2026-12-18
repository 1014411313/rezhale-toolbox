package com.hyperos.xj.pages

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.hyperos.xj.runtime.DeviceStatus
import com.hyperos.xj.runtime.Engine
import com.hyperos.xj.runtime.ToolboxRuntimeBridge
import com.hyperos.xj.ui.ActionButton
import com.hyperos.xj.ui.ChipSelector
import com.hyperos.xj.ui.CollapsibleCard
import com.hyperos.xj.ui.GlassCard
import com.hyperos.xj.ui.InfoRow
import com.hyperos.xj.ui.LocalAccentColor
import com.hyperos.xj.ui.LocalAppearance
import com.hyperos.xj.ui.LiquidGauge
import com.hyperos.xj.ui.MetricGrid
import com.hyperos.xj.ui.Pill
import com.hyperos.xj.ui.SectionLabel
import com.hyperos.xj.ui.LocalPageInsets
import com.hyperos.xj.ui.PageHeader
import com.hyperos.xj.ui.SliderField
import com.hyperos.xj.ui.XJ
import com.hyperos.xj.ui.showToast
import com.kyant.backdrop.Backdrop
import kotlinx.coroutines.delay

@Composable
fun HomePage(
    backdrop: Backdrop,
    bridge: ToolboxRuntimeBridge,
    status: DeviceStatus
) {
    var powerWatts by remember { mutableFloatStateOf(tierToWatts(status.powerTier)) }
    var applying by remember { mutableStateOf(false) }
    var userTouched by remember { mutableStateOf(false) }
    var fullSpeed by remember(status.powerTier, status.controlConfigLoaded) { mutableStateOf(status.powerTier == "inf") }

    LaunchedEffect(status.powerTier, status.controlConfigLoaded) {
        if (status.controlConfigLoaded && !userTouched) {
            powerWatts = tierToWatts(status.powerTier)
            fullSpeed = status.powerTier == "inf"
        }
    }

    LaunchedEffect(powerWatts, fullSpeed, userTouched, status.controlConfigLoaded) {
        if (!status.controlConfigLoaded || !userTouched) return@LaunchedEffect
        delay(400)
        val requestedWatts = powerWatts
        val requestedFullSpeed = fullSpeed
        applying = true
        try {
            val result = bridge.execResult(Engine.power(if (requestedFullSpeed) "inf" else requestedWatts.toInt().toString()))
            if (powerWatts == requestedWatts && fullSpeed == requestedFullSpeed) {
                if (!result.success) {
                    val currentTier = bridge.readStatus().powerTier
                    powerWatts = tierToWatts(currentTier)
                    fullSpeed = currentTier == "inf"
                }
                userTouched = false
            }
            showToast(if (result.success) "功率上限已保存" else "失败：功率上限未保存")
        } finally {
            applying = false
        }
    }
    val accent = LocalAccentColor.current
    val appearance = LocalAppearance.current
    // status 首次真实读取（environment 被替换）后再渲染，避免首帧显示默认值
    val statusReady = status.environment != "检测中"

    Column(
        Modifier
            .fillMaxWidth()
            .verticalScroll(rememberScrollState())
            .padding(
                start = 18.dp,
                end = 18.dp,
                top = LocalPageInsets.current.top,
                bottom = LocalPageInsets.current.bottom
            ),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        PageHeader(status)
        if (!statusReady) {
            GlassCard(backdrop, Modifier.fillMaxWidth()) {
                BasicText(
                    text = "正在读取设备状态…",
                    style = TextStyle(color = XJ.TextSecondary, fontSize = 13.sp)
                )
            }
        } else {
            CollapsibleCard(
                backdrop = backdrop,
                title = "实时运行面板",
                initiallyExpanded = true,
                modifier = Modifier.fillMaxWidth()
            ) {
                Column(
                    Modifier.fillMaxWidth(),
                    horizontalAlignment = Alignment.CenterHorizontally
                ) {
                    LiquidGauge(
                        progress = status.soc / 100f,
                        powerText = fmt1(status.powerW),
                        charging = status.charging,
                        accent = accent,
                        gaugeSize = 184.dp,
                        animate = true
                    )
                    Spacer(Modifier.height(10.dp))
                    Pill("当前温控档位 · ${status.gear}")
                }

                Spacer(Modifier.height(14.dp))
                SectionLabel("实时状态")
                MetricGrid(
                    listOf(
                        status.status to "状态",
                        status.protocol to "充电协议",
                        "${fmt3(status.voltageMv / 1000f)}V" to "电压",
                        "${fmt1(status.currentMa / 1000f)}A" to "电流",
                        "${fmt1(status.tempC)}℃" to "温度",
                        "${status.remainingMah} mAh" to "剩余容量",
                        "${status.fullMah} mAh" to "满充容量",
                        "${status.designMah} mAh" to "设计容量",
                        "${status.health}%" to "健康度",
                        "${status.soh}%" to "电池寿命",
                        "${status.cycles}" to "循环次数",
                        "${status.fakeCycles}" to "伪装次数",
                    ),
                    columns = 3
                )

                Spacer(Modifier.height(14.dp))
                SectionLabel("温区温度")
                MetricGrid(
                    zoneItems(status.thermalZones),
                    columns = 4
                )
            }

            GlassCard(backdrop, Modifier.fillMaxWidth()) {
                SectionLabel("功能执行状态")
                MetricGrid(
                    listOf(
                        (if (status.daemonPid.isBlank()) "已停止" else "运行中") to "引擎守护",
                        (when {
                            !status.batterySupported -> "设备不支持"
                            status.powerTier == "inf" && status.unlock -> "满足启用条件"
                            else -> "条件未满足"
                        }) to "动态功率控制",
                        (if (status.unlock) "已开启" else "已关闭") to "电池解容",
                        (if (status.freepps) "已开启" else "已关闭") to "PPS 解锁",
                        (if (status.cloudGuard) "已开启" else "已关闭") to "云控屏蔽",
                        (if (status.bypassActive) "生效中" else "未生效") to "旁路供电",
                        (if (!status.rearScreenSupported) "不支持" else if (status.rearScreen) "显示中" else "未显示") to "背屏卡片",
                    ),
                    columns = 3
                )
            }

            GlassCard(backdrop, Modifier.fillMaxWidth()) {
                SliderField(
                    backdrop = backdrop,
                    title = "功率上限",
                    valueText = if (fullSpeed) "全速" else "${powerWatts.toInt()} W",
                    valueRange = 5f..120f,
                    value = { powerWatts },
                    onValueChange = { if (status.controlConfigLoaded) { powerWatts = it; fullSpeed = false; userTouched = true } }
                )
                Spacer(Modifier.height(8.dp))
                ChipSelector(
                    backdrop = backdrop,
                    title = "常用自定义上限",
                    options = listOf("90W", "67W", "40W", "25W", "10W"),
                    selectedIndex = -1,
                    onSelect = { index -> if (status.controlConfigLoaded) {
                        powerWatts = listOf(90f, 67f, 40f, 25f, 10f)[index]
                        fullSpeed = false
                        userTouched = true
                    } }
                )
                Spacer(Modifier.height(8.dp))
                ActionButton(
                    backdrop = backdrop,
                    text = if (fullSpeed) "当前全速 · 切换为自定义 120W" else "切换为全速",
                    onClick = { if (status.controlConfigLoaded) {
                        if (fullSpeed) powerWatts = 120f
                        fullSpeed = !fullSpeed
                        userTouched = true
                    } },
                    modifier = Modifier.fillMaxWidth(),
                    secondary = true
                )
                Spacer(Modifier.height(8.dp))
                Row(
                    Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    BasicText("5W", style = TextStyle(color = XJ.TextSecondary, fontSize = 11.sp))
                    BasicText("120W（自定义）", style = TextStyle(color = XJ.TextSecondary, fontSize = 11.sp))
                }
                Spacer(Modifier.height(10.dp))
                BasicText(
                    text = "设定上限：${if (fullSpeed) "全速" else "${powerWatts.toInt()}W"}",
                    style = TextStyle(color = XJ.TextSecondary, fontSize = 11.sp)
                )
                BasicText(
                    text = "模式：${if (fullSpeed) "全速（不设固定瓦数上限）" else "自定义 ${powerWatts.toInt()}W"}${if (applying) " · 正在保存" else ""}",
                    style = TextStyle(color = XJ.TextSecondary, fontSize = 11.sp)
                )
                BasicText(
                    text = "实测电池功率：${fmt1(status.powerW)}W",
                    style = TextStyle(color = XJ.TextSecondary, fontSize = 11.sp)
                )
            }

            GlassCard(backdrop, Modifier.fillMaxWidth()) {
                SectionLabel("设备信息")
                InfoRow("模块版本", status.moduleVersion)
                InfoRow("当前日期", status.date)
                InfoRow("设备型号", status.model)
                InfoRow("系统版本", status.systemVersion)
                InfoRow("运行环境", status.environment)
            }
        }
    }
}

private fun fmt1(value: Float): String {
    val scaled = (value * 10f).toInt()
    val magnitude = kotlin.math.abs(scaled)
    return "${if (scaled < 0) "-" else ""}${magnitude / 10}.${magnitude % 10}"
}

private fun fmt3(value: Float): String {
    val scaled = ((value * 1000f) + 0.5f).toInt()
    val whole = scaled / 1000
    val frac = kotlin.math.abs(scaled % 1000)
    return "$whole.${frac.toString().padStart(3, '0')}"
}

/** 温区按部位显示中文名；同名多路时追加序号（如 接口1 / 接口2）。 */
private fun zoneItems(zones: List<Pair<String, Float>>): List<Pair<String, String>> {
    val names = zones.map { if (it.second.isFinite()) zoneLabel(it.first) else "未知" }
    val total = names.groupingBy { it }.eachCount()
    val seq = mutableMapOf<String, Int>()
    return zones.mapIndexed { index, zone ->
        val name = names[index]
        val label = if ((total[name] ?: 0) > 1) {
            val n = (seq[name] ?: 0) + 1
            seq[name] = n
            "$name$n"
        } else {
            name
        }
        "${if (zone.second.isFinite()) "${fmt1(zone.second)}℃" else "未知"}" to label
    }
}

private fun zoneLabel(raw: String): String = when {
    raw.contains("batt", true) -> "电池"
    raw.contains("charger", true) -> "充电口"
    raw.contains("conn", true) -> "接口"
    raw.contains("usb", true) -> "USB"
    raw.contains("skin", true) -> "外壳"
    raw.contains("chg", true) -> "充电"
    else -> raw
}

private fun tierToWatts(tier: String): Float = when (tier) {
    "inf" -> 120f
    "p90" -> 90f
    "p67" -> 67f
    "fast" -> 40f
    "p25" -> 25f
    "mid" -> 25f
    "p10" -> 10f
    "slow" -> 10f
    else -> tier.toFloatOrNull()?.coerceIn(5f, 120f) ?: 120f
}
