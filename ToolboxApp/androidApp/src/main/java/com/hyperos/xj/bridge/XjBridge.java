package com.hyperos.xj.bridge;

import android.content.Context;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;

import com.hyperos.xj.MainActivity;
import com.hyperos.xj.rear.Prefs;
import com.hyperos.xj.rear.RearConfig;
import com.hyperos.xj.rear.RearService;
import com.hyperos.xj.rear.RearSupport;

import org.json.JSONArray;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import org.json.JSONObject;

import java.util.Iterator;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * 网页唯一入口：call(id, op, args) → 完成后回调 window.__xjDone(id, payload)。
 * 只暴露白名单操作，不提供任意命令执行、任意文件访问或任意 URL 加载。
 * 所有写操作返回真实结果；控制层未接入时如实返回 pending，不伪造成功。
 */
public final class XjBridge {

    public static final String NAME = "XjNative";

    private final Context ctx;
    private final WebView web;
    private final MainActivity host;
    private final ExecutorService pool = Executors.newSingleThreadExecutor();

    /** 文件选择器：等待返回的调用 id */
    private volatile String pickerCallId;
    private volatile String pickerKind;

    public XjBridge(MainActivity host, WebView web) {
        this.host = host;
        this.ctx = host.getApplicationContext();
        this.web = web;
    }

    @JavascriptInterface
    public void call(final String id, final String op, final String argsJson) {
        pool.execute(new Runnable() {
            @Override
            public void run() {
                JSONObject args;
                try {
                    args = (argsJson == null || argsJson.isEmpty()) ? new JSONObject() : new JSONObject(argsJson);
                } catch (Throwable t) {
                    reply(id, false, null, "参数不是合法 JSON");
                    return;
                }
                try {
                    dispatch(id, op == null ? "" : op, args);
                } catch (Throwable t) {
                    XjLog.write(ctx, "bridge", op + " 失败：" + t);
                    reply(id, false, null, "接口异常：" + t);
                }
            }
        });
    }

    private void dispatch(String id, String op, JSONObject args) throws Exception {
        switch (op) {
            case "status": {
                JSONObject data = XjStatus.snapshot(ctx);
                data.put("mode", "live");
                reply(id, true, data, null);
                return;
            }
            case "config.get": {
                JSONObject data = XjStore.read(ctx);
                data.put("mode", "live");
                reply(id, true, data, null);
                return;
            }
            case "config.set": {
                JSONObject doc = XjStore.read(ctx);
                JSONArray applied = new JSONArray();
                JSONArray rejected = new JSONArray();
                Iterator<String> keys = args.keys();
                while (keys.hasNext()) {
                    String path = keys.next();
                    Object value = args.opt(path);
                    String invalid = XjStore.setValue(doc, path, value);
                    if (invalid == null) {
                        applied.put(path);
                    } else {
                        rejected.put(new JSONObject().put("key", path).put("reason", invalid));
                    }
                }
                if (applied.length() > 0) XjStore.write(ctx, doc);
                JSONObject data = new JSONObject()
                        .put("applied", applied)
                        .put("rejected", rejected)
                        .put("mode", "live");
                reply(id, true, data, null);
                return;
            }
            case "apply": {
                reply(id, true, applyIntent(args), null);
                return;
            }
            case "diag.run": {
                reply(id, true, diagnostic(), null);
                return;
            }
            case "log.tail": {
                int n = args.optInt("n", 120);
                JSONArray lines = new JSONArray();
                String raw = XjLog.tail(ctx, n);
                for (String line : raw.split("\n")) {
                    if (!line.isEmpty()) lines.put(line);
                }
                JSONObject data = new JSONObject().put("lines", lines).put("mode", "live");
                reply(id, true, data, null);
                return;
            }
            case "rear.get": {
                JSONObject data = new JSONObject()
                        .put("supported", RearSupport.isSupported(ctx))
                        .put("mode", "live");
                reply(id, true, data, null);
                return;
            }
            case "rear.set": {
                reply(id, true, applyRear(args), null);
                return;
            }
            case "apps.list": {
                // 本应用不申请 QUERY_ALL_PACKAGES：应用列表必须由宿主按需授权后提供
                reply(id, false, null, "未授予应用列表权限，暂不能读取已安装应用");
                return;
            }
            case "pick.image": {
                if (pickerCallId != null) {
                    reply(id, false, null, "上一次选择尚未完成");
                    return;
                }
                pickerCallId = id;
                pickerKind = args.optString("kind", "image");
                host.openPicker(pickerKind);
                return;
            }
            case "share": {
                String text = args.optString("text", "");
                host.shareText(text);
                reply(id, true, new JSONObject().put("mode", "live"), null);
                return;
            }
            case "update.check": {
                reply(id, false, null, "未配置更新源，本版本不联网检查更新");
                return;
            }
            default:
                reply(id, false, null, "未实现的操作：" + op);
        }
    }

