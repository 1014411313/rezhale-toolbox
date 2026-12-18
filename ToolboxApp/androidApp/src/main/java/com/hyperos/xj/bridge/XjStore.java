package com.hyperos.xj.bridge;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * 应用配置：单一 JSON 文档，按点路径读写（与界面契约一致）。
 * 与背屏的 xjrear 分开存放；写入前逐路径校验，非法值整体拒绝。
 */
final class XjStore {

    private static final String NAME = "xjconfig";
    private static final String KEY = "doc";

    private XjStore() {
    }

    private static SharedPreferences prefs(Context ctx) {
        return ctx.getSharedPreferences(NAME, Context.MODE_PRIVATE);
    }

    /** 默认配置：与界面 mock 的默认值一致，首次启动即这份。 */
    static JSONObject defaults() {
        try {
            JSONObject o = new JSONObject();
            o.put("charge", new JSONObject()
                    .put("power", new JSONObject().put("enabled", true).put("target", 40)));
            o.put("thermal", new JSONObject().put("enabled", true).put("mode", "stock"));
            o.put("scene", new JSONObject()
                    .put("charge", new JSONObject()
                            .put("enabled", true)
                            .put("screenOn", "unlimited")
                            .put("screenOff", "level_1"))
                    .put("schedule", new JSONObject()
                            .put("enabled", false).put("from", 0).put("to", 0).put("level", "level_1"))
                    .put("game", new JSONObject()
                            .put("enabled", true).put("level", "unlimited")
                            .put("apps", new JSONArray()).put("fps", 0).put("bypass", false)));
            o.put("boost", new JSONObject().put("triple", false));
            o.put("bypass", new JSONObject()
                    .put("mode", "auto").put("tempOn", 42).put("tempOff", 39)
                    .put("socThreshold", 80).put("currentA", 0.5));
            o.put("battery", new JSONObject()
                    .put("unlock", true)
                    .put("pss", "guard")
                    .put("freepps", false)
                    .put("cloudBlock", true)
                    .put("cycleMask", new JSONObject().put("enabled", false).put("value", 0))
                    .put("fvGuard", true));
            o.put("rear", new JSONObject()
                    .put("enabled", true)
                    .put("fields", new JSONArray().put("temp").put("soc").put("volt").put("current"))
                    .put("accent", "#376784")
                    .put("fontScale", 1)
                    .put("bg", "default"));
            o.put("look", new JSONObject()
                    .put("theme", "aurora").put("accent", "#376784")
                    .put("glass", 1).put("scale", 1).put("background", "default"));
            o.put("dtbo", new JSONObject()
                    .put("slot", "_a").put("image", "")
                    .put("backupDir", "/sdcard/Download/dtbo_backup"));
            return o;
        } catch (Throwable t) {
            return new JSONObject();
        }
    }

    static JSONObject read(Context ctx) {
        String raw = prefs(ctx).getString(KEY, null);
        if (raw == null || raw.isEmpty()) return defaults();
        try {
            JSONObject doc = new JSONObject(raw);
            JSONObject merged = merge(defaults(), doc);
            return merged;
        } catch (Throwable t) {
            return defaults();
        }
    }

    /** 默认值兜底：缺键补默认，避免升级后旧文档缺字段。 */
    private static JSONObject merge(JSONObject base, JSONObject override) {
        JSONObject out = new JSONObject();
        try {
            java.util.Iterator<String> it = base.keys();
            while (it.hasNext()) {
                String k = it.next();
                Object bv = base.opt(k);
                Object ov = override.opt(k);
                if (bv instanceof JSONObject && ov instanceof JSONObject) {
                    out.put(k, merge((JSONObject) bv, (JSONObject) ov));
                } else if (ov != null) {
                    out.put(k, ov);
                } else {
                    out.put(k, bv);
                }
            }
            java.util.Iterator<String> it2 = override.keys();
            while (it2.hasNext()) {
                String k = it2.next();
                if (!out.has(k)) out.put(k, override.opt(k));
            }
        } catch (Throwable ignored) {
        }
        return out;
    }

    static void write(Context ctx, JSONObject doc) {
        prefs(ctx).edit().putString(KEY, doc.toString()).apply();
    }

    static Object get(JSONObject doc, String path) {
        String[] parts = path.split("\\.");
        Object cur = doc;
        for (String part : parts) {
            if (!(cur instanceof JSONObject)) return null;
            JSONObject obj = (JSONObject) cur;
            if (!obj.has(part)) return null;
            cur = obj.opt(part);
        }
        return cur;
    }

    /** 批量写入用：只改内存文档，由调用方决定何时落盘。返回 null 表示成功。 */
    static String setValue(JSONObject doc, String path, Object value) {
        String invalid = validate(path, value);
        if (invalid != null) return invalid;
        return assign(doc, path, value);
    }

    /** 单键写入：校验 + 落盘。返回 null 表示成功。 */
    static String set(Context ctx, String path, Object value) {
        String invalid = validate(path, value);
        if (invalid != null) return invalid;
        JSONObject doc = read(ctx);
        String assignError = assign(doc, path, value);
        if (assignError != null) return assignError;
        write(ctx, doc);
        return null;
    }

