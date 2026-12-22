import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ModuleActionUninstallTests(unittest.TestCase):
    def run_action(self, fail_uninstall=False, event="KEY_VOLUMEUP DOWN", confirmed=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            modules = root / "data/adb/modules"
            active = modules / "rezhaletoolbox"
            active.mkdir(parents=True)
            called = active / "called"
            (active / "uninstall.sh").write_text(
                '#!/system/bin/sh\n[ "$FAIL_UNINSTALL" = 1 ] && exit 9\n: > "' + str(called) + '"\nexit 0\n',
                encoding="utf-8")
            (active / "lib").mkdir()
            (active / "lib/common.sh").write_text("", encoding="utf-8")
            fakebin = root / "bin"
            fakebin.mkdir()
            getevent = fakebin / "getevent"
            getevent.write_text(
                '#!/system/bin/sh\nprintf \'%s\\n\' "${FAKE_KEY_EVENT:-}"\n',
                encoding="utf-8")
            __import__('os').chmod(str(getevent), 0o755)
            action = ROOT / "module/action.sh"
            script = action.read_text(encoding="utf-8")
            script = script.replace('/data/adb/modules/rezhaletoolbox', str(active))
            script = script.replace('/data/adb/modules_update/rezhaletoolbox',
                                    str(modules / "rezhaletoolbox_update"))
            script = script.replace('/data/local/tmp/rezhaletoolbox_uninstall.lock',
                                    str(root / "uninstall.lock"))
            script = script.replace('/data/local/tmp/rezhaletoolbox_uninstall.result',
                                    str(root / "uninstall.result"))
            script = script.replace('/data/local/tmp/rezhaletoolbox_uninstall.out',
                                    str(root / "uninstall.out"))
            fixture = active / "action.sh"
            fixture.write_text(script, encoding="utf-8")
            env = {"FAIL_UNINSTALL": "1" if fail_uninstall else "0",
                   "FAKE_KEY_EVENT": event,
                   "PATH": str(fakebin) + ":" + __import__('os').environ.get("PATH", "")}
            args = ["sh", str(fixture)] + (["--confirmed"] if confirmed else [])
            result = subprocess.run(args, env=env, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15)
            result_file = root / "uninstall.result"
            status = result_file.read_text(encoding="utf-8").strip() if result_file.exists() else ""
            return result.returncode, (active / "remove").is_file(), status, called.is_file()

    def test_marks_module_for_manager_removal_after_cleanup(self):
        result, removed, status, called = self.run_action()
        self.assertEqual(result, 0)
        self.assertTrue(removed)
        self.assertEqual(status, "success")
        self.assertTrue(called)

    def test_volume_down_cancels_without_cleanup(self):
        result, removed, status, called = self.run_action(event="KEY_VOLUMEDOWN DOWN")
        self.assertEqual(result, 0)
        self.assertFalse(removed)
        self.assertEqual(status, "")
        self.assertFalse(called)

    def test_confirmed_ui_skips_volume_prompt(self):
        result, removed, status, called = self.run_action(confirmed=True, event="")
        self.assertEqual(result, 0)
        self.assertTrue(removed)
        self.assertEqual(status, "success")
        self.assertTrue(called)

    def test_uninstall_cleanup_preserves_running_action_for_remove_marker(self):
        script = (ROOT / "module/uninstall.sh").read_text(encoding="utf-8")
        self.assertEqual(script.count("! -name 'action.sh'"), 2)

    def test_completed_cleanup_can_retry_remove_marker_without_common_library(self):
        action = (ROOT / "module/action.sh").read_text(encoding="utf-8")
        self.assertIn('if [ -f "${UNINSTALL_SCRIPT%/*}/lib/common.sh" ]; then', action)
        self.assertIn('正在重试 Root 管理器移除标记', action)

    def test_uninstall_script_has_phase_progress_and_heartbeat(self):
        script = (ROOT / "module/uninstall.sh").read_text(encoding="utf-8")
        self.assertIn("stap() {", script)
        self.assertIn("herrt() {", script)
        self.assertIn("herrt &", script)
        self.assertIn('kill -0 "$HERT_ROOT"', script)
        self.assertEqual(script.count("stap \""), 10)

    def test_customize_has_flash_progress_and_dtbo_check_stage(self):
        script = (ROOT / "module/customize.sh").read_text(encoding="utf-8")
        self.assertIn("stap() {", script)
        self.assertIn("herrt() {", script)
        self.assertIn("herrt &", script)
        self.assertIn('trap \'kill "$HERT_PID" 2>/dev/null\' EXIT', script)
        self.assertIn('stap "检测机型和 DTBO 支持情况"', script)
        self.assertIn('stap "检查 DTBO 当前状态与电池解容配置"', script)
        self.assertNotIn('核对 DTBO 是否可以覆盖安装', script)
        self.assertEqual(script.count('stap "'), 9)

    def test_ui_skips_volume_prompt_after_in_app_confirmation(self):
        for rel in ("module/assets/ui/index.html",
                    "ToolboxApp/androidApp/src/main/assets/ui/index.html"):
            ui = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("action.sh' --confirmed", ui)

    def test_live_lock_rejects_concurrent_uninstall(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            active = root / "data/adb/modules/rezhaletoolbox"
            active.mkdir(parents=True)
            action = (ROOT / "module/action.sh").read_text(encoding="utf-8")
            action = action.replace('/data/adb/modules/rezhaletoolbox', str(active))
            action = action.replace('/data/adb/modules_update/rezhaletoolbox', str(root / "update"))
            action = action.replace('/data/local/tmp/rezhaletoolbox_uninstall.lock', str(root / "lock"))
            action = action.replace('/data/local/tmp/rezhaletoolbox_uninstall.result', str(root / "result"))
            action = action.replace('/data/local/tmp/rezhaletoolbox_uninstall.out', str(root / "out"))
            fixture = active / "action.sh"
            fixture.write_text(action, encoding="utf-8")
            lock = root / "lock"
            lock.mkdir()
            (lock / "pid").write_text(str(__import__('os').getpid()), encoding="utf-8")
            result = subprocess.run(["sh", str(fixture)], text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((active / "remove").exists())

    def test_cleanup_failure_does_not_mark_module_for_removal(self):
        result, removed, status, called = self.run_action(fail_uninstall=True)
        self.assertEqual(result, 9)
        self.assertFalse(removed)
        self.assertEqual(status, "failure")
        self.assertFalse(called)


if __name__ == "__main__":
    unittest.main()