    /* ------------------------------------------------------- 真实执行（K5） */
    private static final String SCRIPT_ASSET = "k5/xjapply.sh";
    private static final int APPLY_TIMEOUT_MS = 40000;

    /**
     * 把界面意图交给 K5 执行：
     *   1) 没有 Root → 明确拒绝（不假装成功）；
     *   2) 把执行脚本从 assets 释放到应用私有目录（内容变了才重写）；
     *   3) su 执行 sh 脚本，读回 OK/ERR 与原因。
     */
    private JSONObject applyIntent(JSONObject args) throws Exception {
        String target = args.optString("target", "");
        Object value = args.opt("value");
        JSONObject out = new JSONObject().put("mode", "live").put("target", target);

        // 背屏不走 shell：由 LSP 模块的配置通道完成
        if (target.startsWith("rear")) {
            JSONObject one = new JSONObject();
            one.put(target, value);
            applyRear(one);
            return out.put("accepted", true).put("pending", false).put("reason", "背屏设置已写入配置通道");
        }

        if (target.isEmpty()) {
            return out.put("accepted", false).put("pending", false).put("reason", "缺少操作目标");
        }

        if (!XjRoot.available(ctx)) {
            return out.put("accepted", false).put("pending", false)
                    .put("reason", "未授权 Root，无法执行（请先在 Root 管理器里给本应用授权）");
        }

        String script = ensureScript();
        if (script == null) {
            return out.put("accepted", false).put("pending", false).put("reason", "执行脚本释放失败");
        }

        String scriptTarget = scriptTarget(target, value);
        if (scriptTarget == null) {
            return out.put("accepted", false).put("pending", false).put("reason", "不支持的操作：" + target);
        }
        String argument = argumentOf(target, value);

        String cmd = "sh " + shq(script) + " " + shq(scriptTarget)
                + (argument == null || argument.isEmpty() ? "" : " " + shq(argument));

        XjLog.write(ctx, "apply", scriptTarget + " " + (argument == null ? "" : argument));
        XjRoot.Result result = XjRoot.exec(cmd, APPLY_TIMEOUT_MS);

        String text = result.out == null ? "" : result.out.trim();
        if (result.timeout) {
            return out.put("accepted", false).put("pending", false)
                    .put("reason", "执行超时（可能仍在写入），请稍后回读状态确认");
        }
        String first = text.isEmpty() ? "" : text.split("\n")[0].trim();
        if (first.startsWith("OK:")) {
            return out.put("accepted", true).put("pending", false)
                    .put("reason", first.substring(3).trim())
                    .put("output", text);
        }
        if (first.startsWith("ERR:")) {
            return out.put("accepted", false).put("pending", false)
                    .put("reason", first.substring(4).trim())
                    .put("output", text);
        }
        return out.put("accepted", false).put("pending", false)
                .put("reason", text.isEmpty() ? "执行没有返回结果（退出码 " + result.code + "）" : "执行失败：" + first)
                .put("output", text);
    }

    /** 界面路径 → 脚本分支名 */
    private String scriptTarget(String target, Object value) throws Exception {
        if ("charge.power.target".equals(target)) return "charge.power";
        if ("charge.power.enabled".equals(target)) {
            boolean on = value instanceof Boolean && (Boolean) value;
            return on ? "charge.power" : "charge.power.off";
        }
        if ("battery.cycleMask".equals(target)) return "battery.cycleMask";
        if ("dtbo.backup".equals(target)) return "dtbo.backup";
        if ("dtbo.flash".equals(target)) return "dtbo.flash";
        return target;
    }

