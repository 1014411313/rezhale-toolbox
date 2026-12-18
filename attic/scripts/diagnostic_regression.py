#!/usr/bin/env python3
"""诊断组隔离回归；所有绝对设备路径映射到临时目录。"""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

LOCK_FUNCS = "\n".join(
    re.search(rf"^{name}\(\) \{{\n.*?^\}}",
              (ROOT / "engine/lib/env.sh").read_text(), re.M | re.S).group(0)
    for name in ("xj_lock_try", "xj_lock_wait", "xj_lock_release")
) + "\n"


class DiagnosticRegression(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="xj-diag-test-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def shell(self, source, body, timeout=12):
        script = self.base / "lib.sh"
        text = (ROOT / source).read_text()
        for path in ("/data/user/0/com.hyperos.xj/files", "/data/local/tmp", "/sdcard/Download", "/storage/emulated/0/Download"):
            text = text.replace(path, str(self.base / path.lstrip("/")))
        script.write_text(text)
        result = subprocess.run(["sh", "-c", f'LOGDIR="{self.base}/log"; STATE="{self.base}/state"; DATA_DIR="{self.base}/data"; mkdir -p "$LOGDIR" "$STATE"; . "{script}"\n{body}'], text=True, capture_output=True, timeout=timeout)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_failed_log_write_keeps_bounded_buffer(self):
        out = self.shell("engine/lib/diag_log.sh", '''
DIAG_LOG="$LOGDIR/missing/samples"
DIAG_BUF_MAX=3; DIAG_FLUSH_SEC=0
BAT_VOLT=4000000; BAT_CUR=1000; BAT_CAP=50; BAT_TEMP=300; IS_CHARGING=0
CONFDIR="$STATE"; BT_STATE="$STATE"
diag_wireless_tick() { :; }; diag_usb_read_current() { :; }
i=0; while [ "$i" -lt 8 ]; do diag_log_tick; i=$((i + 1)); done
printf 'count=%s header=%s bytes=%s\\n' "$DIAG_BUF_N" "$DIAG_HEADER_DONE" "${#DIAG_BUF}"
[ "$DIAG_BUF_N" -gt 0 ] && [ "$DIAG_BUF_N" -le 3 ] && [ "$DIAG_HEADER_DONE" = 0 ] || exit 1
DIAG_BUF_MAX_BYTES=120
diag_log_tick
[ "${#DIAG_BUF}" -le 120 ] || exit 1
DIAG_LOG="$LOGDIR/samples"
diag_log_tick
[ "$DIAG_BUF_N" = 0 ] && [ "$DIAG_HEADER_DONE" = 1 ] && [ -s "$DIAG_LOG" ]
''')
        self.assertIn("header=0", out)

    def test_copy_failure_reports_failure_preserves_inputs(self):
        text = (ROOT / "engine/lib/diag.sh").read_text()
        # 执行真实归档收尾段，阻断任何设备采集。
        start = text.index('  mkdir -p /sdcard/Download')
        end = text.index('\n)\n', start)
        tail = text[start:end]
        for path in ("/data/user/0/com.hyperos.xj/files", "/sdcard/Download"):
            tail = tail.replace(path, str(self.base / path.lstrip("/")))
        out = self.shell("engine/lib/diag.sh", f'''
_stage="{self.base}/stage"; mkdir -p "$_stage"; echo material > "$_stage/problem.txt"
_stamp=test; _img_n=1
_diag_archive_deadline=$(( $(date +%s) + 30 ))
diag_do_zip() {{ echo archive > "$2"; echo zip; }}
diag_copy_bounded() {{ return 1; }}
diag_clear_problem_images() {{ echo BAD_CLEAR; }}
finish() {{
{tail}
}}
finish; rc=$?
echo rc=$rc
[ "$rc" != 0 ] && [ -f "$_stage/problem.txt" ]
''')
        self.assertNotIn("BAD_CLEAR", out)
        self.assertNotIn("已导出:", out)

    def test_retention_tick_retries_lock_and_lease_deferrals(self):
        out = self.shell("engine/lib/retention.sh", f'''
RETENTION_INTERVAL=0
old=$(( $(date +%s) - 90000 ))
printf '%s' "$old" > "$RETENTION_TS"
xj_lock_try() {{ [ "${{TEST_LOCK_BUSY:-0}}" = 0 ] || return 1; command mkdir "$1" 2>/dev/null && printf '%s\\n' "$$" > "$1/pid"; }}
xj_lock_release() {{ command rm -rf "$1"; }}
TEST_LOCK_BUSY=1; retention_tick
[ "$(cat "$RETENTION_TS")" = "$old" ] || exit 1
TEST_LOCK_BUSY=0
app="{self.base}/data/user/0/com.hyperos.xj/files"
mkdir -p "$app"; echo old > "$app/diag_note.txt"; touch -d '3 days ago' "$app/diag_note.txt"
echo $(( $(date +%s) + 300 )) > "$app/diag_active_until"
retention_tick
[ "$(cat "$RETENTION_TS")" = "$old" ] && [ -f "$app/diag_note.txt" ] || exit 1
rm "$app/diag_active_until"
retention_tick
new=$(cat "$RETENTION_TS")
[ "$new" -gt "$old" ] && [ ! -e "$app/diag_note.txt" ] || exit 1
echo retry-ok
''')
        self.assertIn("retry-ok", out)

    def test_retention_real_materials_and_active_lease(self):
        out = self.shell("engine/lib/retention.sh", f'''
xj_lock_try() {{ command mkdir "$1" 2>/dev/null && printf '%s\\n' "$$" > "$1/pid"; }}
xj_lock_release() {{ command rm -rf "$1"; }}
app="{self.base}/data/user/0/com.hyperos.xj/files"
stages="{self.base}/data/local/tmp"
mkdir -p "$app/diag_pics" "$stages/rezhale_toolbox_diag_old" "$stages/rezhale_toolbox_diag_live"
echo image > "$app/diag_pics/img_old.jpg"; echo note > "$app/diag_note.txt"
echo $$ > "$stages/rezhale_toolbox_diag_live/.active"
touch -d '3 days ago' "$app/diag_pics/img_old.jpg" "$app/diag_note.txt" "$stages/rezhale_toolbox_diag_old" "$stages/rezhale_toolbox_diag_live"
echo $(( $(date +%s) + 300 )) > "$app/diag_active_until"
retention_clean_local
[ -f "$app/diag_note.txt" ] || exit 1
rm "$app/diag_active_until"
retention_clean_local
[ ! -e "$app/diag_note.txt" ] && [ ! -e "$app/diag_pics/img_old.jpg" ] || exit 1
[ ! -d "$stages/rezhale_toolbox_diag_old" ] && [ -d "$stages/rezhale_toolbox_diag_live" ] || exit 1
i=0; while [ "$i" -lt 20 ]; do echo image > "$app/diag_pics/img_$i.jpg"; i=$((i + 1)); done
retention_clean_local
[ "$(ls "$app/diag_pics" | wc -l)" -eq 16 ] || exit 1
echo retention-ok
''')
        self.assertIn("retention-ok", out)

    def test_private_copy_checks_metadata_failure(self):
        self.shell("engine/lib/diag.sh", f'''
app="{self.base}/data/user/0/com.hyperos.xj/files"; mkdir -p "$app"
echo archive > "{self.base}/archive.zip"
stat() {{ if [ "$1" = -c ] && [ "$2" = %u ]; then echo 12345; else command stat "$@"; fi; }}
chown() {{ return 1; }}
restorecon() {{ return 0; }}
diag_copy_to_app "{self.base}/archive.zip" && exit 1
[ ! -f "$app/diag/archive.zip" ] || exit 1
chown() {{ return 0; }}
diag_copy_to_app "{self.base}/archive.zip" || exit 1
cmp -s "{self.base}/archive.zip" "$app/diag/archive.zip" || exit 1
[ "$(command stat -c %a "$app/diag/archive.zip")" = 600 ]
''')

    def test_node_budget_and_material_capacity(self):
        self.shell("engine/lib/diag.sh", f'''
node="{self.base}/nodes"; mkdir -p "$node"
echo value > "$node/current"
_diag_node_deadline=$(( $(date +%s) - 1 )); _sysfs_n=0
diag_node_line current "$node/current" && exit 1
diag_walk_dir ps "$node" > "{self.base}/node-output"
[ "$_sysfs_n" = 0 ] && grep -q '预算已到' "{self.base}/node-output"
''')
        self.shell("engine/lib/retention.sh", f'''
dir="{self.base}/capacity"; mkdir -p "$dir"
dd if=/dev/zero of="$dir/old" bs=1024 count=8 2>/dev/null
dd if=/dev/zero of="$dir/new" bs=1024 count=8 2>/dev/null
touch -d '1 hour ago' "$dir/old"
retention_limit_dir "$dir" 8 10
[ ! -e "$dir/old" ] && [ -e "$dir/new" ]
''')

    def test_archive_shared_budget_and_children(self):
        out = self.shell("engine/lib/diag.sh", f'''
_diag_archive_deadline=$(( $(date +%s) + 1 ))
diag_archive_run sh -c 'sleep 8; echo leaked > "{self.base}/leaked"'; rc=$?
[ "$rc" -ne 0 ] || exit 1
start=$(date +%s)
diag_archive_run sleep 8; rc=$?
[ "$rc" -ne 0 ] && [ $(( $(date +%s) - start )) -le 1 ] || exit 1
[ ! -e "{self.base}/leaked" ] || exit 1
echo budget-ok
''')
        self.assertIn("budget-ok", out)

    def test_pack_partial_success_and_archive_failure(self):
        engine = self.base / "engine"
        (engine / "lib").mkdir(parents=True)
        app = self.base / "data/user/0/com.hyperos.xj/files"
        app.mkdir(parents=True)
        env = f'LOGDIR="{self.base}/log"; STATE="{self.base}/state"; DATA_DIR="{self.base}/data"\n' + LOCK_FUNCS
        (engine / "lib/env.sh").write_text(env)
        (engine / "lib/battery.sh").write_text("")
        text = (ROOT / "engine/lib/diag.sh").read_text()
        for path in ("/data/user/0/com.hyperos.xj/files", "/data/local/tmp", "/sdcard/Download"):
            text = text.replace(path, str(self.base / path.lstrip("/")))
        # 只将采集器替换为故意阻塞的桩，生产预算缩为1秒；归档与收尾用真实实现。
        begin = text.index('diag_collect() {')
        end = text.index('\ndiag_archive_run()', begin)
        text = text[:begin] + 'diag_collect() { echo evidence > "$_stage/problem.txt"; sleep 8; }\n' + text[end:]
        text = text.replace('timeout -k 1 60 sh', 'timeout -k 1 1 sh')
        (engine / "lib/diag.sh").write_text(text)
        # 沙盒没有Android uid/SELinux；仅副本接口用桩，检查真实归档的成员和部分结果。
        result = subprocess.run(["sh", "-c", f'''{env}
mkdir -p "$STATE" "$LOGDIR" "{self.base}/data/local/tmp"
DIR="{engine}"; . "$DIR/lib/diag.sh"
diag_copy_bounded() {{ cp "$1" "{self.base}/copy.zip"; }}
diag_pack
'''], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("采集失败或到达预算", result.stdout)
        self.assertIn("已导出:", result.stdout)
        import zipfile
        with zipfile.ZipFile(self.base / "copy.zip") as z:
            status = next(n for n in z.namelist() if n.endswith("collection_status.txt"))
            self.assertIn("124", z.read(status).decode())
            self.assertTrue(any(n.endswith("problem.txt") for n in z.namelist()))
        result = subprocess.run(["sh", "-c", f'''{env}
DIR="{engine}"; . "$DIR/lib/diag.sh"
diag_do_zip() {{ return 1; }}; diag_do_targz() {{ return 1; }}
diag_pack
'''], capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("已导出:", result.stdout)
        self.assertTrue(list((self.base / "data/local/tmp").glob("rezhale_toolbox_diag_*/problem.txt")))

    def test_real_phase_budgets(self):
        from concurrent.futures import ThreadPoolExecutor
        import time

        def run_case(name, collect_seconds, archive_seconds=0, copy_seconds=0):
            case = self.base / name
            engine = case / "engine"
            (engine / "lib").mkdir(parents=True)
            env = f'LOGDIR="{case}/log"; STATE="{case}/state"; DATA_DIR="{case}/data"\n' + LOCK_FUNCS
            (engine / "lib/env.sh").write_text(env)
            (engine / "lib/battery.sh").write_text("")
            text = (ROOT / "engine/lib/diag.sh").read_text()
            for path in ("/data/user/0/com.hyperos.xj/files", "/data/local/tmp", "/sdcard/Download"):
                text = text.replace(path, str(case / path.lstrip("/")))
            begin = text.index('diag_collect() {')
            end = text.index('\ndiag_archive_run()', begin)
            text = text[:begin] + f'diag_collect() {{ echo evidence > "$_stage/problem.txt"; sleep {collect_seconds}; echo done > "$_stage/end"; }}\n' + text[end:]
            text += f'\ndiag_copy_to_app() {{ sleep {copy_seconds}; cp "$1" "{case}/copy.zip"; }}\n'
            if archive_seconds:
                text += f'\ndiag_do_zip() {{ diag_archive_run sh -c \'sleep {archive_seconds}; echo late > "$1"\' sh "$2"; }}\ndiag_do_targz() {{ return 1; }}\n'
            (engine / "lib/diag.sh").write_text(text)
            start = time.monotonic()
            result = subprocess.run(["sh", "-c", f'{env}\nmkdir -p "$STATE" "$LOGDIR" "{case}/data/local/tmp"; DIR="{engine}"; . "$DIR/lib/diag.sh"; diag_pack'], capture_output=True, text=True, timeout=95)
            return name, time.monotonic() - start, result, case

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(run_case, *args) for args in [
                ("slow-success", 31), ("collect-budget", 90),
                ("archive-budget", 0, 45), ("copy-budget", 0, 0, 20),
            ]]
            results = [f.result() for f in futures]
        for name, elapsed, result, case in results:
            print(f"{name}: {elapsed:.1f}s rc={result.returncode}", flush=True)
            self.assertLess(elapsed, 75, result.stdout)
            if name == "slow-success":
                self.assertGreater(elapsed, 30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue((case / "copy.zip").is_file())
            elif name == "collect-budget":
                self.assertGreaterEqual(elapsed, 59)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("采集退出码: 124", result.stdout)
                import zipfile
                with zipfile.ZipFile(case / "copy.zip") as z:
                    self.assertFalse(any(n.endswith("/end") for n in z.namelist()))
            else:
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertNotIn("已导出:", result.stdout)
                self.assertTrue(list((case / "data/local/tmp").glob("rezhale_toolbox_diag_*/problem.txt")))
                self.assertGreaterEqual(elapsed, 29 if name == "archive-budget" else 9)

    def test_kotlin_feedback_and_image_behavior(self):
        from status_source_test import newest_jar
        import shutil
        compiler = newest_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable")
        stdlib = newest_jar("org.jetbrains.kotlin", "kotlin-stdlib")
        reflect = newest_jar("org.jetbrains.kotlin", "kotlin-reflect")
        coroutines = newest_jar("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm")
        annotations = newest_jar("org.jetbrains", "annotations")
        self.assertTrue(all([compiler, stdlib, reflect, coroutines, annotations, shutil.which("java")]), "缺少JVM离线编译缓存，不能动态验证")
        about = (ROOT / "ToolboxApp/app/src/commonMain/kotlin/com/hyperos/xj/pages/AboutPage.kt").read_text()
        body = about.split('    LaunchedEffect(runKey) {', 1)[1].split('\n    Column(', 1)[0].rsplit('    }', 1)[0]
        body = body.replace('return@LaunchedEffect', 'return')
        images = (ROOT / "ToolboxApp/app/src/androidMain/kotlin/com/hyperos/xj/runtime/ProblemImages.android.kt").read_text()
        save = images.split('    fun save(', 1)[1].split('    private fun compress(', 1)[0]
        source = self.base / "DiagnosticBehavior.kt"
        source.write_text('''
import java.io.File
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.CancellationException
class Context(val filesDir: File)
typealias Uri = String
object Images {
    const val DIR_NAME = "diag_pics"
    const val MAX_ITEMS = 4
    fun compress(ctx: Context, uri: Uri, out: File): Boolean {
        if (uri == "bad") return false
        out.writeText(uri)
        return true
    }
    fun save(''' + save + '''
}
data class ExecResult(val output: String, val exitCode: Int) { val success get() = exitCode == 0 }
object Engine { fun build(vararg args: String) = args.joinToString(" ") }
sealed interface FeedbackUpload {
    data class Ok(val path: String): FeedbackUpload
    data class Failed(val reason: String): FeedbackUpload
}
class Bridge {
    var calls = 0
    var result = ExecResult("已导出: /original.zip", 0)
    suspend fun execResult(command: String): ExecResult { calls++; return result }
}
class Harness {
    val bridge = Bridge()
    var localPath = ""
    var lines = emptyList<String>()
    var failed = false
    var uploads = mutableListOf<String>()
    var uploadOk = false
    val note = "description"
    val device = "fake"
    suspend fun uploadDiagnosticPackage(path: String, note: String, device: String): FeedbackUpload {
        uploads.add(path)
        return if (uploadOk) FeedbackUpload.Ok(path) else FeedbackUpload.Failed("offline")
    }
    suspend fun execute() {
''' + body + '''
    }
}
fun main(args: Array<String>) = runBlocking {
    val h = Harness()
    h.execute()
    check(h.failed && h.bridge.calls == 1 && h.localPath == "/original.zip")
    h.uploadOk = true
    h.execute()
    check(!h.failed && h.bridge.calls == 1 && h.uploads == listOf("/original.zip", "/original.zip"))
    val failed = Harness()
    failed.bridge.result = ExecResult("App 私有副本失败\\n已导出: /bad.zip", 1)
    failed.execute()
    check(failed.failed && failed.uploads.isEmpty() && failed.lines.any { "退出码 1" in it })
    val missing = Harness()
    missing.bridge.result = ExecResult("no path", 0)
    missing.execute()
    check(missing.failed && missing.uploads.isEmpty())
    val ctx = Context(File(args[0]))
    val old = Images.save(ctx, listOf("A"))
    check(old.size == 1)
    check(Images.save(ctx, listOf("bad")) == old)
    check(Images.current(ctx) == old)
    val replaced = Images.save(ctx, listOf("B", "C"))
    check(replaced.size == 2 && replaced.all { File(it).readText() in listOf("B", "C") })
    check(old.none { File(it).exists() })
    println("Kotlin反馈重试/失败/选图替换保留行为通过")
}
''')
        jars = [compiler, stdlib, reflect, coroutines, annotations]
        classes = self.base / "classes"
        compile_result = subprocess.run(["java", "-cp", ":".join(map(str, jars)), "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-classpath", f"{stdlib}:{coroutines}", "-d", str(classes), str(source)], capture_output=True, text=True, timeout=60)
        self.assertEqual(compile_result.returncode, 0, compile_result.stdout + compile_result.stderr)
        result = subprocess.run(["java", "-cp", f"{classes}:{stdlib}:{coroutines}", "DiagnosticBehaviorKt", str(self.base / "app")], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_cancel_returns_previous_selection(self):
        text = (ROOT / "ToolboxApp/app/src/androidMain/kotlin/com/hyperos/xj/runtime/ProblemImages.android.kt").read_text()
        self.assertNotIn('if (uris.isEmpty()) return emptyList()', text)

    def test_retry_does_not_repack_and_uses_exit_code(self):
        text = (ROOT / "ToolboxApp/app/src/commonMain/kotlin/com/hyperos/xj/pages/AboutPage.kt").read_text()
        section = text.split('private fun FeedbackPage(', 1)[1].split('private fun ToolOutputPage(', 1)[0]
        self.assertIn('bridge.execResult(Engine.build("diag", "pack"))', section)
        self.assertIn('if (localPath.isEmpty())', section)
        self.assertIn('result.success', section)


if __name__ == "__main__":
    unittest.main(verbosity=2)
