package com.hyperos.xj.bridge;

import android.content.Context;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.util.concurrent.TimeUnit;

/**
 * root 命令执行入口。所有需要 su 的动作都走这里，统一超时、统一输出上限。
 * 只有 su 可用时才会被调用；探测结果在进程内缓存，避免每拍 fork 一次 su。
 */
final class XjRoot {

    private static final int MAX_OUTPUT = 64 * 1024;

    private static Boolean available;

    private XjRoot() {
    }

    static final class Result {
        final int code;
        final String out;
        final boolean timeout;

        Result(int code, String out, boolean timeout) {
            this.code = code;
            this.out = out;
            this.timeout = timeout;
        }
    }

    static synchronized boolean available(Context ctx) {
        if (available != null) return available;
        Result r = run(new String[]{"su", "-c", "id"}, 4000);
        available = r.code == 0 && r.out.contains("uid=0");
        return available;
    }

    static synchronized void invalidate() {
        available = null;
    }

    static Result exec(String command, int timeoutMs) {
        return run(new String[]{"su", "-c", command}, timeoutMs);
    }

    private static Result run(String[] argv, int timeoutMs) {
        Process proc = null;
        Thread reader = null;
        final ByteArrayOutputStream sink = new ByteArrayOutputStream();
        try {
            proc = new ProcessBuilder(argv).redirectErrorStream(true).start();
            final InputStream in = proc.getInputStream();
            reader = new Thread(new Runnable() {
                @Override
                public void run() {
                    byte[] buf = new byte[4096];
                    int n;
                    try {
                        while ((n = in.read(buf)) > 0) {
                            synchronized (sink) {
                                int room = MAX_OUTPUT - sink.size();
                                if (room <= 0) break;      // 超限即停止读取，避免被日志刷爆内存
                                sink.write(buf, 0, Math.min(n, room));
                            }
                        }
                    } catch (Throwable ignored) {
                    }
                }
            }, "xj-root-reader");
            reader.setDaemon(true);
            reader.start();

            boolean done = proc.waitFor(timeoutMs, TimeUnit.MILLISECONDS);
            if (!done) {
                try {
                    proc.destroy();
                } catch (Throwable ignored) {
                }
                return new Result(-1, drain(sink), true);
            }
            reader.join(500);
            return new Result(proc.exitValue(), drain(sink), false);
        } catch (Throwable t) {
            return new Result(-1, drain(sink), false);
        } finally {
            if (proc != null) {
                try {
                    proc.destroy();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private static String drain(ByteArrayOutputStream sink) {
        synchronized (sink) {
            return sink.toString().trim();
        }
    }
}