    private static String assign(JSONObject doc, String path, Object value) {
        String[] parts = path.split("\\.");
        Object cur = doc;
        try {
            for (int i = 0; i < parts.length - 1; i++) {
                Object next = ((JSONObject) cur).opt(parts[i]);
                if (!(next instanceof JSONObject)) {
                    next = new JSONObject();
                    ((JSONObject) cur).put(parts[i], next);
                }
                cur = next;
            }
            ((JSONObject) cur).put(parts[parts.length - 1], value);
        } catch (Throwable t) {
            return "写入失败：" + t;
        }
        return null;
    }

    /* ------------------------------------------------------------ 校验 */
    private static String validate(String path, Object v) {
        switch (path) {
            case "charge.power.enabled":
            case "thermal.enabled":
            case "scene.charge.enabled":
            case "scene.schedule.enabled":
            case "scene.game.enabled":
            case "scene.game.bypass":
            case "boost.triple":
            case "battery.unlock":
            case "battery.freepps":
            case "battery.cloudBlock":
            case "battery.fvGuard":
            case "battery.cycleMask.enabled":
            case "rear.enabled":
                return v instanceof Boolean ? null : "该开关只接受 true/false";

            case "charge.power.target":
                if ("full".equals(v)) return null;
                Integer w = asInt(v);
                if (w == null || w < 5 || w > 120) return "功率必须是 full 或 5–120";
                return null;

            case "thermal.mode":
            case "scene.charge.screenOn":
                return isLevel(v, true) ? null : "档位非法";

            case "scene.charge.screenOff":
            case "scene.schedule.level":
                return isLevel(v, false) ? null : "档位非法";

            case "scene.game.level":
                return isLevel(v, true) ? null : "档位非法";

            case "scene.schedule.from":
            case "scene.schedule.to":
                Integer h = asInt(v);
                return h != null && h >= 0 && h <= 23 ? null : "小时需在 0–23";

            case "scene.game.fps":
            case "bypass.tempOn":
            case "bypass.tempOff":
                Integer n = asInt(v);
                if (n == null || n < 0 || n > 144) return "数值范围非法";
                if (path.startsWith("bypass.") && n > 60) return "温度上限 60℃";
                return null;

            case "bypass.socThreshold":
            case "battery.cycleMask.value":
                Integer p = asInt(v);
                if (p == null || p < 0) return "数值范围非法";
                if (path.startsWith("battery.") && p > 9999) return "循环次数上限 9999";
                if (path.startsWith("bypass.") && p > 100) return "电量阈值为百分比";
                return null;

            case "bypass.mode":
                return "off".equals(v) || "manual".equals(v) || "auto".equals(v)
                        ? null : "旁路模式非法";

            case "battery.pss":
                return "off".equals(v) || "on".equals(v) || "guard".equals(v)
                        ? null : "PSS 模式非法";

            case "look.accent":
            case "rear.accent":
                return v instanceof String && ((String) v).matches("#[0-9A-Fa-f]{6}")
                        ? null : "颜色必须是 #RRGGBB";

            case "look.glass":
                Integer g = asInt(v);
                return g != null && g >= 0 && g <= 2 ? null : "玻璃强度 0–2";

            case "look.scale":
                try {
                    float f = Float.parseFloat(String.valueOf(v));
                    return f >= 0.85f && f <= 1.15f ? null : "缩放 0.85–1.15";
                } catch (Throwable t) {
                    return "缩放必须是数字";
                }

            case "look.theme":
                return v instanceof String && ((String) v).matches("[a-z0-9-]{1,24}")
                        ? null : "主题 id 非法";

            case "rear.fields":
                if (!(v instanceof JSONArray)) return "字段必须是数组";
                JSONArray arr = (JSONArray) v;
                if (arr.length() > 4) return "背屏最多 4 个字段";
                for (int i = 0; i < arr.length(); i++) {
                    String id = arr.optString(i);
                    if (!FIELD_IDS.contains(id)) return "未知字段：" + id;
                }
                return null;

            case "rear.fontScale":
                try {
                    float s = Float.parseFloat(String.valueOf(v));
                    return s >= 0.8f && s <= 1.4f ? null : "字号 0.8–1.4";
                } catch (Throwable t) {
                    return "字号必须是数字";
                }

            case "rear.bg":
                if ("default".equals(v)) return null;
                if (v instanceof String) {
                    String s = (String) v;
                    if (s.startsWith("color:")) return s.substring(6).matches("#[0-9A-Fa-f]{6}") ? null : "颜色非法";
                    if (s.startsWith("image:")) return s.substring(6).startsWith("/") && !s.contains("..") ? null : "路径非法";
                }
                return "背景值非法";

            case "dtbo.image":
            case "dtbo.backupDir":
                return v instanceof String ? null : "必须是字符串";

            default:
                return "未知配置项：" + path;
        }
    }

    private static final java.util.Set<String> FIELD_IDS = new java.util.HashSet<>(java.util.Arrays.asList(
            "temp", "soc", "volt", "current", "power", "status", "design", "full",
            "health", "cycle", "spoof", "protocol", "remaining", "life"));

    private static Integer asInt(Object v) {
        if (v instanceof Number) return ((Number) v).intValue();
        try {
            return Integer.parseInt(String.valueOf(v).trim());
        } catch (Throwable t) {
            return null;
        }
    }

    private static boolean isLevel(Object v, boolean allowUnlimited) {
        if (!(v instanceof String)) return false;
        String s = (String) v;
        if (allowUnlimited && "unlimited".equals(s)) return true;
        return s.matches("level_[1-5]");
    }
}