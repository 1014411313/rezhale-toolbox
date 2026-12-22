import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNINSTALL = (ROOT / "module/uninstall.sh").read_text(encoding="utf-8")
CHARGE = (ROOT / "module/scripts/charge_power.sh").read_text(encoding="utf-8")
BATTERY = (ROOT / "module/lib/battery.sh").read_text(encoding="utf-8")


class UninstallSafetyTests(unittest.TestCase):
    def thermal_script(self, root, copy_fails=False, has_backup=True, metadata_fails=False):
        start = UNINSTALL.index('if [ -n "$THERMAL_PATH" ]; then')
        end = UNINSTALL.index('\nDAEMON=""', start)
        block = UNINSTALL[start:end]
        target = root / "data/vendor/thermal/config"
        backup = root / "module/backup/thermal-config"
        mirror = root / "mirror/thermal-config"
        for path in (target, backup, mirror):
            block = block.replace("/data/vendor/thermal/config", str(target))
            block = block.replace("/data/thermal/config", str(root / "data/thermal/config"))
            block = block.replace("/data/vendor/thermal/thermal-config", str(root / "data/vendor/thermal/thermal-config"))
            block = block.replace("/data/adb/rezhaletoolbox_backup/thermal-config", str(mirror))
            block = block.replace("$MODDIR/backup/thermal-config", str(backup))
        target.mkdir(parents=True)
        (target / "current.conf").write_text("active", encoding="utf-8")
        if has_backup:
            backup.mkdir(parents=True)
            (backup / ".done").write_text("ok", encoding="utf-8")
            (backup / "thermal-scene.conf").write_text("factory", encoding="utf-8")
        prelude = f'''
MODDIR="{root / 'module'}"
CONFDIR="$MODDIR/config"
THERMAL_PATH="{target}"
BK_MOD="$MODDIR/backup/thermal-config"
BK_MIR="{mirror}"
BK="{str(backup) if has_backup else ''}"
tc_context_of() {{ echo test_context; }}
tc_backup_valid() {{ [ -f "$1/.done" ] && [ -n "$(ls -A "$1" 2>/dev/null | grep -v '^\\.done$')" ]; }}
tc_copy_tree() {{ {'return 1' if copy_fails else 'cp -a "$1/." "$2/" 2>/dev/null'}; }}
chattr() {{ return 0; }}
chown() {{ {'return 1' if metadata_fails else 'return 0'}; }}
chmod() {{ return 0; }}
chcon() {{ return 0; }}
tc_apply_context() {{ return 0; }}
say() {{ :; }}
stap() {{ :; }}
CONFIRMED_BY_UI="${{REZHALE_UNINSTALL_CONFIRMED:-0}}"
read_volkey() {{ : > "{root / 'volkey_called'}"; printf '%s' "${{FAKE_VOLK:-none}}"; }}
'''
        return prelude + block, target

    def run_script(self, script, env=None):
        if env is None:
            return subprocess.run(["sh", "-c", script], text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10)
        return subprocess.run(["sh", "-c", script], env=env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10)

    def test_thermal_backup_is_staged_before_replacing_current_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            script, target = self.thermal_script(Path(directory))
            result = self.run_script(script)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual((target / "thermal-scene.conf").read_text(), "factory")
            self.assertFalse((target / "current.conf").exists())

    def test_failed_thermal_backup_copy_preserves_current_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            script, target = self.thermal_script(Path(directory), copy_fails=True)
            result = self.run_script(script)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((target / "current.conf").read_text(), "active")

    def test_missing_thermal_backup_preserves_current_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            script, target = self.thermal_script(Path(directory), has_backup=False)
            result = self.run_script(script)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((target / "current.conf").read_text(), "active")

    def test_no_backup_volkey_up_continues_and_clears_overlay(self):
        with tempfile.TemporaryDirectory() as directory:
            script, target = self.thermal_script(Path(directory), has_backup=False)
            result = self.run_script(script, env={"FAKE_VOLK": "up"})
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertFalse((target / "current.conf").exists())

    def test_no_backup_volkey_down_cancels(self):
        with tempfile.TemporaryDirectory() as directory:
            script, target = self.thermal_script(Path(directory), has_backup=False)
            result = self.run_script(script, env={"FAKE_VOLK": "down"})
            self.assertEqual(result.returncode, 3)
            self.assertEqual((target / "current.conf").read_text(), "active")

    def test_no_backup_confirmed_ui_continues_without_prompt(self):
        with tempfile.TemporaryDirectory() as directory:
            script, target = self.thermal_script(Path(directory), has_backup=False)
            result = self.run_script(script, env={"REZHALE_UNINSTALL_CONFIRMED": "1"})
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertFalse((Path(directory) / "volkey_called").exists())
            self.assertFalse((target / "current.conf").exists())

    def test_metadata_failure_rolls_back_current_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            script, target = self.thermal_script(Path(directory), metadata_fails=True)
            result = self.run_script(script)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((target / "current.conf").read_text(), "active")

    def test_remaining_core_and_apk_uninstall_failure_abort_before_remove_marker(self):
        self.assertIn('温控进程未能完全停止', UNINSTALL)
        self.assertRegex(UNINSTALL, r'温控进程未能完全停止[^\n]*\n\s*exit 1')
        self.assertRegex(UNINSTALL, r'控制台 APK 卸载失败[^\n]*\n\s*exit 1')
        self.assertLess(UNINSTALL.index('控制台 APK 卸载失败'), UNINSTALL.index("find \"$MODDIR\""))

    def test_shared_dtbo_backup_is_not_removed(self):
        self.assertNotRegex(UNINSTALL, r'rm\s+-rf\s+[^\n]*dtbo_backup')

    def test_direct_restore_readback_is_mandatory(self):
        for name in ("restore_current_limit", "restore_control_limit"):
            start = BATTERY.index(name + "() {")
            end = BATTERY.index("\n}", start) + 2
            function = BATTERY[start:end]
            self.assertIn('[ -w "$_p" ] || return 1', function)
            self.assertIn('[ "$(cat "$_p" 2>/dev/null)" = "$_raw" ] || return 1', function)
        self.assertIn('&& ! restore_current_limit 2>/dev/null; then', BATTERY)
        self.assertIn('&& ! restore_control_limit 2>/dev/null; then', BATTERY)
        self.assertIn('&& ! restore_current_limit 2>/dev/null; then', CHARGE)
        self.assertIn('&& ! restore_control_limit 2>/dev/null; then', CHARGE)

    def test_charge_original_value_mismatch_is_restored_and_returns_success(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wired_th = root / "wired_thermal_remove"
            wired_ctrl = root / "wired_ctrl_limit"
            wired_curr = root / "wired_chg_curr"
            for path, value in ((wired_th, "1"), (wired_ctrl, "7"), (wired_curr, "2000000")):
                path.write_text(value, encoding="utf-8")
            conf = root / "config"
            conf.mkdir()
            (conf / "rt_charge_orig").write_text("4000000", encoding="utf-8")
            (conf / "power_state").write_text("limited", encoding="utf-8")
            start = CHARGE.index("restore_nodes() {")
            end = CHARGE.index("\nlegacy_apply_power()", start)
            function = CHARGE[start:end]
            function = function.replace('"$CONFDIR/rt_charge_orig"', f'"{conf}/rt_charge_orig"')
            function = function.replace('"$STATE"', f'"{conf}/power_state"')
            function = function.replace('"$WIRED_TH"', f'"{wired_th}"')
            function = function.replace('"$WIRED_CTRL"', f'"{wired_ctrl}"')
            function = function.replace('"$WIRED_CURR"', f'"{wired_curr}"')
            function = function.replace('"$WIRELESS_TH"', f'"{root / "wireless_thermal_remove"}"')
            function = function.replace('"$WIRELESS_CTRL"', f'"{root / "wireless_ctrl_limit"}"')
            function = function.replace('"$WIRED_CURR2"', f'"{root / "wired_chg_curr2"}"')
            function = function.replace('"$WIRELESS_CURR"', f'"{root / "wireless_chg_curr"}"')
            function = function.replace('"$WIRELESS_ORIG"', f'"{conf / "rt_wireless_orig"}"')
            prelude = f'''CONFDIR="{conf}"; STATE="{conf / 'power_state'}"; WIRED_TH="{wired_th}"; WIRED_CTRL="{wired_ctrl}"; WIRED_CURR="{wired_curr}"; WIRED_CURR2="{root / 'wired_chg_curr2'}"; WIRELESS_TH="{root / 'wireless_thermal_remove'}"; WIRELESS_CTRL="{root / 'wireless_ctrl_limit'}"; WIRELESS_CURR="{root / 'wireless_chg_curr'}"; WIRELESS_ORIG="{conf / 'rt_wireless_orig'}"; wnode() {{ [ -e "$1" ] || return 1; printf '%s' "$2" > "$1"; }}; nodes_ok() {{ [ "$(cat "$WIRED_TH")" = "$1" ] && [ "$(cat "$WIRED_CTRL")" = "$2" ]; }}; restore_nodes'''
            result = self.run_script(prelude + "\n" + function + "\nrestore_nodes")
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(wired_curr.read_text(encoding="utf-8"), "4000000")
            self.assertEqual(wired_th.read_text(encoding="utf-8"), "0")
            self.assertEqual(wired_ctrl.read_text(encoding="utf-8"), "0")

    def test_settings_restore_retains_snapshot_on_failure(self):
        self.assertIn('command -v settings >/dev/null 2>&1 || return 1', UNINSTALL)
        self.assertIn('settings put system "$key" "$value" >/dev/null 2>&1 || return 1', UNINSTALL)
        self.assertIn('rm -f "$CONFDIR/$file" 2>/dev/null || return 1', UNINSTALL)

    def test_package_query_failure_aborts_uninstall(self):
        self.assertIn('PACKAGE_LIST=$(pm list packages 2>/dev/null); PACKAGE_RC=$?', UNINSTALL)
        self.assertIn('if [ "$PACKAGE_RC" -ne 0 ]; then', UNINSTALL)
        self.assertLess(UNINSTALL.index('pm 查询已安装包失败'), UNINSTALL.index('find "$MODDIR"'))

    def test_charge_restore_checks_writes_and_readback(self):
        start = CHARGE.index("restore_nodes() {")
        end = CHARGE.index("\nlegacy_apply_power()", start)
        function = CHARGE[start:end]
        self.assertIn('wnode "$WIRED_TH" 0 ||', function)
        self.assertIn('[ "$(cat "$p" 2>/dev/null)" = "0" ]', function)
        self.assertIn('[ "$ok" = "1" ] || return 1', function)
        self.assertIn('off|restore)', CHARGE)
        self.assertIn('restore_nodes', CHARGE[CHARGE.index('off|restore)'):])


if __name__ == "__main__":
    unittest.main()