    /** 界面值 → 脚本参数（布尔转 1/0，对象拆成脚本能读的字符串） */
    private String argumentOf(String target, Object value) throws Exception {
        if ("battery.sync".equals(target)) return "";
        if ("charge.power.enabled".equals(target)) {
            boolean on = value instanceof Boolean && (Boolean) value;
            if (!on) return "";
            Object saved = XjStore.get(XjStore.read(ctx), "charge.power.target");
            return saved == null ? "full" : String.valueOf(saved);
        }
        if ("charge.power.target".equals(target)) return String.valueOf(value);
        if ("battery.cycleMask".equals(target)) {
            JSONObject o = value instanceof JSONObject ? (JSONObject) value : new JSONObject();
            boolean on = o.optBoolean("enabled", false);
            return on ? String.valueOf(o.optInt("value", 0)) : "clear";
        }
        if ("scene.game.apps".equals(target)) {
            if (value instanceof JSONArray) {
                JSONArray arr = (JSONArray) value;
                StringBuilder sb = new StringBuilder();
                for (int i = 0; i < arr.length() && i < 40; i++) {
                    String pkg = arr.optString(i, "").trim();
                    if (pkg.isEmpty() || !pkg.matches("[A-Za-z0-9._]+")) continue;
                    if (sb.length() > 0) sb.append(',');
                    sb.append(pkg);
                }
                return sb.toString();
            }
            return "";
        }
        if ("dtbo.flash".equals(target)) {
            JSONObject o = value instanceof JSONObject ? (JSONObject) value : new JSONObject();
            String image = o.optString("image", "");
            String slot = o.optString("slot", "");
            if (slot.startsWith("_")) slot = slot.substring(1);
            return image + "|" + slot;
        }
        if (value == null) return "";
        if (value instanceof Boolean) return ((Boolean) value) ? "1" : "0";
        if (value instanceof Number) {
            double d = ((Number) value).doubleValue();
            if (d == Math.rint(d)) return String.valueOf((long) d);
            return String.valueOf(d);
        }
        return String.valueOf(value);
    }

    /** 释放执行脚本：内容变化时才重写，避免每次调用都写盘 */
    private String ensureScript() {
        File out = new File(ctx.getFilesDir(), "xjapply.sh");
        try {
            byte[] asset = readAll(ctx.getAssets().open(SCRIPT_ASSET));
            if (out.isFile() && out.length() == asset.length && sameBytes(out, asset)) {
                return out.getAbsolutePath();
            }
            FileOutputStream fos = new FileOutputStream(out);
            try {
                fos.write(asset);
            } finally {
                fos.close();
            }
            return out.getAbsolutePath();
        } catch (Throwable t) {
            XjLog.write(ctx, "apply", "释放脚本失败：" + t);
            return null;
        }
    }

    private static byte[] readAll(InputStream in) throws Exception {
        try {
            java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
            return bos.toByteArray();
        } finally {
            try { in.close(); } catch (Throwable ignored) { }
        }
    }

    private static boolean sameBytes(File file, byte[] expect) {
        try {
            if (file.length() != expect.length) return false;
            InputStream in = new java.io.FileInputStream(file);
            byte[] actual = readAll(in);
            return java.util.Arrays.equals(actual, expect);
        } catch (Throwable t) {
            return false;
        }
    }

    private static String shq(String value) {
        if (value == null) return "''";
        return "'" + value.replace("'", "'\\''") + "'";
    }

