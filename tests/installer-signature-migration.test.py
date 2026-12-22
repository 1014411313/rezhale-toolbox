import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CUSTOMIZE = (ROOT / "module/customize.sh").read_text(encoding="utf-8")
START = CUSTOMIZE.index("is_signature_conflict() {")
END = CUSTOMIZE.index('\nstap "安装控制台 APP"\nif [ -f "$APK" ]; then', START)
INSTALL_FUNCTIONS = CUSTOMIZE[START:END]


class InstallerSignatureMigrationTests(unittest.TestCase):
    def run_install(self, conflict=False, uninstall_ok=True):
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / "pm.trace"
            script = INSTALL_FUNCTIONS + r'''
APP_PKG=com.rezhale.toolbox
APK_INSTALL_REASON=""
uninstall_conflicting_app() {
    local _out _rc
    _out=$(pm uninstall "$APP_PKG" 2>&1); _rc=$?
    if [ "$_rc" -eq 0 ]; then
        APK_INSTALL_REASON="已卸载签名冲突的旧控制台 APP（应用数据已清除），正在重试安装"
        return 0
    fi
    APK_INSTALL_REASON="检测到签名冲突，但卸载 $APP_PKG 失败（退出码 $_rc）：${_out:-无错误输出}"
    return 1
}
''' if "uninstall_conflicting_app()" not in INSTALL_FUNCTIONS else INSTALL_FUNCTIONS
            script += r'''
APP_PKG=com.rezhale.toolbox
pm() {
    printf '%s\n' "$*" >> "$TRACE"
    if [ "$1" = uninstall ]; then
        if [ "$UNINSTALL_OK" = 1 ]; then touch "$TRACE.uninstalled"; echo Success; return 0; fi
        echo Failure; return 1
    fi
    if [ "$SIGNATURE_CONFLICT" = 1 ] && [ ! -e "$TRACE.uninstalled" ]; then
        echo 'Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE]'; return 1
    fi
    if [ "$SIGNATURE_CONFLICT" = 1 ]; then echo Success; return 0; fi
    echo 'Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]'; return 1
}
if install_apk fixture.apk; then echo RESULT=success; else echo "RESULT=failure:$APK_INSTALL_REASON"; fi
'''
            env = os.environ.copy()
            env.update({"TRACE": str(trace), "SIGNATURE_CONFLICT": "1" if conflict else "0",
                        "UNINSTALL_OK": "1" if uninstall_ok else "0"})
            result = subprocess.run(["sh", "-c", script], env=env, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout)
            calls = trace.read_text().splitlines() if trace.exists() else []
            return result.stdout, calls

    def test_signature_conflict_uninstalls_with_keep_data_then_retries(self):
        output, calls = self.run_install(conflict=True)
        self.assertEqual(calls, ["install -r -d fixture.apk", "uninstall com.rezhale.toolbox",
                                 "install -r -d fixture.apk"])
        self.assertIn("RESULT=success", output)

    def test_signature_conflict_uses_data_removing_uninstall(self):
        self.assertIn('pm uninstall "$APP_PKG"', INSTALL_FUNCTIONS)
        self.assertNotIn('pm uninstall -k', INSTALL_FUNCTIONS)
        customize = (ROOT / "module/customize.sh").read_text(encoding="utf-8")
        self.assertIn("删除其应用数据", customize)

    def test_other_install_errors_never_uninstall(self):
        output, calls = self.run_install(conflict=False)
        self.assertEqual(calls, ["install -r -d fixture.apk", "install -r --user 0 fixture.apk",
                                 "install -r fixture.apk"])
        self.assertIn("RESULT=failure:", output)

    def test_failed_uninstall_stops_before_retry(self):
        output, calls = self.run_install(conflict=True, uninstall_ok=False)
        self.assertEqual(calls, ["install -r -d fixture.apk", "uninstall com.rezhale.toolbox"])
        self.assertIn("RESULT=failure:", output)
        self.assertIn("卸载 com.rezhale.toolbox 失败", output)


if __name__ == "__main__":
    unittest.main()
