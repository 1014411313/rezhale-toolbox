package com.hyperos.xj.bridge;

import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.BatteryManager;
import android.os.Build;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;

/**
 * 状态读取。三层取值，逐层降级，读不到就如实给 null（界面显示“—”），绝不编造：
 *   1) BatteryManager / 电池广播：电量、状态、温度、电压、电流（不需要 root）；
 *   2) root 一次性批量读 sysfs：容量、循环、满充容量等第三方 App 无权限的节点；
 *   3) 温区：直接读 /sys/class/thermal，读不到再用 root 批量读。
 * 单位按界面契约输出：A / V / W / ℃ / mAh。
 */
final class XjStatus {

    private static final String PS_ROOT = "/sys/class/power_supply";

    private XjStatus() {
    }

    static JSONObject snapshot(Context ctx) {
        JSONObject data = new JSONObject();
        try {
            data.put("device", device(ctx));
            data.put("battery", battery(ctx));
            data.put("thermal", thermal(ctx));
            data.put("caps", caps(ctx));
            data.put("ts", System.currentTimeMillis());
            data.put("mode", "live");
        } catch (Throwable t) {
            try {
                data.put("error", String.valueOf(t.getMessage()));
            } catch (Throwable ignored) {
            }
        }
        return data;
    }

    // ---------------------------------------------------------------- device

    private static JSONObject device(Context ctx) throws Exception {
        JSONObject o = new JSONObject();
        o.put("model", Build.MODEL == null ? "" : Build.MODEL);
        o.put("code", Build.DEVICE == null ? "" : Build.DEVICE);
        o.put("brand", Build.BRAND == null ? "" : Build.BRAND);
        o.put("os", "Android " + Build.VERSION.RELEASE + "（SDK " + Build.VERSION.SDK_INT + "）");
        o.put("build", Build.DISPLAY == null ? "" : Build.DISPLAY);
        o.put("sdk", Build.VERSION.SDK_INT);
        o.put("appVersion", appVersion(ctx));
        o.put("pkg", ctx.getPackageName());
        o.put("uptimeMin", (int) (android.os.SystemClock.elapsedRealtime() / 60000L));
        o.put("moduleVersion", moduleVersion());
        return o;
    }

