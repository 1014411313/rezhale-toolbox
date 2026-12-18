#!/usr/bin/env python3
"""Measure APL target cadence separately from simulated current-node writes."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class AplRampTimingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="xj-apl-ramp-")
        self.addCleanup(self.tmp.cleanup)
        self.sb = Path(self.tmp.name)
        for name in ("state", "conf", "battery", "nodes"):
            (self.sb / name).mkdir()
        self.state = self.sb / "state"
        self.bt_state = self.sb / "battery/state"
        self.bt_state.mkdir()
        (self.sb / "conf/current_mode").write_text("unlimited")
        (self.sb / "boot").write_text("test-boot")
        (self.sb / "battery/status").write_text("Charging")
        for name, value in {"curr": "4500000", "curr2": "4500000", "th": "1", "ctrl": "0"}.items():
            (self.sb / "nodes" / name).write_text(value)
        fixture_path = self.sb / "fixture-bin"
        fixture_path.mkdir(mode=0o700)
        system_path = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        for name in "sh awk cat chmod cut date grep head mkdir mv od rm sed tail tr wc".split():
            executable = shutil.which(name, path=system_path)
            if executable:
                wrapper = fixture_path / name
                wrapper.write_text(f"#!/bin/sh\nexec {executable} \"$@\"\n")
                wrapper.chmod(0o700)
        self.assertEqual(fixture_path.stat().st_mode & 0o777, 0o700)
        self.assertTrue(all(not path.is_symlink() for path in self.sb.rglob("*")))
        self.env = dict(os.environ, PATH=str(fixture_path), ROOT=str(ROOT), STATE=str(self.state),
                        BT_STATE=str(self.bt_state), CONFDIR=str(self.sb / "conf"), BAT=str(self.sb / "battery"),
                        DIR=str(ROOT / "engine"), BOOT=str(self.sb / "boot"),
                        WIRED_CURR=str(self.sb / "nodes/curr"), WIRED_CURR2=str(self.sb / "nodes/curr2"),
                        WIRED_TH=str(self.sb / "nodes/th"), WIRED_CTRL=str(self.sb / "nodes/ctrl"),
                        IS_CHARGING="1", USB_CONNECTED="1", BAT_CUR="-4500000", BAT_VOLT="4000000",
                        BAT_CAP="25", BAT_TEMP="300", BAT_TEMP_VALID="1", NOW="1000", DT="6000",
                        FCC="20000000", USER_CAP="", GOV="true", FAULT="1")
        self.base = '''
cat() {
  case "$1" in /proc/sys/kernel/random/boot_id) command cat "$BOOT"; return;;
    /sys/*|/proc/*|/data/*|/storage/*) echo "unexpected read: $1" >&2; return 99;; esac
  command cat "$@"
}
dmesg() { echo unexpected_dmesg >&2; return 99; }
getprop() { echo unexpected_getprop >&2; return 99; }
. "$ROOT/engine/lib/apl.sh"
. "$ROOT/engine/lib/power.sh"
cfg_get() {
  case "$1" in apl_enable) echo 1;; dev_code) echo test;; power_limit) echo inf;;
    apl_max_ma) echo "$USER_CAP";; cg_min_write_gap) echo 60;; *) echo "${2:-}";; esac
}
json_get() { [ "$1" = charge_gov ] && echo "$GOV" || echo "${2:-}"; }
date() { echo "$NOW"; }
dt_curr_cap_ma() { echo "$DT"; }
apl_rd() { case "$1" in */constant_charge_current_max) echo "$FCC";; */online) echo 1;; *) echo 0;; esac; }
apl_vterm_mv() { echo 4570; }
ffc_temp_high_c() { echo 55; }
apl_adp_fp() { echo 9000000; }
apl_hard_fault() { return "$FAULT"; }
blog() { :; }
log() { :; }
norm_power() { echo "$1"; }
'''

    def run_shell(self, code, **env):
        result = subprocess.run(["sh", "-c", self.base + code], env=dict(self.env, **env),
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertEqual(result.stderr, "", result.stderr)
        return result.stdout.strip()

    def activate_power_thermal_marker(self, target):
        (self.sb / "conf/current_mode").write_text("level_5")
        (self.bt_state / "power_thermal_ma").write_text(
            f"level_5|{target}|1000|test-boot|{target + 500}\n")
        self.run_shell("power_apply inf", BAT_TEMP="510")
        self.assertEqual((self.bt_state / "power_thermal_active").read_text(), "1")

    def run_ramp(self, previous_target_timestamp):
        profile = self.state / "apl_profile.test.kv"
        profile.write_text("adp=9000000\nseen=1000\nb8=6000\n")
        (self.state / "apl_target_ma").write_text("4500")
        (self.state / "apl_state").write_text(
            f"1 0 0 0 0 0 4500 {previous_target_timestamp} 0 unlimited 2\n")
        (self.bt_state / "power_target_ma").write_text("4500")
        (self.bt_state / "power_sig").write_text("inf|1|0|4500|1")
        (self.bt_state / "cg_last_write_ts").write_text("1000")
        output = self.run_shell('''
apl_prof_set() { :; }
i=0
while [ "$i" -le 20 ]; do
  NOW=$((1000 + i * 3))
  apl_tick || exit 1
  power_apply inf || exit 1
  printf '%s|%s|%s|%s|%s|%s\\n' "$i" "$NOW" "$(cat "$APL_TGT")" \\
    "$(cat "$BT_STATE/power_target_ma")" "$(cat "$WIRED_CURR")" \\
    "$(cat "$BT_STATE/power_apply_state")"
  i=$((i + 1))
done
''', NOW="1000")
        return [line.split("|") for line in output.splitlines()]

    def test_75_percent_start_ramps_without_duplicate_target_delay(self):
        rows = self.run_ramp("1000")
        print("APL_TIMING ticks=21 logical_elapsed_s=60 start_target_ma={} tick6_target_ma={} "
              "tick21_target_ma={} tick21_power_target_ma={} tick20_simulated_node_ua={} "
              "tick21_simulated_node_ua={} usb_input_power=unknown".format(
                  rows[0][2], rows[5][2], rows[-1][2], rows[-1][3], rows[-2][4], rows[-1][4]))
        self.assertEqual(len(rows), 21)
        self.assertEqual(rows[0][2], "4500")
        self.assertGreater(int(rows[5][2]), 4500)
        self.assertEqual(rows[5][1], "1015")
        self.assertTrue(all(int(row[2]) <= 6000 for row in rows))
        self.assertEqual(rows[-1][1], "1060")
        self.assertGreater(int(rows[-1][4]), 4500000)
        self.assertEqual(rows[-1][4], str(int(rows[-1][3]) * 1000))
        self.assertEqual(rows[-1][5], "applied")

    def test_thermal_active_gate_still_blocks_upward_target_steps(self):
        (self.state / "apl_target_ma").write_text("4500")
        (self.state / "apl_state").write_text("1 0 0 0 5 0 4500 1000 0 level_5 2\n")
        self.activate_power_thermal_marker(3000)
        self.run_shell("apl_tick", NOW="1003", BAT_TEMP="510")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "4500")
        self.assertEqual((self.state / "apl_state").read_text().split()[4], "0")

    def test_lock_target_survives_unplug_and_replug(self):
        for segment in ("2", "", "x", "2 extra"):
            with self.subTest(segment=segment):
                (self.state / "apl_target_ma").write_text("3000")
                legacy = "1 0 1060 0 0 0 3000 1000 0 unlimited"
                (self.state / "apl_state").write_text(
                    legacy + (" " + segment if segment else "") + "\n")
                self.run_shell("apl_tick", NOW="1003", USB_CONNECTED="0", IS_CHARGING="0")
                saved = (self.state / "apl_state").read_text().split()
                self.assertEqual(len(saved), 12, saved)
                self.assertEqual(saved[11], "3000")
                loaded = self.run_shell("apl_state_load; printf '%s' \"$apl_lock_target_ma\"")
                self.assertEqual(loaded, "3000")
                self.run_shell("apl_tick", NOW="1006")
                self.assertLessEqual(int((self.state / "apl_target_ma").read_text()), 3000)

    def test_repeated_fault_lock_survives_replug_and_lower_cap(self):
        for old_deadline in (0, 990, 1030, 1033, 1060):
            with self.subTest(old_deadline=old_deadline):
                expected_deadline = max(old_deadline, 1003 + 30)
                lock_target = 3000 if old_deadline > 1003 else 0
                (self.state / "apl_target_ma").write_text("3000")
                (self.state / "apl_state").write_text(
                    f"1 0 {old_deadline} 0 0 0 3000 1000 0 unlimited 2 {lock_target}\n")
                (self.state / "apl_profile.test.kv").write_text("adp=9000000\nseen=1000\nb2=6000\n")
                self.run_shell("apl_tick", NOW="1003", DT="3000", BAT_CUR="-1800000", FAULT="0")
                self.assertEqual((self.state / "apl_target_ma").read_text(), "1500")
                saved = (self.state / "apl_state").read_text().split()
                self.assertEqual(int(saved[2]), expected_deadline)
                self.assertGreaterEqual(int(saved[2]), old_deadline)
                self.assertEqual(saved[11], "1500")
                self.assertEqual((self.state / "apl_urgent").read_text(), "1")

                self.run_shell("apl_tick", NOW="1006", USB_CONNECTED="0", IS_CHARGING="0")
                self.assertEqual(int((self.state / "apl_state").read_text().split()[2]), expected_deadline)
                self.run_shell("apl_tick", NOW="1009", DT="6000", BAT_CUR="-1500000", FAULT="1")
                self.assertLessEqual(int((self.state / "apl_target_ma").read_text()), 1500)
                self.assertEqual(int((self.state / "apl_state").read_text().split()[2]), expected_deadline)

                self.run_shell("apl_tick", NOW="1012", DT="1200", BAT_CUR="-1200000", FAULT="1")
                self.assertEqual((self.state / "apl_target_ma").read_text(), "1200")
                saved = (self.state / "apl_state").read_text().split()
                self.assertEqual(int(saved[2]), expected_deadline)
                self.assertEqual(saved[11], "1200")

    def test_thermal_active_ticks_do_not_learn_clamped_battery_current(self):
        (self.state / "apl_target_ma").write_text("3000")
        (self.state / "apl_state").write_text("1 0 0 0 0 3 3000 940 0 level_5 2\n")
        self.activate_power_thermal_marker(2000)
        self.run_shell("apl_tick", BAT_CUR="-3000000", NOW="1000", BAT_TEMP="510")
        profile = self.state / "apl_profile.test.kv"
        self.assertNotIn("b2=", profile.read_text())
        self.assertEqual((self.state / "apl_state").read_text().split()[5], "0")

        self.run_shell('''
i=0
while [ -f "$BT_STATE/power_thermal_active" ] && [ "$i" -lt 30 ]; do
  NOW=$((NOW + 3))
  apl_tick || exit 1
  power_apply inf || exit 2
  i=$((i + 1))
done
[ ! -f "$BT_STATE/power_thermal_active" ] || exit 3
for NOW in 1012 1015 1018 1021; do
  apl_tick || exit 4
  power_apply inf || exit 5
done
''', BAT_CUR="-6000000", BAT_TEMP="300", NOW="1003")
        self.assertRegex(profile.read_text(), r"(?m)^b2=6000$")

    def test_dt_u32_parser_rejects_trailing_partial_word(self):
        valid = self.sb / "dt-valid.bin"
        partial = self.sb / "dt-partial.bin"
        valid.write_bytes((6000).to_bytes(4, "big"))
        partial.write_bytes((6000).to_bytes(4, "big") + b"\x01")
        self.assertEqual(self.run_shell('apl_dt_u32_max "$DT_FILE"', DT_FILE=str(valid)), "6000")
        self.assertEqual(self.run_shell('apl_dt_u32_max "$DT_FILE"', DT_FILE=str(partial)), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
