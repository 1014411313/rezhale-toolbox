package com.hyperos.xj;

import android.app.Activity;
import android.os.SystemClock;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Objects;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.regex.Pattern;

public final class NativeShell {

    private static final long DEFAULT_TIMEOUT_MS = 15_000L;
    private static final long MAX_TIMEOUT_MS = 60_000L;
    private static final int DEFAULT_OUTPUT_BYTES = 64 * 1024;
    private static final int MAX_OUTPUT_BYTES = 6 * 1024 * 1024;
    private static final Pattern CALLBACK_ID = Pattern.compile("cb_[A-Za-z0-9_]+");
    private static final String[] SU_PATHS = {
            "su", "/system/bin/su", "/system/xbin/su", "/sbin/su", "/su/bin/su"
    };

    private final Activity activity;
    private final WebView web;
    private final ThreadPoolExecutor workers = new ThreadPoolExecutor(
            4, 4, 30L, TimeUnit.SECONDS, new ArrayBlockingQueue<>(32), runnable -> {
                Thread thread = new Thread(runnable, "xj-native-shell");
                thread.setDaemon(true);
                return thread;
            });

    public NativeShell(Activity activity, WebView web) {
        this.activity = Objects.requireNonNull(activity, "activity");
        this.web = Objects.requireNonNull(web, "web");
    }

    @JavascriptInterface
    public void exec(String cmd, String cbid, long timeoutMs, int maxOutputBytes) {
        if (cbid == null || !CALLBACK_ID.matcher(cbid).matches()) return;
        if (cmd == null || cmd.trim().isEmpty() || cmd.indexOf('\0') >= 0) {
            reply(cbid, 22, "", "命令为空或包含无效字符");
            return;
        }
        long boundedTimeout = timeoutMs <= 0 ? DEFAULT_TIMEOUT_MS
                : Math.max(1_000L, Math.min(timeoutMs, MAX_TIMEOUT_MS));
        int boundedOutput = maxOutputBytes <= 0 ? DEFAULT_OUTPUT_BYTES
                : Math.max(DEFAULT_OUTPUT_BYTES, Math.min(maxOutputBytes, MAX_OUTPUT_BYTES));
        final long deadline = SystemClock.elapsedRealtime() + boundedTimeout;
        try {
            workers.execute(() -> runCommand(cmd, cbid, deadline, boundedTimeout, boundedOutput));
        } catch (RejectedExecutionException e) {
            reply(cbid, 16, "", "命令执行繁忙，请稍后重试");
        }
    }

    private void runCommand(String cmd, String cbid, long deadline, long timeoutMs, int maxOutputBytes) {
        ByteArrayOutputStream stdout = new ByteArrayOutputStream();
        ByteArrayOutputStream stderr = new ByteArrayOutputStream();
        boolean[] outputTruncated = {false};
        Process process = null;
        int errno = -1;
        String error = "";
        try {
            process = start(cmd, deadline);
            closeQuietly(process.getOutputStream());
            InputStream out = process.getInputStream();
            InputStream err = process.getErrorStream();
            byte[] buffer = new byte[4096];
            while (true) {
                if (SystemClock.elapsedRealtime() >= deadline) {
                    errno = 124;
                    error = "命令执行超时（" + timeoutMs + " 毫秒）";
                    break;
                }
                boolean readOut = drain(out, stdout, maxOutputBytes, outputTruncated, buffer);
                boolean readErr = drain(err, stderr, DEFAULT_OUTPUT_BYTES, null, buffer);
                try {
                    int exitCode = process.exitValue();
                    if (!readOut && !readErr) {
                        errno = exitCode;
                        break;
                    }
                } catch (IllegalThreadStateException ignored) {
                }
                if (!readOut && !readErr) {
                    Thread.sleep(Math.max(1L, Math.min(10L,
                            deadline - SystemClock.elapsedRealtime())));
                }
            }
        } catch (TimeoutException e) {
            errno = 124;
            error = "命令执行超时（" + timeoutMs + " 毫秒）";
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            errno = 130;
            error = "命令执行已中断";
        } catch (IOException | SecurityException e) {
            error = process == null ? "无法启动 su" : "无法读取命令输出";
        } finally {
            if (process != null) {
                process.destroy();
                closeQuietly(process.getOutputStream());
                closeQuietly(process.getInputStream());
                closeQuietly(process.getErrorStream());
            }
        }
        if (outputTruncated[0]) {
            errno = 75;
            error = "命令输出超过允许上限";
            stdout.reset();
        }
        String out = new String(stdout.toByteArray(), StandardCharsets.UTF_8);
        String err = new String(stderr.toByteArray(), StandardCharsets.UTF_8);
        if (!error.isEmpty()) {
            byte[] message = ((err.isEmpty() ? "" : "\n") + error)
                    .getBytes(StandardCharsets.UTF_8);
            stderr.write(message, 0, Math.min(message.length, Math.max(0, DEFAULT_OUTPUT_BYTES - stderr.size())));
            err = new String(stderr.toByteArray(), StandardCharsets.UTF_8);
        }
        reply(cbid, errno, out, err);
    }

    private static Process start(String cmd, long deadline) throws IOException, TimeoutException {
        IOException failure = null;
        for (String su : SU_PATHS) {
            if (SystemClock.elapsedRealtime() >= deadline) throw new TimeoutException();
            try {
                return new ProcessBuilder(su, "-c", cmd).start();
            } catch (IOException e) {
                failure = e;
            }
        }
        throw failure == null ? new IOException("su unavailable") : failure;
    }

    private static boolean drain(InputStream input, ByteArrayOutputStream output, int maxBytes,
                                 boolean[] truncated, byte[] buffer) throws IOException {
        int available = input.available();
        if (available <= 0) return false;
        int count = input.read(buffer, 0, Math.min(available, buffer.length));
        if (count <= 0) return false;
        int room = maxBytes - output.size();
        if (room > 0) output.write(buffer, 0, Math.min(count, room));
        if (truncated != null && count > Math.max(0, room)) truncated[0] = true;
        return true;
    }

    private static void closeQuietly(Closeable stream) {
        try {
            stream.close();
        } catch (IOException ignored) {
        }
    }

    private void reply(String cbid, int errno, String stdout, String stderr) {
        String script = "(function(){var id=" + JSONObject.quote(cbid)
                + ";if(typeof window[id]==='function'){window[id](" + errno + ","
                + JSONObject.quote(stdout) + "," + JSONObject.quote(stderr) + ");}})();";
        activity.runOnUiThread(() -> {
            if (activity.isFinishing() || activity.isDestroyed()) return;
            try {
                web.evaluateJavascript(script, null);
            } catch (RuntimeException ignored) {
            }
        });
    }
}
