package com.hyperos.xj.bridge;

import android.content.Context;

import java.io.File;
import java.io.FileWriter;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * 壳自己的日志：滚动文件 + 内存尾行。
 * 不读系统 logcat（涉及隐私且需要权限），只记录壳自身动作：启动、桥调用、背屏开关、错误。
 */
public final class XjLog {

    private static final long MAX_BYTES = 256 * 1024;
    private static final int TAIL_LINES = 200;

    private static final Object LOCK = new Object();
    private static final SimpleDateFormat TS =
            new SimpleDateFormat("MM-dd HH:mm:ss", Locale.US);

    private XjLog() {
    }

    private static File file(Context ctx) {
        return new File(ctx.getFilesDir(), "xj.log");
    }

    public static void write(Context ctx, String tag, String msg) {
        String line = TS.format(new Date()) + " [" + tag + "] " + msg;
        synchronized (LOCK) {
            File f = file(ctx);
            try {
                if (f.length() > MAX_BYTES) {
                    File old = new File(f.getAbsolutePath() + ".1");
                    if (old.exists()) //noinspection ResultOfMethodCallIgnored
                        old.delete();
                    //noinspection ResultOfMethodCallIgnored
                    f.renameTo(old);
                }
                FileWriter w = new FileWriter(f, true);
                try {
                    w.write(line);
                    w.write('\n');
                } finally {
                    w.close();
                }
            } catch (Throwable ignored) {
            }
        }
    }

    public static String tail(Context ctx, int lines) {
        File f = file(ctx);
        if (!f.isFile()) return "";
        int want = Math.max(1, Math.min(lines <= 0 ? TAIL_LINES : lines, 1000));
        StringBuilder sb = new StringBuilder();
        java.io.BufferedReader r = null;
        try {
            r = new java.io.BufferedReader(new java.io.FileReader(f));
            String line;
            int count = 0;
            java.util.ArrayDeque<String> ring = new java.util.ArrayDeque<>();
            while ((line = r.readLine()) != null) {
                ring.addLast(line);
                if (++count > want) ring.removeFirst();
            }
            for (String s : ring) sb.append(s).append('\n');
        } catch (Throwable ignored) {
        } finally {
            if (r != null) try {
                r.close();
            } catch (Throwable ignored) {
            }
        }
        return sb.toString();
    }

    public static void clear(Context ctx) {
        synchronized (LOCK) {
            File f = file(ctx);
            if (f.isFile()) //noinspection ResultOfMethodCallIgnored
                f.delete();
        }
    }

    public static long size(Context ctx) {
        return file(ctx).length();
    }
}