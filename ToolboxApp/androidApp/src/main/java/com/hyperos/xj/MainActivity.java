package com.hyperos.xj;

import android.app.Activity;
import android.content.Intent;
import android.content.res.Configuration;
import android.net.Uri;
import android.graphics.Color;
import android.graphics.Insets;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.webkit.ConsoleMessage;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import com.hyperos.xj.bridge.XjBridge;
import com.hyperos.xj.bridge.XjLog;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

public class MainActivity extends Activity {

    private static final String HOST = "appassets.androidplatform.net";
    private static final String BASE_URL = "https://" + HOST + "/assets/ui/index.html";
    private static final String ASSET_ROOT = "/assets/ui/";
    private static final int MAX_ASSET_BYTES = 2 * 1024 * 1024;
    private static final String CSP = "default-src 'none'; script-src 'self' 'unsafe-inline'; "
            + "style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self'; "
            + "connect-src 'self'; frame-src 'self'; font-src 'self' data:; object-src 'none'; "
            + "base-uri 'none'; form-action 'none'; frame-ancestors 'self'; worker-src 'none'";

    private static final int PICK_REQUEST = 1001;

    private WebView web;
    private NativeShell nativeShell;
    private XjBridge bridge;
    private String pendingKind = "image";
    private int insetTop;
    private int insetRight;
    private int insetBottom;
    private int insetLeft;
    private boolean pageReady;
    private Boolean pageDark;
    private Object backCallback;
    private boolean backPending;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            getWindow().getAttributes().layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
        }

        web = new WebView(this);
        web.setBackgroundColor(Color.TRANSPARENT);
        setContentView(web);
        applyEdgeToEdge();
        if (Build.VERSION.SDK_INT >= 33) {
            android.window.OnBackInvokedCallback callback = () -> handleBackPressed();
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT, callback);
            backCallback = callback;
        }

        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setAllowFileAccessFromFileURLs(false);
        settings.setAllowUniversalAccessFromFileURLs(false);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setSupportZoom(false);
        settings.setTextZoom(100);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        }

        web.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                Insets bars = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout());
                insetTop = bars.top;
                insetRight = bars.right;
                insetBottom = bars.bottom;
                insetLeft = bars.left;
            } else {
                insetTop = insets.getSystemWindowInsetTop();
                insetRight = insets.getSystemWindowInsetRight();
                insetBottom = insets.getSystemWindowInsetBottom();
                insetLeft = insets.getSystemWindowInsetLeft();
            }
            applyPageInsets();
            return insets;
        });
        web.setOverScrollMode(View.OVER_SCROLL_NEVER);
        web.setVerticalScrollBarEnabled(false);
        nativeShell = new NativeShell(this, web);
        web.addJavascriptInterface(nativeShell, "NativeShell");
        bridge = new XjBridge(this, web);
        web.addJavascriptInterface(bridge, XjBridge.NAME);
        web.setWebViewClient(new LocalAssetClient());
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onConsoleMessage(ConsoleMessage message) {
                android.util.Log.d("RezhaleWeb", message.message() + " @" + message.lineNumber());
                return true;
            }
        });

        try {
            String html = new String(readAsset("index.html"), StandardCharsets.UTF_8);
            web.loadDataWithBaseURL(BASE_URL, prepareMainDocument(html), "text/html", "UTF-8", null);
        } catch (IOException | IllegalArgumentException error) {
            web.loadDataWithBaseURL(BASE_URL,
                    "<!doctype html><meta charset=\"utf-8\"><title>加载失败</title><p>本地页面资源缺失。</p>",
                    "text/html", "UTF-8", null);
        }
    }

    private boolean isAppThemeDark() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            android.util.TypedValue value = new android.util.TypedValue();
            if (getTheme().resolveAttribute(android.R.attr.isLightTheme, value, true)) {
                return value.data == 0;
            }
        }
        return false;
    }

    private void applyEdgeToEdge() {
        Window window = getWindow();
        boolean systemDark = (getResources().getConfiguration().uiMode
                & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
        // WebView 在深色宿主主题下可能把浅色网页算法渲染成暗色，图标需随实际渲染变白。
        boolean dark = isAppThemeDark() || systemDark || Boolean.TRUE.equals(pageDark);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.setDecorFitsSystemWindows(false);
            window.setStatusBarColor(Color.TRANSPARENT);
            window.setNavigationBarColor(Color.TRANSPARENT);
            window.setStatusBarContrastEnforced(false);
            window.setNavigationBarContrastEnforced(false);
        } else {
            int flags = View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                    | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION;
            window.getDecorView().setSystemUiVisibility(flags);
            window.setStatusBarColor(Color.TRANSPARENT);
            window.setNavigationBarColor(Color.TRANSPARENT);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                window.setStatusBarContrastEnforced(false);
                window.setNavigationBarContrastEnforced(false);
            }
        }
        setSystemBarIconStyle(dark);
    }

    private void setSystemBarIconStyle(boolean dark) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            WindowInsetsController controller = getWindow().getInsetsController();
            if (controller == null) return;
            int mask = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                    | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
            controller.setSystemBarsAppearance(dark ? 0 : mask, mask);
        } else {
            View decor = getWindow().getDecorView();
            int flags = decor.getSystemUiVisibility();
            int mask = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                mask |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
            }
            flags &= ~mask;
            if (!dark) flags |= mask;
            decor.setSystemUiVisibility(flags);
        }
    }

    public void setPageDark(final boolean dark) {
        runOnUiThread(() -> {
            if (pageDark != null && pageDark == dark) return;
            pageDark = dark;
            applyEdgeToEdge();
        });
    }

    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        applyEdgeToEdge();
    }

    private void applyPageInsets() {
        if (web == null || !pageReady) return;
        // WindowInsets 是物理像素，WebView 的 CSS px 需要按屏幕密度换算。
        float density = getResources().getDisplayMetrics().density;
        String top = Math.round(insetTop / density) + "px";
        String right = Math.round(insetRight / density) + "px";
        String bottom = Math.round(insetBottom / density) + "px";
        String left = Math.round(insetLeft / density) + "px";
        String values = "s.setProperty('--native-safe-top','" + top + "');"
                + "s.setProperty('--native-safe-right','" + right + "');"
                + "s.setProperty('--native-safe-bottom','" + bottom + "');"
                + "s.setProperty('--native-safe-left','" + left + "');";
        String barSync = "if(!window.__rezhaleBarSync){"
                + "window.__rezhaleBarSync=function(){"
                + "var dark=false;try{dark=window.matchMedia('(prefers-color-scheme: dark)').matches;}catch(e){}"
                + "try{var cs=getComputedStyle(document.documentElement);"
                + "if((cs.colorScheme||'').trim()==='dark')dark=true;"
                + "if(!dark){var v=cs.getPropertyValue('--bg').trim();"
                + "if(/^#[0-9a-f]{6}$/i.test(v)){"
                + "var r=parseInt(v.slice(1,3),16),g=parseInt(v.slice(3,5),16),b=parseInt(v.slice(5,7),16);"
                + "if(0.299*r+0.587*g+0.114*b<128)dark=true;}}}catch(e){}"
                + "try{if(window.NativeShell&&window.NativeShell.setPageDark)window.NativeShell.setPageDark(dark);}catch(e){}"
                + "};try{var mq=window.matchMedia('(prefers-color-scheme: dark)');"
                + "if(mq.addEventListener)mq.addEventListener('change',window.__rezhaleBarSync);"
                + "else if(mq.addListener)mq.addListener(window.__rezhaleBarSync);}catch(e){}"
                + "}try{window.__rezhaleBarSync();}catch(e){}";
        String script = "(function(){var d=document.documentElement;if(!d)return;var s=d.style;"
                + values + barSync
                + "try{window.dispatchEvent(new Event('nativeinsets'));}catch(e){}"
                + "try{var f=document.getElementById('homeCell');"
                + "var c=f&&f.contentDocument&&f.contentDocument.documentElement;"
                + "if(c){var s=c.style;" + values + "}}catch(e){}})();";
        web.evaluateJavascript(script, null);
    }

    public void openPicker(String kind) {
        pendingKind = "image".equals(kind) ? "image" : "file";
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("image".equals(pendingKind) ? "image/*" : "*/*");
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            startActivityForResult(intent, PICK_REQUEST);
        } catch (RuntimeException error) {
            if (bridge != null) bridge.onPickFailed("无法打开系统选择器：" + error.getMessage());
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != PICK_REQUEST || bridge == null) return;
        if (resultCode != RESULT_OK || data == null || data.getData() == null) {
            bridge.onPicked(null);
            return;
        }
        try {
            Uri uri = data.getData();
            File directory = new File(getFilesDir(), "pick");
            if (!directory.exists() && !directory.mkdirs()) {
                bridge.onPickFailed("无法创建缓存目录");
                return;
            }
            File target = new File(directory, "pick-" + System.currentTimeMillis() + guessExt(uri));
            InputStream input = getContentResolver().openInputStream(uri);
            if (input == null) {
                bridge.onPickFailed("无法读取所选文件");
                return;
            }
            try (InputStream in = input; FileOutputStream out = new FileOutputStream(target)) {
                byte[] buffer = new byte[8192];
                int count;
                while ((count = in.read(buffer)) != -1) out.write(buffer, 0, count);
            }
            bridge.onPicked(target.getAbsolutePath());
        } catch (Exception error) {
            bridge.onPickFailed("复制所选文件失败：" + error.getMessage());
        }
    }

    private String guessExt(Uri uri) {
        String type = getContentResolver().getType(uri);
        if (type == null) return ".bin";
        if (type.contains("png")) return ".png";
        if (type.contains("jpeg") || type.contains("jpg")) return ".jpg";
        if (type.contains("webp")) return ".webp";
        if (type.contains("gif")) return ".gif";
        if (type.contains("mp4")) return ".mp4";
        return ".bin";
    }

    public void shareText(String text) {
        Intent intent = new Intent(Intent.ACTION_SEND);
        intent.setType("text/plain");
        intent.putExtra(Intent.EXTRA_TEXT, text == null ? "" : text);
        try {
            startActivity(Intent.createChooser(intent, "分享"));
        } catch (RuntimeException error) {
            Toast.makeText(this, "系统分享不可用", Toast.LENGTH_SHORT).show();
        }
    }

    private final class LocalAssetClient extends WebViewClient {
        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            String scheme = uri.getScheme();
            if ("data".equalsIgnoreCase(scheme) || "about".equalsIgnoreCase(scheme)) return null;
            if (!isTrustedOrigin(uri)) return error(403, "Forbidden");
            String method = request.getMethod();
            if (!"GET".equalsIgnoreCase(method) && !"HEAD".equalsIgnoreCase(method)) {
                return error(405, "Method Not Allowed");
            }
            String path = relativePath(uri);
            if (path == null) return error(400, "Bad Request");
            String mime = mimeFor(path);
            if (mime == null) return error(404, "Not Found");
            try {
                byte[] bytes = readAsset(path);
                Map<String, String> headers = responseHeaders(bytes.length, path.endsWith(".html"));
                long[] range = parseRange(request, bytes.length);
                if (range == null) {
                    headers.put("Accept-Ranges", "bytes");
                    return response(mime, 200, "OK", headers,
                            "HEAD".equalsIgnoreCase(method) ? new byte[0] : bytes);
                }
                if (range[0] < 0) {
                    headers.put("Content-Range", "bytes */" + bytes.length);
                    return response(mime, 416, "Range Not Satisfiable", headers, new byte[0]);
                }
                int start = (int) range[0];
                int end = (int) range[1];
                byte[] body = new byte[end - start + 1];
                System.arraycopy(bytes, start, body, 0, body.length);
                headers.put("Content-Length", Integer.toString(body.length));
                headers.put("Content-Range", "bytes " + start + "-" + end + "/" + bytes.length);
                headers.put("Accept-Ranges", "bytes");
                return response(mime, 206, "Partial Content", headers,
                        "HEAD".equalsIgnoreCase(method) ? new byte[0] : body);
            } catch (IOException error) {
                return MainActivity.error(404, "Not Found");
            }
        }

        @Override
        public void onPageCommitVisible(WebView view, String url) {
            super.onPageCommitVisible(view, url);
            if (url != null && url.startsWith(BASE_URL)) {
                pageReady = true;
                view.requestApplyInsets();
                applyPageInsets();
            }
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            super.onPageFinished(view, url);
            if (url != null && url.startsWith(BASE_URL)) {
                pageReady = true;
                view.requestApplyInsets();
                applyPageInsets();
            }
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            if (isTrustedOrigin(uri) && "GET".equalsIgnoreCase(request.getMethod())
                    && !request.isRedirect() && uri.getQuery() == null
                    && isDocument(relativePath(uri))) {
                return false;
            }
            String scheme = uri.getScheme();
            if ("https".equalsIgnoreCase(scheme) || "http".equalsIgnoreCase(scheme)) {
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (RuntimeException error) {
                    Toast.makeText(MainActivity.this, "没有可打开该链接的应用", Toast.LENGTH_SHORT).show();
                }
            }
            return true;
        }
    }

    private static boolean isTrustedOrigin(Uri uri) {
        return uri != null && "https".equalsIgnoreCase(uri.getScheme())
                && HOST.equalsIgnoreCase(uri.getHost())
                && (uri.getPort() == -1 || uri.getPort() == 443)
                && uri.getUserInfo() == null;
    }

    private static String relativePath(Uri uri) {
        String path = uri.getPath();
        if (path == null || !path.startsWith(ASSET_ROOT) || path.indexOf('\\') >= 0
                || path.indexOf('\0') >= 0) return null;
        String relative = path.substring(ASSET_ROOT.length());
        if (relative.isEmpty()) return null;
        for (String segment : relative.split("/", -1)) {
            if (segment.isEmpty() || ".".equals(segment) || "..".equals(segment)) return null;
        }
        return relative;
    }

    private static boolean isDocument(String path) {
        return "index.html".equals(path) || "cell/index.html".equals(path);
    }

    private static String mimeFor(String path) {
        String lower = path.toLowerCase(Locale.ROOT);
        if (".file/xj1".equals(lower)) return "application/octet-stream";
        if (lower.endsWith(".html")) return "text/html";
        if (lower.endsWith(".css")) return "text/css";
        if (lower.endsWith(".js")) return "text/javascript";
        if (lower.endsWith(".mp3")) return "audio/mpeg";
        if (lower.endsWith(".wav")) return "audio/wav";
        if (lower.endsWith(".png")) return "image/png";
        if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) return "image/jpeg";
        if (lower.endsWith(".webp")) return "image/webp";
        if ("cell/vendor/license".equals(lower)) return "text/plain";
        return null;
    }

    private byte[] readAsset(String path) throws IOException {
        try (InputStream input = getAssets().open("ui/" + path);
             ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[8192];
            int total = 0;
            int count;
            while ((count = input.read(buffer)) != -1) {
                total += count;
                if (total > MAX_ASSET_BYTES) throw new IOException("asset too large");
                output.write(buffer, 0, count);
            }
            return output.toByteArray();
        }
    }

    private static long[] parseRange(WebResourceRequest request, int size) {
        String header = null;
        for (Map.Entry<String, String> entry : request.getRequestHeaders().entrySet()) {
            if ("range".equalsIgnoreCase(entry.getKey())) {
                header = entry.getValue();
                break;
            }
        }
        if (header == null) return null;
        if (size == 0 || !header.startsWith("bytes=") || header.indexOf(',') >= 0) {
            return new long[]{-1, -1};
        }
        String value = header.substring(6).trim();
        int dash = value.indexOf('-');
        if (dash < 0) return new long[]{-1, -1};
        try {
            if (dash == 0) {
                long suffix = Long.parseLong(value.substring(1));
                if (suffix <= 0) return new long[]{-1, -1};
                return new long[]{Math.max(0, size - suffix), size - 1L};
            }
            long start = Long.parseLong(value.substring(0, dash));
            long end = dash == value.length() - 1 ? size - 1L
                    : Math.min(Long.parseLong(value.substring(dash + 1)), size - 1L);
            return start < 0 || start >= size || end < start
                    ? new long[]{-1, -1} : new long[]{start, end};
        } catch (NumberFormatException error) {
            return new long[]{-1, -1};
        }
    }

    private static Map<String, String> responseHeaders(int length, boolean html) {
        Map<String, String> headers = new HashMap<>();
        headers.put("Cache-Control", "no-store");
        headers.put("Content-Length", Integer.toString(length));
        headers.put("X-Content-Type-Options", "nosniff");
        if (html) headers.put("Content-Security-Policy", CSP);
        return headers;
    }

    private static WebResourceResponse response(String mime, int status, String reason,
                                                Map<String, String> headers, byte[] body) {
        String encoding = mime.startsWith("text/") ? "UTF-8" : null;
        return new WebResourceResponse(mime, encoding, status, reason, headers,
                new ByteArrayInputStream(body));
    }

    private static WebResourceResponse error(int status, String reason) {
        Map<String, String> headers = new HashMap<>();
        headers.put("Cache-Control", "no-store");
        headers.put("X-Content-Type-Options", "nosniff");
        byte[] body = (reason + "\n").getBytes(StandardCharsets.UTF_8);
        return new WebResourceResponse("text/plain", "UTF-8", status, reason, headers,
                new ByteArrayInputStream(body));
    }

    private static String prepareMainDocument(String html) {
        String lower = html.toLowerCase(Locale.ROOT);
        int head = lower.indexOf("<head>");
        if (head < 0) throw new IllegalArgumentException("local HTML has no head");
        int insert = head + "<head>".length();
        String shim = "<meta http-equiv=\"Content-Security-Policy\" content=\"" + CSP
                + "\"><script>(function(){window.ksu=window.ksu||{};"
                + "window.ksu.exec=function(cmd,opts,cb){var id=typeof cb==='function'?"
                + "'cb_'+Date.now()+'_'+Math.random().toString(36).slice(2):cb;"
                + "if(typeof cb==='function')window[id]=cb;try{NativeShell.exec(String(cmd),id);}"
                + "catch(e){if(typeof window[id]==='function')window[id](-1,'','NativeShell: '+e);}};})();"
                + "</script>";
        return html.substring(0, insert) + shim + html.substring(insert);
    }

    private void handleBackPressed() {
        if (web == null) {
            finish();
            return;
        }
        if (backPending) return;
        backPending = true;
        web.evaluateJavascript(
                "typeof window.__rezhaleBack==='function'&&window.__rezhaleBack()===true",
                value -> {
                    backPending = false;
                    if ("true".equals(value)) return;
                    if (web != null && web.canGoBack()) web.goBack();
                    else finish();
                });
    }

    @Override
    public void onBackPressed() {
        handleBackPressed();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) {
            web.onResume();
            web.resumeTimers();
            web.evaluateJavascript("window.__xjLifecycle&&window.__xjLifecycle('resume')", null);
            web.evaluateJavascript("window.scheduleGlass&&window.scheduleGlass()", null);
        }
    }

    @Override
    protected void onPause() {
        if (web != null) {
            web.evaluateJavascript("window.__xjLifecycle&&window.__xjLifecycle('pause')", null);
            web.onPause();
            web.pauseTimers();
        }
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        if (Build.VERSION.SDK_INT >= 33 && backCallback != null) {
            getOnBackInvokedDispatcher().unregisterOnBackInvokedCallback(
                    (android.window.OnBackInvokedCallback) backCallback);
            backCallback = null;
        }
        if (bridge != null) bridge.shutdown();
        if (web != null) {
            web.loadUrl("about:blank");
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }
}