    private static String appVersion(Context ctx) {
        try {
            return ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0).versionName;
        } catch (Throwable t) {
            return "--";
        }
    }

    private static String moduleVersion() {
        for (String dir : new String[]{"/data/adb/modules/rezhale_toolbox", "/data/adb/modules_update/rezhale_toolbox"}) {
            String v = read(new File(dir, "module.prop"));
            if (v == null) continue;
            for (String line : v.split("\n")) {
                if (line.startsWith("version=")) return line.substring(8).trim();
            }
        }
        return "--";
    }

    // --------------------------------------------------------------- battery

    private static JSONObject battery(Context ctx) throws Exception {
        JSONObject o = new JSONObject();

        BatteryManager bm = (BatteryManager) ctx.getSystemService(Context.BATTERY_SERVICE);
        Intent status = ctx.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));

        Integer soc = null;
        if (bm != null) {
            int v = bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY);
            if (v >= 0 && v <= 100) soc = v;
        }
        if (soc == null && status != null) {
            int level = status.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
            int scale = status.getIntExtra(BatteryManager.EXTRA_SCALE, -1);
            if (level >= 0 && scale > 0) soc = Math.round(level * 100f / scale);
        }

        int rawStatus = status == null ? 0 : status.getIntExtra(BatteryManager.EXTRA_STATUS, 0);
        int plugged = status == null ? 0 : status.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0);

        Double tempC = null;
        if (status != null) {
            int t = status.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, Integer.MIN_VALUE);
            if (t != Integer.MIN_VALUE && t > 0) tempC = round1(t / 10.0);
        }

        Integer voltageMv = null;
        if (status != null) {
            int v = status.getIntExtra(BatteryManager.EXTRA_VOLTAGE, 0);
            if (v > 1000) voltageMv = v;
        }

        Double currentA = null;
        if (bm != null) {
            long ua = bm.getLongProperty(BatteryManager.BATTERY_PROPERTY_CURRENT_NOW);
            if (ua != 0 && ua != Long.MIN_VALUE) currentA = round2(ua / 1_000_000.0);
        }

        // 第三方 App 读不到容量/循环等节点：一次 root 批量取，失败就留空
        String batteryDir = findBatteryDir();
        JSONObject extra = rootRead(batteryDir == null ? PS_ROOT + "/battery" : batteryDir);
        if (currentA == null) {
            Integer ua = intOrNull(extra.optString("current_now"));
            if (ua != null && ua != 0) currentA = round2(ua / 1_000_000.0);
        }
        if (voltageMv == null) {
            Integer uv = intOrNull(extra.optString("voltage_now"));
            if (uv != null && uv > 100000) voltageMv = uv / 1000;
        }
        if (soc == null) {
            Integer cap = intOrNull(extra.optString("capacity"));
            if (cap != null) soc = cap;
        }
        if (tempC == null) {
            Integer raw = intOrNull(extra.optString("temp"));
            if (raw != null) tempC = round1(raw / 10.0);
        }

        o.put("available", soc != null || voltageMv != null);
        o.put("soc", soc == null ? JSONObject.NULL : soc);
        o.put("status", statusText(rawStatus));
        o.put("charging", rawStatus == BatteryManager.BATTERY_STATUS_CHARGING
                || rawStatus == BatteryManager.BATTERY_STATUS_FULL);
        o.put("plug", plugText(plugged));
        o.put("currentA", currentA == null ? JSONObject.NULL : currentA);
        o.put("voltageV", voltageMv == null ? JSONObject.NULL : round2(voltageMv / 1000.0));
        o.put("powerW", watt(currentA, voltageMv));
        o.put("tempC", tempC == null ? JSONObject.NULL : tempC);
        o.put("fullMah", mah(extra.optString("charge_full")));
        o.put("designMah", mah(extra.optString("charge_full_design")));
        o.put("remainMah", mah(firstNonEmpty(extra, "charge_counter", "remaining_capacity")));
        Integer cycles = intOrNull(firstNonEmpty(extra, "cycle_count"));
        o.put("cycles", cycles == null ? JSONObject.NULL : cycles);
        o.put("cyclesShown", cycles == null ? JSONObject.NULL : cycles);
        o.put("health", healthText(intOrNull(extra.optString("health"))));
        o.put("soh", computeSoh(extra, o));
        o.put("proto", proto(extra));
        o.put("source", extra.length() > 0 ? "root+system" : "system");
        return o;
    }

    private static String statusText(int raw) {
        switch (raw) {
            case BatteryManager.BATTERY_STATUS_CHARGING:
                return "充电中";
            case BatteryManager.BATTERY_STATUS_DISCHARGING:
                return "放电中";
            case BatteryManager.BATTERY_STATUS_FULL:
                return "已充满";
            case BatteryManager.BATTERY_STATUS_NOT_CHARGING:
                return "未充电";
            default:
                return "未知";
        }
    }

    private static String plugText(int plugged) {
        boolean ac = (plugged & BatteryManager.BATTERY_PLUGGED_AC) != 0;
        boolean usb = (plugged & BatteryManager.BATTERY_PLUGGED_USB) != 0;
        boolean wireless = Build.VERSION.SDK_INT >= 17
                && (plugged & BatteryManager.BATTERY_PLUGGED_WIRELESS) != 0;
        if (wireless) return "无线";
        if (ac || usb) return "有线";
        return "—";
    }

    private static String healthText(Integer h) {
        if (h == null) return "—";
        switch (h) {
            case 2: return "良好";
            case 3: return "过热";
            case 4: return "损坏";
            case 5: return "过压";
            case 6: return "故障";
            case 7: return "过冷";
            default: return "未知";
        }
    }

    private static Object computeSoh(JSONObject extra, JSONObject battery) {
        Integer design = mah(extra.optString("charge_full_design"));
        Integer full = mah(extra.optString("charge_full"));
        if (design != null && full != null && design > 0) {
            return Math.round(full * 100.0 / design);
        }
        Integer soh = intOrNull(firstNonEmpty(extra, "state_of_health", "battery_soh"));
        return soh == null ? JSONObject.NULL : soh;
    }

    private static String proto(JSONObject extra) {
        String pps = extra.optString("pps_active");
        if ("1".equals(pps) || "true".equals(pps)) return "PPS";
        String pd = extra.optString("pd_active");
        if ("1".equals(pd) || "true".equals(pd)) return "PD";
        String real = extra.optString("real_type");
        return real.isEmpty() ? "—" : "USB#" + real;
    }

    /** W = V × A；任一侧缺失就返回 null，不显示 0.0 */
    private static Object watt(Double currentA, Integer voltageMv) {
        if (currentA == null || voltageMv == null) return JSONObject.NULL;
        return round1(Math.abs(currentA * voltageMv / 1000.0));
    }

    // --------------------------------------------------------------- thermal

    private static JSONObject thermal(Context ctx) throws Exception {
        JSONObject o = new JSONObject();
        JSONObject cfg = XjStore.read(ctx);
        JSONObject thermalCfg = cfg.optJSONObject("thermal");
        o.put("mode", thermalCfg == null ? "stock" : thermalCfg.optString("mode", "stock"));
        o.put("bypassActive", JSONObject.NULL);

        JSONArray zones = new JSONArray();
        List<Object[]> picked = new ArrayList<>();

        JSONObject raw = rootReadZones();
        if (raw.length() == 0) {
            o.put("zones", zones);
            o.put("zonesSource", "none");
            return o;
        }
        java.util.Iterator<String> keys = raw.keys();
        while (keys.hasNext()) {
            String type = keys.next();
            String value = raw.optString(type);
            if (type.isEmpty() || "virtual".equals(type)) continue;
            Integer t = intOrNull(value);
            if (t == null || t < -400 || t > 2000) continue;
            double c = Math.abs(t) >= 1000 ? t / 1000.0 : t / 10.0;
            if (c < -40 || c > 200) continue;
            picked.add(new Object[]{type, round1(c), priority(type)});
        }
        Collections.sort(picked, new Comparator<Object[]>() {
            @Override
            public int compare(Object[] a, Object[] b) {
                int pa = (Integer) a[2], pb = (Integer) b[2];
                return pa != pb ? pa - pb : ((String) a[0]).compareTo((String) b[0]);
            }
        });
        for (int i = 0; i < picked.size() && i < 10; i++) {
            JSONObject z = new JSONObject();
            z.put("id", picked.get(i)[0]);
            z.put("label", labelOf((String) picked.get(i)[0]));
            z.put("tempC", picked.get(i)[1]);
            zones.put(z);
        }
        o.put("zones", zones);
        o.put("zonesSource", "root");
        return o;
    }

    private static int priority(String type) {
        String t = type.toLowerCase();
        if (t.contains("battery")) return 0;
        if (t.contains("charger") || t.contains("conn") || t.contains("usb")) return 1;
        if (t.contains("cpu")) return 2;
        if (t.contains("gpu")) return 3;
        if (t.contains("ddr") || t.contains("mem")) return 4;
        if (t.contains("modem") || t.contains("pa")) return 5;
        if (t.contains("wifi") || t.contains("wlan")) return 6;
        if (t.contains("skin") || t.contains("shell") || t.contains("quiet")) return 7;
        return 8;
    }

    private static String labelOf(String type) {
        String t = type.toLowerCase();
        if (t.contains("battery")) return "电池";
        if (t.contains("conn")) return "接口";
        if (t.contains("charger")) return "充电芯片";
        if (t.contains("usb")) return "USB";
        if (t.contains("cpu")) return "CPU";
        if (t.contains("gpu")) return "GPU";
        if (t.contains("ddr")) return "内存";
        if (t.contains("modem")) return "基带";
        if (t.contains("wifi") || t.contains("wlan")) return "WLAN";
        if (t.contains("skin") || t.contains("shell")) return "外壳";
        if (t.contains("quiet")) return "静音区";
        return type;
    }

    // ------------------------------------------------------------------ caps

    private static JSONObject caps(Context ctx) throws Exception {
        JSONObject o = new JSONObject();
        boolean root = XjRoot.available(ctx);
        o.put("root", root);
        o.put("rootKind", root ? "Root 可用（su）" : "未授权");
        o.put("battery", true);
        o.put("thermal", true);
        o.put("rear", com.hyperos.xj.rear.RearSupport.isSupported(ctx));
        o.put("freepps", new File("/data/adb/modules/freepps").exists());
        o.put("module", new File("/data/adb/modules/rezhale_toolbox/k5/init.sh").exists()
                || new File("/data/adb/modules/rezhale_toolbox/core/init.sh").exists());
        return o;
    }

    // ----------------------------------------------------------------- utils

    /** 一次 su 调用批量读多个节点，避免每个字段 fork 一次 su */
    private static JSONObject rootRead(String dir) {
        JSONObject out = new JSONObject();
        if (dir == null) return out;
        String cmd = "for k in capacity status temp current_now voltage_now charge_full charge_full_design "
                + "charge_counter remaining_capacity cycle_count health state_of_health battery_soh "
                + "pd_active pps_active real_type; do "
                + "v=$(cat " + dir + "/$k 2>/dev/null); [ -n \"$v\" ] && echo \"$k=$v\"; done";
        XjRoot.Result r = XjRoot.exec(cmd, 6000);
        for (String line : r.out.split("\n")) {
            int idx = line.indexOf('=');
            if (idx <= 0) continue;
            try {
                out.put(line.substring(0, idx).trim(), line.substring(idx + 1).trim());
            } catch (Throwable ignored) {
            }
        }
        return out;
    }

    private static JSONObject rootReadZones() {
        JSONObject out = new JSONObject();
        String cmd = "for z in /sys/class/thermal/thermal_zone*; do "
                + "t=$(cat $z/type 2>/dev/null); v=$(cat $z/temp 2>/dev/null); "
                + "[ -n \"$t\" ] && [ -n \"$v\" ] && echo \"$t=$v\"; done";
        XjRoot.Result r = XjRoot.exec(cmd, 6000);
        for (String line : r.out.split("\n")) {
            int idx = line.indexOf('=');
            if (idx <= 0) continue;
            try {
                String type = line.substring(0, idx).trim();
                if (!out.has(type)) out.put(type, line.substring(idx + 1).trim());
            } catch (Throwable ignored) {
            }
        }
        return out;
    }

    private static String findBatteryDir() {
        String[] candidates = {
                "/sys/class/power_supply/battery", "/sys/class/power_supply/bms",
                "/sys/class/power_supply/qcom-battery", "/sys/class/power_supply/fuelgauge"
        };
        for (String p : candidates) {
            if (new File(p, "capacity").exists()) return p;
        }
        return null;
    }

    private static String firstNonEmpty(JSONObject o, String... keys) {
        for (String k : keys) {
            String v = o.optString(k);
            if (v != null && !v.isEmpty()) return v;
        }
        return null;
    }

    private static Integer mah(String raw) {
        Integer v = intOrNull(raw);
        if (v == null || v <= 0) return null;
        return Math.abs(v) > 100000 ? v / 1000 : v;
    }

    private static Integer intOrNull(String raw) {
        if (raw == null) return null;
        String s = raw.trim();
        if (s.isEmpty()) return null;
        try {
            return Integer.parseInt(s);
        } catch (Throwable t) {
            return null;
        }
    }

    private static double round1(double v) {
        return Math.round(v * 10) / 10.0;
    }

    private static double round2(double v) {
        return Math.round(v * 100) / 100.0;
    }

    private static String read(File f) {
        if (f == null || !f.isFile()) return null;
        BufferedReader r = null;
        try {
            r = new BufferedReader(new FileReader(f));
            StringBuilder sb = new StringBuilder();
            String line;
            while ((line = r.readLine()) != null) sb.append(line).append('\n');
            return sb.toString();
        } catch (Throwable t) {
            return null;
        } finally {
            if (r != null) try { r.close(); } catch (Throwable ignored) { }
        }
    }
}