    /* ------------------------------------------------------------ 背屏 */
    private JSONObject applyRear(JSONObject args) throws Exception {
        if (!RearSupport.isSupported(ctx)) {
            return new JSONObject()
                    .put("applied", new JSONArray())
                    .put("rejected", new JSONArray()
                            .put(new JSONObject().put("key", "rear.enabled").put("reason", "本机无背屏宿主")))
                    .put("mode", "live");
        }

        RearConfig old = Prefs.read(ctx);
        boolean enabled = args.has("rear.enabled") ? args.optBoolean("rear.enabled") : old.enabled;

        String fields = old.fields;
        if (args.has("rear.fields")) {
            Object raw = args.opt("rear.fields");
            if (raw instanceof JSONArray) {
                JSONArray arr = (JSONArray) raw;
                StringBuilder sb = new StringBuilder();
                for (int i = 0; i < arr.length() && i < 4; i++) {
                    if (sb.length() > 0) sb.append(',');
                    sb.append(arr.optString(i));
                }
                fields = sb.length() == 0 ? RearConfig.DEFAULT_FIELDS : sb.toString();
            }
        }

        float fontScale = args.has("rear.fontScale")
                ? (float) args.optDouble("rear.fontScale", old.fontScale)
                : old.fontScale;
        String accent = args.has("rear.accent") ? args.optString("rear.accent", old.accent) : old.accent;

        String bgColor = old.bgColor;
        String bgImage = old.bgImagePath;
        if (args.has("rear.bg")) {
            String bg = args.optString("rear.bg", "default");
            if (bg.startsWith("color:")) {
                bgColor = bg.substring(6);
                bgImage = "";
            } else if (bg.startsWith("image:")) {
                bgImage = bg.substring(6);
                bgColor = null;
            } else {
                bgColor = null;
                bgImage = "";
            }
        }

        RearConfig cfg = new RearConfig(enabled, old.keepOn, accent, fontScale, fields, bgColor, bgImage);
        Prefs.write(ctx, cfg);
        if (cfg.enabled) RearService.start(ctx);
        else RearService.stop(ctx);

        JSONArray applied = new JSONArray();
        Iterator<String> it = args.keys();
        while (it.hasNext()) applied.put(it.next());

        XjLog.write(ctx, "rear", "enabled=" + cfg.enabled + " fields=" + cfg.fields);
        return new JSONObject()
                .put("applied", applied)
                .put("rejected", new JSONArray())
                .put("mode", "live");
    }

    /* ------------------------------------------------------------ 诊断 */
    private JSONObject diagnostic() throws Exception {
        JSONArray checks = new JSONArray();
        JSONObject caps = XjStatus.snapshot(ctx).optJSONObject("caps");
        boolean root = caps != null && caps.optBoolean("root", false);
        boolean battery = caps != null && caps.optBoolean("battery", false);
        boolean thermal = caps != null && caps.optBoolean("thermal", false);
        boolean rear = RearSupport.isSupported(ctx);

        checks.put(check("Root 授权", root, root ? "已授权（可读 /data/adb）" : "未检测到 su/Magisk"));
        checks.put(check("电池节点", battery, battery ? "可读" : "不可读"));
        checks.put(check("温区节点", thermal, thermal ? "可读" : "不可读"));
        checks.put(check("背屏宿主", rear, rear ? "com.xiaomi.subscreencenter 已安装" : "未检测到背屏宿主"));
        checks.put(check("K5 控制层", false, "本版本未接入：写操作只保存配置"));

        return new JSONObject()
                .put("checks", checks)
                .put("text", "诊断仅包含本应用可读取的状态；控制层未接入前不报告硬件写入结果。")
                .put("mode", "live");
    }

    private JSONObject check(String name, boolean ok, String detail) throws Exception {
        return new JSONObject().put("name", name).put("ok", ok).put("detail", detail);
    }

    /* ------------------------------------------------------------ 回调 */
    public void onPicked(String path) {
        String id = pickerCallId;
        pickerCallId = null;
        if (id == null) return;
        try {
            if (path == null) {
                reply(id, false, new JSONObject().put("cancelled", true).put("mode", "live"), "已取消选择");
            } else {
                reply(id, true, new JSONObject().put("path", path).put("mode", "live"), null);
            }
        } catch (Throwable t) {
            reply(id, false, null, "选择结果回传失败：" + t);
        }
    }

    public void onPickFailed(String reason) {
        String id = pickerCallId;
        pickerCallId = null;
        if (id == null) return;
        reply(id, false, null, reason);
    }

    private void reply(String id, boolean ok, JSONObject data, String err) {
        JSONObject payload = new JSONObject();
        try {
            payload.put("ok", ok);
            if (data != null) payload.put("data", data);
            payload.put("err", err == null ? "" : err);
        } catch (Throwable ignored) {
        }
        String js = "window.__xjDone && window.__xjDone(" + JSONObject.quote(id == null ? "" : id)
                + "," + payload.toString() + ")";
        if (web != null) {
            final String script = js;
            web.post(new Runnable() {
                @Override
                public void run() {
                    try {
                        web.evaluateJavascript(script, null);
                    } catch (Throwable ignored) {
                    }
                }
            });
        }
    }

    public void shutdown() {
        pool.shutdownNow();
    }
}