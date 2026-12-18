#!/usr/bin/env python3
"""功率节点校验与跨调用恢复的隔离回归，所有节点均在临时目录。"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POWER = ROOT / "engine/lib/power.sh"
if "XJ_TEST_POWER" in os.environ and Path(os.environ["XJ_TEST_POWER"]).resolve() != POWER.resolve():
    raise SystemExit("XJ_TEST_POWER must resolve to the repository engine/lib/power.sh")


class PowerNodeRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="xj-power-node-")
        self.addCleanup(self.tmp.cleanup)
        self.sb = Path(self.tmp.name)
        for name in ("state", "conf", "battery", "nodes"):
            (self.sb / name).mkdir()
        self.state = self.sb / "state"
        self.nodes = self.sb / "nodes"
        for name, value in {"curr": "12000000", "curr2": "11000000", "th": "1", "ctrl": "0"}.items():
            (self.nodes / name).write_text(value)
        (self.sb / "battery/status").write_text("Charging")
        self.env = dict(os.environ, POWER=str(POWER), STATE=str(self.state), BT_STATE=str(self.state),
                        CONFDIR=str(self.sb / "conf"), BAT=str(self.sb / "battery"),
                        WIRED_CURR=str(self.nodes / "curr"), WIRED_CURR2=str(self.nodes / "curr2"),
                        WIRED_TH=str(self.nodes / "th"), WIRED_CTRL=str(self.nodes / "ctrl"),
                        BAT_TEMP="300", BAT_TEMP_VALID="1", BAT_VOLT="4000000", APL_LIB="test",
                        CAP="20000", APL_ON="1", NOW="1000", WRITE_LOG=str(self.sb / "writes"))
        self.base = '''
. "$POWER"
cat() {
  case "$1" in /proc/sys/kernel/random/boot_id) echo test-boot; return;;
    /sys/*|/proc/*|/data/*|/storage/*) echo "unexpected read: $1" >&2; return 99;; esac
  command cat "$@"
}
cfg_get() { case "$1" in apl_enable) echo "$APL_ON";; cg_min_write_gap) echo 60;; *) echo "$2";; esac; }
json_get() { echo "${2:-}"; }
apl_level_temp_c() { :; }
apl_ceiling_ma() { echo "$CAP"; }
norm_power() { echo "$1"; }
log() { :; }
date() { echo "$NOW"; }
read_voltage_uv() { echo 4000000; }
max_ma() { echo 20000; }
power_closed_loop_ma() { echo "$2"; }
wnode() { printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"; printf '%s' "$2" > "$1"; }
'''

    def shell(self, code, **env):
        result = subprocess.run(["sh", "-c", self.base + code], env=dict(self.env, **env),
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertEqual(result.stderr, "", result.stderr)
        return result.stdout.strip()

    def test_external_power_override_is_rejected_without_executing_sentinel(self):
        sentinel = self.sb / "external-power.sh"
        marker = self.sb / "external-power-executed"
        sentinel.write_text(f'touch "{marker}"')
        env = dict(os.environ, XJ_TEST_POWER=str(sentinel))
        result = subprocess.run(["python3", str(ROOT / "scripts/power_node_recovery_regression.py"),
                                 "--help"], env=env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("XJ_TEST_POWER must resolve", result.stderr)
        self.assertFalse(marker.exists())

    def test_cold_apl_raise_applies_without_waiting_for_write_gap(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        (self.state / "apl_target_ma").write_text("12000")
        self.shell('power_apply inf')
        before = (self.sb / "writes").read_text()
        (self.state / "apl_target_ma").write_text("14000")
        self.shell('power_apply inf', NOW="1030")
        self.assertEqual((self.state / "power_target_ma").read_text(), "14000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.sb / "writes").read_text().count("\n"), before.count("\n") + 2)
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1030")
        self.assertFalse((self.state / "power_thermal_active").exists())
        self.shell('power_apply inf', NOW="1031")
        self.assertEqual((self.sb / "writes").read_text().count("\n"), before.count("\n") + 2)
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "14000000")

    def test_cold_apl_raise_applies_without_waiting_in_same_process(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        out = self.shell('''
printf 12000 > "$STATE/apl_target_ma"
power_apply inf || exit 1
printf 14000 > "$STATE/apl_target_ma"
NOW=1030
power_apply inf || exit 1
printf '%s|%s|%s' "$(cat "$BT_STATE/power_apply_state")" "$(cat "$WIRED_CURR")" "$(cat "$BT_STATE/cg_last_write_ts")"
''')
        self.assertEqual(out, "applied|14000000|1030")

    def test_apl_partial_recovery_raise_stays_below_applied_target_and_keeps_gap(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        (self.state / "apl_target_ma").write_text("14000")
        self.shell('power_apply inf')
        (self.state / "apl_target_ma").write_text("12000")
        self.shell('power_apply inf', NOW="1001")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertEqual((self.nodes / "curr").read_text(), "14000000")
        (self.state / "apl_target_ma").write_text("13000")
        before = (self.sb / "writes").read_text()
        self.shell('power_apply inf', NOW="1002")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertEqual((self.sb / "writes").read_text(), before)
        self.assertEqual((self.nodes / "curr").read_text(), "14000000")

    def test_hard_cap_reduction_lowers_both_nodes_on_target_tick(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        (self.state / "apl_target_ma").write_text("12000")
        self.shell('power_apply inf')
        self.assertFalse((self.state / "apl_urgent").exists())
        self.shell('power_apply inf', NOW="1001", CAP="6000")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "12000")
        self.assertEqual((self.state / "power_target_ma").read_text(), "6000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1001")
        self.assertEqual(len((self.sb / "writes").read_text().splitlines()), 4)
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "6000000")
        self.assertFalse((self.state / "apl_urgent").exists())
        self.assertFalse((self.state / "power_thermal_active").exists())
        (self.state / "apl_target_ma").write_text("5000")
        self.shell('power_apply inf', NOW="1002", CAP="6000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        (self.state / "apl_target_ma").write_text("5500")
        before = (self.sb / "writes").read_text()
        for now in ("1003", "1059"):
            self.shell('power_apply inf', NOW=now, CAP="6000")
            self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
            self.assertEqual((self.sb / "writes").read_text(), before)
            self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1001")
        self.shell('power_apply inf', NOW="1061", CAP="6000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1061")
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "5500000")
        self.shell('power_apply inf', NOW="1062", CAP="4000")
        self.assertEqual((self.state / "power_target_ma").read_text(), "4000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1062")
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "4000000")

    def test_effective_hard_cap_reduction_bypasses_gap_but_soft_drop_does_not(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        (self.state / "apl_target_ma").write_text("12000")
        self.shell('power_apply inf', CAP="20000")
        initial_writes = (self.sb / "writes").read_text().splitlines()

        (self.state / "apl_target_ma").write_text("6000")
        self.shell('power_apply inf', NOW="1001", CAP="20000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertEqual((self.sb / "writes").read_text().splitlines(), initial_writes)
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "12000000")

        (self.state / "apl_target_ma").write_text("12000")
        self.shell('power_apply inf', NOW="1002", CAP="6000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1002")
        self.assertEqual(len((self.sb / "writes").read_text().splitlines()), len(initial_writes) + 2)
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "6000000")

        (self.state / "apl_target_ma").write_text("5500")
        before = (self.sb / "writes").read_text()
        self.shell('power_apply inf', NOW="1003", CAP="6000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertEqual((self.sb / "writes").read_text(), before)
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1002")
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "6000000")
        self.shell('power_apply inf', NOW="1062", CAP="6000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1062")
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "5500000")

    def test_hard_cap_below_historical_nodes_bypasses_fresh_write_gap(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        (self.state / "apl_target_ma").write_text("12000")
        self.shell('power_apply inf', CAP="20000")
        for node in ("curr", "curr2"):
            (self.nodes / node).write_text("25000000")
        (self.state / "apl_target_ma").write_text("12000")
        before = (self.sb / "writes").read_text().splitlines()
        self.shell('power_apply inf', NOW="1001", CAP="6000")
        writes = (self.sb / "writes").read_text().splitlines()
        self.assertEqual(writes, before + [f"{self.nodes / 'curr'}=6000000",
                                           f"{self.nodes / 'curr2'}=6000000"])
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1001")
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "6000000")

    def test_hard_cap_failed_second_node_reaches_wnode_and_preserves_transaction(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        (self.state / "apl_target_ma").write_text("12000")
        self.shell('power_apply inf', CAP="20000")
        signature = (self.state / "power_sig").read_text()
        (self.state / "cg_last_write_ts").write_text("1000")
        curr2_before_failure = (self.nodes / "curr2").read_text()
        self.assertEqual(curr2_before_failure, "12000000")
        failure = '''
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "${FAIL_CURRENT2:-0}" = 1 ] && [ "$1" = "$WIRED_CURR2" ] && [ "$2" = "$((CAP * 1000))" ]; then return 1; fi
  printf '%s' "$2" > "$1"
}
power_apply inf; echo rc=$?
'''
        self.assertEqual(self.shell(failure, NOW="1001", CAP="6000", FAIL_CURRENT2="1"), "rc=1")
        writes = (self.sb / "writes").read_text().splitlines()
        self.assertEqual(len(writes), 4, writes)
        self.assertEqual(writes[2:4], [f"{self.nodes / 'curr'}=6000000", f"{self.nodes / 'curr2'}=6000000"])
        self.assertEqual((self.nodes / "curr").read_text(), "6000000")
        self.assertEqual((self.nodes / "curr2").read_text(), curr2_before_failure)
        self.assertEqual((self.state / "power_target_ma").read_text(), "6000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertEqual((self.state / "power_sig").read_text(), signature)
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
        self.assertFalse((self.state / "power_applied").exists())
        self.assertFalse((self.state / "apl_urgent").exists())
        self.shell('power_apply inf', NOW="1002", CAP="6000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1002")
        self.assertNotEqual((self.state / "power_sig").read_text(), signature)
        self.assertFalse((self.state / "apl_urgent").exists())
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "6000000")

    def test_out_of_range_hard_cap_does_not_bypass_write_gap(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        (self.state / "apl_target_ma").write_text("12000")
        self.shell('power_apply inf', CAP="20000")
        for node in ("curr", "curr2"):
            (self.nodes / node).write_text("25000000")
        (self.state / "apl_target_ma").write_text("6000")
        before = (self.sb / "writes").read_text()
        self.assertEqual(self.shell('power_apply inf; echo rc=$?', NOW="1001", CAP="20001"), "rc=1")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertEqual((self.sb / "writes").read_text(), before)
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "25000000")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")

    def test_same_cap_external_node_raise_above_readback_tolerance_is_reapplied(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        (self.state / "apl_target_ma").write_text("6000")
        ceiling_calls = self.sb / "ceiling-calls"
        self.base += '\napl_ceiling_ma() { printf x >> "$CEILING_CALLS"; echo "$CAP"; }\n'
        self.env["CEILING_CALLS"] = str(ceiling_calls)
        self.shell('power_apply inf', CAP="6000")
        before = (self.sb / "writes").read_text().splitlines()
        self.assertEqual(ceiling_calls.read_text(), "x")
        (self.nodes / "curr").write_text("6001000")
        (self.nodes / "curr2").write_text("6000000")
        self.shell('power_apply inf', NOW="1001", CAP="6000")
        writes = (self.sb / "writes").read_text().splitlines()
        self.assertEqual(writes, before + [f"{self.nodes / 'curr'}=6000000",
                                           f"{self.nodes / 'curr2'}=6000000"])
        self.assertEqual((self.nodes / "curr").read_text(), "6000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "6000000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1001")
        self.assertEqual(ceiling_calls.read_text(), "xx")

    def test_hard_cap_readback_outside_cap_stays_pending_despite_tolerance(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        (self.state / "apl_target_ma").write_text("6000")
        self.base += '''
apl_ceiling_ma() { echo "$CAP"; }
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  case "$1" in "$WIRED_CURR"|"$WIRED_CURR2") set -- "$1" 6001000;; esac
  printf '%s' "$2" > "$1"
}
'''
        for now in ("1000", "1001"):
            self.shell('power_apply inf', NOW=now, CAP="6000")
            self.assertEqual((self.nodes / "curr").read_text(), "6001000")
            self.assertEqual((self.nodes / "curr2").read_text(), "6001000")
            self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
            self.assertFalse((self.state / "power_applied").exists())
            self.assertFalse((self.state / "power_sig").exists())
            self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), now)
        self.assertEqual(len((self.sb / "writes").read_text().splitlines()), 4)

    def test_hard_cap_readback_checks_each_node_at_cap_plus_one_and_1000_ua(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        self.base += '''
apl_ceiling_ma() { echo "$CAP"; }
wnode() {
  printf '%s=%s\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "$1" = "$READBACK_NODE" ]; then
    set -- "$1" "$((CAP * 1000 + READBACK_EXCESS))"
  fi
  printf '%s' "$2" > "$1"
}
'''
        for node in ("curr", "curr2"):
            for excess in ("1", "1000"):
                with self.subTest(node=node, excess_ua=excess):
                    for path in self.state.iterdir():
                        if path.is_file():
                            path.unlink()
                    (self.sb / "writes").unlink(missing_ok=True)
                    (self.nodes / "curr").write_text("12000000")
                    (self.nodes / "curr2").write_text("11000000")
                    (self.state / "apl_target_ma").write_text("6000")
                    self.shell('power_apply inf', CAP="6000",
                               READBACK_NODE=str(self.nodes / node), READBACK_EXCESS=excess)
                    self.assertEqual((self.nodes / node).read_text(), str(6000000 + int(excess)))
                    other = "curr2" if node == "curr" else "curr"
                    self.assertEqual((self.nodes / other).read_text(), "6000000")
                    self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
                    self.assertFalse((self.state / "power_applied").exists())
                    self.assertFalse((self.state / "power_sig").exists())
                    self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
                    self.assertEqual((self.sb / "writes").read_text().splitlines(), [
                        f"{self.nodes / 'curr'}=6000000", f"{self.nodes / 'curr2'}=6000000"])

    def test_persistent_hard_cap_overage_retries_each_tick_without_minimum_gap(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        self.base += '''
apl_ceiling_ma() { echo "$CAP"; }
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "$1" = "$WIRED_CURR2" ]; then set -- "$1" "$((CAP * 1000 + 1000))"; fi
  printf '%s' "$2" > "$1"
}
'''
        (self.state / "apl_target_ma").write_text("6000")
        code = "power_apply inf"
        for now, expected_count in (("1000", 2), ("1001", 4), ("1059", 6), ("1060", 8)):
            self.shell(code, NOW=now, CAP="6000")
            writes = (self.sb / "writes").read_text().splitlines()
            self.assertEqual(len(writes), expected_count)
            self.assertEqual(writes[-2:], [f"{self.nodes / 'curr'}=6000000",
                                           f"{self.nodes / 'curr2'}=6000000"])
            self.assertEqual((self.nodes / "curr").read_text(), "6000000")
            self.assertEqual((self.nodes / "curr2").read_text(), "6001000")
            self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), now)
            self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
            self.assertFalse((self.state / "power_applied").exists())

    def test_clock_rollback_still_allows_existing_soft_write_path(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        (self.state / "apl_target_ma").write_text("12000")
        self.shell('power_apply inf')
        (self.state / "apl_target_ma").write_text("6000")
        (self.state / "cg_last_write_ts").write_text("2000")
        self.shell('power_apply inf', NOW="1001", CAP="20000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1001")
        self.assertEqual(len((self.sb / "writes").read_text().splitlines()), 4)
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "6000000")

    def test_hard_cap_failure_preserves_successful_reduction_and_retries_without_consuming_urgent(self):
        self.base += "\napl_level_temp_c() { echo 50; }\n"
        (self.state / "apl_target_ma").write_text("12000")
        self.shell('power_apply inf')
        signature = (self.state / "power_sig").read_text()
        failure = '''
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "${FAIL_CURRENT2:-0}" = 1 ] && [ "$1" = "$WIRED_CURR2" ] && [ "$2" = "$((CAP * 1000))" ]; then return 1; fi
  printf '%s' "$2" > "$1"
}
power_apply inf; echo rc=$?
'''
        (self.state / "apl_urgent").write_text("1")
        self.assertEqual(self.shell(failure, NOW="1001", CAP="6000", FAIL_CURRENT2="1"), "rc=1")
        self.assertEqual((self.nodes / "curr").read_text(), "6000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "12000000")
        self.assertEqual((self.state / "power_target_ma").read_text(), "6000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertEqual((self.state / "power_sig").read_text(), signature)
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
        self.assertFalse((self.state / "power_applied").exists())
        self.assertTrue((self.state / "apl_urgent").exists())
        self.shell('power_apply inf', NOW="1002", CAP="6000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "6000000")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1002")
        signature = (self.state / "power_sig").read_text()
        (self.state / "apl_urgent").write_text("1")
        self.assertEqual(self.shell(failure, NOW="1003", CAP="4000", FAIL_CURRENT2="1"), "rc=1")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertEqual((self.state / "power_target_ma").read_text(), "4000")
        self.assertEqual((self.state / "power_sig").read_text(), signature)
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1002")
        self.assertEqual((self.nodes / "curr").read_text(), "4000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "6000000")
        self.assertTrue((self.state / "apl_urgent").exists())
        self.assertFalse((self.state / "power_applied").exists())
        self.shell('power_apply inf', NOW="1004", CAP="4000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1004")
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "4000000")
        self.assertFalse((self.state / "apl_urgent").exists())

    def test_cold_apl_lower_target_keeps_write_gap(self):
        self.base += '\napl_level_temp_c() { echo 50; }\n'
        (self.state / "apl_target_ma").write_text("14000")
        self.shell('power_apply inf')
        before = (self.sb / "writes").read_text()
        (self.state / "apl_target_ma").write_text("12000")
        for now in ("1001", "1030", "1059"):
            self.shell('power_apply inf', NOW=now)
            self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
            self.assertEqual((self.sb / "writes").read_text(), before)
            self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
            for node in ("curr", "curr2"):
                self.assertEqual((self.nodes / node).read_text(), "14000000")
        self.shell('power_apply inf', NOW="1060")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1060")
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "12000000")

    def test_low_soc_apl_raise_reaches_both_nodes_on_target_tick(self):
        self.base += '\napl_level_temp_c() { echo 50; }\n'
        (self.state / "apl_target_ma").write_text("12000")
        self.shell('power_apply inf', BAT_VOLT="3800000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
        self.assertEqual((self.nodes / "curr").read_text(), "12000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "12000000")
        (self.state / "apl_target_ma").write_text("14000")
        self.shell('power_apply inf', NOW="1030", BAT_VOLT="3800000")
        self.assertEqual((self.state / "power_target_ma").read_text(), "14000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.nodes / "curr").read_text(), "14000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "14000000")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1030")

    def test_real_thermal_recovery_keeps_slope_when_goal_rises(self):
        self.base += '\napl_level_temp_c() { echo 50; }\n'
        self.assertEqual(self.shell('power_thermal_limit_ma 5000', BAT_TEMP="500"), "4400")
        self.assertEqual(self.shell('power_thermal_limit_ma 6000', NOW="1002", BAT_TEMP="300"), "4752")

    def test_bad_inf_ceiling_fails_before_gates(self):
        (self.nodes / "th").write_text("0")
        for cap in ("0", "bad", "", "299"):
            with self.subTest(cap=cap):
                self.assertEqual(self.shell('power_apply inf; echo rc=$?', CAP=cap), "rc=1")
                self.assertFalse((self.sb / "writes").exists())
                self.assertEqual((self.nodes / "th").read_text(), "0")

    def test_target_is_revalidated_after_clamp(self):
        (self.state / "apl_target_ma").write_text("5000")
        for cap in ("0", "299", "bad"):
            with self.subTest(cap=cap):
                self.assertEqual(self.shell('if apl_target_ma >/dev/null; then echo rc=0; else echo rc=1; fi', CAP=cap), "rc=1")
                self.assertEqual(self.shell('power_apply inf; echo rc=$?', CAP=cap), "rc=1")
        self.assertEqual(self.shell('apl_target_ma', CAP="300"), "300")

    def test_invalid_current_at_hot_transition_still_returns_thermal_gate(self):
        (self.state / "apl_target_ma").write_text("5000")
        self.shell('power_apply inf')
        self.assertEqual((self.nodes / "th").read_text(), "1")
        (self.nodes / "curr2").write_text("12000")
        self.assertEqual(self.shell('power_apply inf; echo rc=$?', BAT_TEMP="600"), "rc=1")
        self.assertEqual((self.nodes / "th").read_text(), "0")
        self.assertEqual((self.nodes / "curr").read_text(), "5000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "12000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")

    def test_invalid_current_with_unknown_temperature_does_not_change_thermal_gate(self):
        (self.state / "apl_target_ma").write_text("5000")
        self.shell('power_apply inf')
        (self.nodes / "curr2").write_text("12000")
        self.assertEqual(self.shell('power_apply inf; echo rc=$?', BAT_TEMP_VALID="0", BAT_TEMP="600"), "rc=1")
        self.assertEqual((self.nodes / "th").read_text(), "1")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")

    def test_unknown_units_on_either_node_fail_before_snapshots(self):
        for node in ("curr", "curr2"):
            for value in ("12000", "bad", "-1", "100000001"):
                with self.subTest(node=node, value=value):
                    (self.sb / "writes").unlink(missing_ok=True)
                    for snapshot in self.state.glob("power_orig*"):
                        snapshot.unlink()
                    (self.nodes / node).write_text(value)
                    self.shell('power_apply 5; :')
                    self.assertFalse((self.sb / "writes").exists())
                    self.assertFalse(list(self.state.glob("power_orig*")))
                    self.assertEqual((self.nodes / "th").read_text(), "1")
                    (self.nodes / node).write_text("12000000")

    def test_hot_gate_also_rejects_unknown_units(self):
        (self.nodes / "curr2").write_text("12000")
        self.shell('power_apply inf; :', BAT_TEMP="600")
        writes = (self.sb / "writes").read_text().splitlines()
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0].split("=", 1)[0], str(self.nodes / "th"))
        self.assertEqual((self.nodes / "th").read_text(), "0")

    def test_zero_defaults_do_not_block_apply_or_become_restore_values(self):
        for node in ("curr", "curr2"):
            (self.nodes / node).write_text("0")
        self.assertEqual(self.shell('power_apply 5; echo rc=$?'), "rc=0")
        self.assertFalse((self.state / "power_orig_curr").exists())
        self.assertFalse((self.state / "power_orig_curr2").exists())
        self.assertEqual((self.nodes / "curr").read_text(), "1250000")
        self.shell('power_restore')
        self.assertEqual((self.nodes / "curr").read_text(), "1250000")

    def test_clamped_same_signature_retries_only_after_gap(self):
        code = '''
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "$CLAMP" = 1 ] && [ "$1" = "$WIRED_CURR2" ]; then set -- "$1" 3000000; fi
  printf '%s' "$2" > "$1"
}
power_apply 5
'''
        self.shell(code, CLAMP="1")
        first = (self.sb / "writes").read_text()
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.shell(code, CLAMP="0", NOW="1059")
        self.assertEqual((self.sb / "writes").read_text(), first)
        self.shell(code, CLAMP="0", NOW="1060")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.nodes / "curr2").read_text(), "1250000")
        final = (self.sb / "writes").read_text()
        self.shell(code, CLAMP="0", NOW="1061")
        self.assertEqual((self.sb / "writes").read_text(), final)

    def test_persistent_driver_clamp_is_rate_limited(self):
        code = '''
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  case "$1" in "$WIRED_CURR"|"$WIRED_CURR2") set -- "$1" 3000000;; esac
  printf '%s' "$2" > "$1"
}
power_apply 5
'''
        self.shell(code)
        before = (self.sb / "writes").read_text().splitlines()
        self.shell(code, NOW="1060")
        after = (self.sb / "writes").read_text().splitlines()
        self.assertEqual(len(after), len(before) + 2)
        self.shell(code, NOW="1061")
        self.assertEqual((self.sb / "writes").read_text().splitlines(), after)
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")

    def test_apl_clamp_refreshes_clock_and_limits_retries(self):
        (self.state / "apl_target_ma").write_text("5000")
        code = '''
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "$1" = "$WIRED_CURR2" ]; then set -- "$1" 3000000; fi
  printf '%s' "$2" > "$1"
}
power_apply inf
'''
        self.shell(code)
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
        first = (self.sb / "writes").read_text().splitlines()
        for now in ("1001", "1059"):
            self.shell(code, NOW=now)
            self.assertEqual((self.sb / "writes").read_text().splitlines(), first)
            self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.shell(code, NOW="1060")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1060")
        second = (self.sb / "writes").read_text().splitlines()
        self.assertEqual(len(second), len(first) + 2)
        self.shell(code, NOW="1061")
        self.assertEqual((self.sb / "writes").read_text().splitlines(), second)

    def test_no_apl_inf_clamp_refreshes_clock_and_limits_settle(self):
        code = '''
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  case "$1" in "$WIRED_CURR"|"$WIRED_CURR2") set -- "$1" 3000000;; esac
  printf '%s' "$2" > "$1"
}
power_apply inf
'''
        self.shell(code, APL_ON="0")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
        first = (self.sb / "writes").read_text()
        for now in ("1001", "1059"):
            self.shell(code, APL_ON="0", NOW=now)
            self.assertEqual((self.sb / "writes").read_text(), first)
            self.assertEqual((self.state / "inf_settle_fail").read_text(), "1")
        self.shell(code, APL_ON="0", NOW="1060")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1060")
        self.assertEqual((self.state / "inf_settle_fail").read_text(), "2")

    def test_urgent_clamp_records_clock_without_consuming_marker(self):
        (self.state / "apl_target_ma").write_text("5000")
        (self.state / "apl_urgent").write_text("1")
        (self.state / "cg_last_write_ts").write_text("999")
        code = '''
wnode() {
  if [ "$1" = "$WIRED_CURR2" ]; then set -- "$1" 3000000; fi
  printf '%s' "$2" > "$1"
}
power_apply inf
'''
        self.shell(code)
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
        self.assertTrue((self.state / "apl_urgent").exists())
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.shell('power_apply inf', NOW="1001")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1001")
        self.assertFalse((self.state / "apl_urgent").exists())
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")

    def test_second_current_success_records_clock_when_first_fails(self):
        (self.state / "apl_target_ma").write_text("5000")
        code = '''
wnode() {
  [ "$1" != "$WIRED_CURR" ] || return 1
  printf '%s' "$2" > "$1"
}
power_apply inf; echo rc=$?
'''
        self.assertEqual(self.shell(code), "rc=1")
        self.assertFalse((self.state / "cg_last_write_ts").exists())
        self.assertEqual((self.nodes / "curr2").read_text(), "11000000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "failed")

    def test_failed_current_writes_do_not_advance_clock(self):
        (self.state / "apl_target_ma").write_text("5000")
        (self.state / "cg_last_write_ts").write_text("900")
        self.assertEqual(self.shell('wnode() { return 1; }; power_apply inf; echo rc=$?'), "rc=1")
        self.assertEqual((self.state / "cg_last_write_ts").read_text(), "900")

    def test_nonurgent_second_node_failure_rolls_back_without_clock_then_retries(self):
        (self.state / "apl_target_ma").write_text("5000")
        (self.state / "cg_last_write_ts").write_text("900")
        before = {p.name: p.read_text() for p in self.nodes.iterdir()}
        failure = '''
wnode() {
  if [ "$1" = "$WIRED_CURR2" ] && [ "$2" = 5000000 ]; then return 1; fi
  printf '%s' "$2" > "$1"
}
power_apply inf; echo rc=$?
'''
        self.assertEqual(self.shell(failure), "rc=1")
        self.assertEqual(before, {p.name: p.read_text() for p in self.nodes.iterdir()})
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "900")
        self.assertEqual(self.shell('power_apply inf; echo rc=$?', NOW="1001"), "rc=0")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1001")
        self.assertEqual((self.nodes / "curr").read_text(), "5000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "5000000")

    def test_urgent_second_node_failure_rolls_back_then_retries(self):
        (self.state / "apl_target_ma").write_text("5000")
        (self.state / "apl_urgent").write_text("1")
        (self.state / "cg_last_write_ts").write_text("999")
        before = {p.name: p.read_text() for p in self.nodes.iterdir()}
        failure = '''
wnode() {
  if [ "$1" = "$WIRED_CURR2" ] && [ "$2" = 5000000 ]; then return 1; fi
  printf '%s' "$2" > "$1"
}
power_apply inf; echo rc=$?
'''
        self.assertEqual(self.shell(failure), "rc=1")
        self.assertEqual(before, {p.name: p.read_text() for p in self.nodes.iterdir()})
        self.assertTrue((self.state / "apl_urgent").exists())
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "999")
        self.assertEqual(self.shell('power_apply inf; echo rc=$?'), "rc=0")
        self.assertFalse((self.state / "apl_urgent").exists())
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")

    def test_low_soc_second_node_readback_mismatch_recovers_on_next_gap(self):
        (self.state / "apl_target_ma").write_text("5000")
        code = '''
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "$CLAMP" = 1 ] && [ "$1" = "$WIRED_CURR2" ]; then set -- "$1" 3000000; fi
  printf '%s' "$2" > "$1"
}
power_apply inf
'''
        self.shell(code, CLAMP="1")
        first = (self.sb / "writes").read_text().splitlines()
        self.assertEqual(len(first), 2)
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
        self.assertEqual((self.nodes / "curr").read_text(), "5000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "3000000")
        self.shell(code, CLAMP="0", NOW="1059")
        self.assertEqual((self.sb / "writes").read_text().splitlines(), first)
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.shell(code, CLAMP="0", NOW="1060")
        final = (self.sb / "writes").read_text().splitlines()
        self.assertEqual(len(final), 4)
        self.assertEqual((self.nodes / "curr").read_text(), "5000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "5000000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1060")

    def test_apl_raise_from_legacy_signature_bypasses_gap(self):
        (self.state / "power_sig").write_text("inf|1|0|5000|1")
        (self.state / "cg_last_write_ts").write_text("1000")
        (self.state / "apl_target_ma").write_text("6000")
        self.shell('power_apply inf', NOW="1001")
        self.assertEqual((self.nodes / "curr").read_text(), "6000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "6000000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")

    def test_apl_raise_after_readback_mismatch_bypasses_gap_but_refreshes_clock(self):
        code = '''
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "$1" = "$WIRED_CURR2" ]; then set -- "$1" 3000000; fi
  printf '%s' "$2" > "$1"
}
power_apply inf
'''
        (self.state / "apl_target_ma").write_text("5000")
        self.shell(code)
        first = (self.sb / "writes").read_text().splitlines()
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
        (self.state / "apl_target_ma").write_text("6000")
        self.shell(code, NOW="1001")
        second = (self.sb / "writes").read_text().splitlines()
        self.assertEqual(len(second), len(first) + 2)
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1001")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.shell(code, NOW="1002")
        self.assertEqual((self.sb / "writes").read_text().splitlines(), second)

    def test_apl_pending_window_does_not_slide_on_each_tick(self):
        (self.state / "apl_target_ma").write_text("5000")
        code = '''
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "$1" = "$WIRED_CURR2" ]; then set -- "$1" 3000000; fi
  printf '%s' "$2" > "$1"
}
power_apply inf
'''
        self.shell(code)
        first = (self.sb / "writes").read_text().splitlines()
        self.assertEqual(len(first), 2)
        for now in ("1001", "1030", "1059"):
            self.shell(code, NOW=now)
            self.assertEqual((self.sb / "writes").read_text().splitlines(), first)
            self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
            self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.shell(code, NOW="1060")
        self.assertEqual(len((self.sb / "writes").read_text().splitlines()), 4)
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1060")

    def test_apl_driver_recovery_confirms_without_rewrite_or_clock_refresh(self):
        (self.state / "apl_target_ma").write_text("5000")
        code = '''
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "$1" = "$WIRED_CURR2" ]; then set -- "$1" 3000000; fi
  printf '%s' "$2" > "$1"
}
power_apply inf
'''
        self.shell(code)
        first = (self.sb / "writes").read_text()
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        (self.nodes / "curr2").write_text("5000000")
        self.shell('power_apply inf', NOW="1001")
        self.assertEqual((self.sb / "writes").read_text(), first)
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "power_applied").read_text(), "inf")
        self.assertEqual((self.state / "power_target_ma").read_text(), "5000")
        self.assertEqual((self.state / "power_sig").read_text(), "inf|1|0|5000|1")
        self.assertEqual(len(first.splitlines()), 2)
        self.assertEqual((self.nodes / "curr").read_text(), "5000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "5000000")

    def test_apl_driver_recovery_same_process_confirms_on_next_tick_without_writes(self):
        out = self.shell('''
printf 5000 > "$STATE/apl_target_ma"
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "$1" = "$WIRED_CURR2" ]; then set -- "$1" 3000000; fi
  printf '%s' "$2" > "$1"
}
trace() {
  printf '%s,%s,%s,%s,%s,%s,%s,%s\\n' "$NOW" \
    "$(cat "$STATE/power_target_ma")" "$(cat "$WIRED_CURR")" \
    "$(cat "$WIRED_CURR2")" "$(cat "$STATE/power_apply_state")" \
    "$(cat "$STATE/cg_last_write_ts")" "$(command wc -l < "$WRITE_LOG")" \
    "$(cat "$STATE/power_sig" 2>/dev/null)"
}
power_apply inf || exit 1
trace
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  return 99
}
NOW=1001
power_apply inf || exit 1
trace
printf 5000000 > "$WIRED_CURR2"
NOW=1002
power_apply inf || exit 1
trace
''')
        rows = [line.split(",") for line in out.splitlines()]
        self.assertEqual(rows, [
            ["1000", "5000", "5000000", "3000000", "pending", "1000", "2", ""],
            ["1001", "5000", "5000000", "3000000", "pending", "1000", "2", ""],
            ["1002", "5000", "5000000", "5000000", "applied", "1000", "2", "inf|1|0|5000|1"],
        ])

    def test_single_current_quiet_refusal_is_rate_limited_without_applied(self):
        (self.nodes / "curr2").unlink()
        (self.state / "apl_target_ma").write_text("5000")
        code = '''
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  return 0
}
power_apply inf
'''
        for now, expected_writes, expected_clock in (
                ("1000", 1, "1000"), ("1001", 1, "1000"),
                ("1059", 1, "1000"), ("1060", 2, "1060")):
            self.shell(code, NOW=now)
            self.assertEqual(len((self.sb / "writes").read_text().splitlines()), expected_writes)
            self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), expected_clock)
            self.assertEqual((self.nodes / "curr").read_text(), "12000000")
            self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
            self.assertFalse((self.state / "power_applied").exists())

    def test_urgent_at_target_is_consumed_only_on_verified_success(self):
        (self.state / "apl_target_ma").write_text("5000")
        self.shell('power_apply inf')
        (self.state / "apl_urgent").write_text("1")
        self.shell('power_apply inf')
        self.assertFalse((self.state / "apl_urgent").exists())
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        (self.state / "apl_urgent").write_text("1")
        (self.nodes / "curr2").write_text("6000000")
        self.shell('wnode() { return 0; }; power_apply inf')
        self.assertTrue((self.state / "apl_urgent").exists())
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")

    def test_thermal_partial_failure_then_recovery_across_calls(self):
        (self.state / "apl_urgent").write_text("1")
        code = '''
power_thermal_limit_ma() { echo 3000; }
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "$FAIL" = 1 ] && [ "$1" = "$WIRED_CURR2" ] && [ "$2" = 3000000 ]; then return 1; fi
  printf '%s' "$2" > "$1"
}
power_apply inf; echo rc=$?
'''
        before = {p.name: p.read_text() for p in self.nodes.iterdir()}
        signature = (self.state / "power_sig").read_text() if (self.state / "power_sig").exists() else None
        self.assertEqual(self.shell(code, FAIL="1"), "rc=1")
        failure_snapshot = {
            "nodes": {p.name: p.read_text() for p in self.nodes.iterdir()},
            "state": {p.name: p.read_text() for p in self.state.iterdir() if p.is_file()},
            "writes": (self.sb / "writes").read_text() if (self.sb / "writes").exists() else "",
            "expected_before_nodes": before,
        }
        self.assertEqual((self.nodes / "th").read_text(), "0", failure_snapshot)
        self.assertEqual((self.nodes / "ctrl").read_text(), "0")
        self.assertEqual((self.nodes / "curr").read_text(), "3000000")
        self.assertEqual((self.nodes / "curr2").read_text(), before["curr2"])
        self.assertEqual((self.state / "power_thermal_active").read_text(), "1")
        self.assertEqual((self.state / "power_target_ma").read_text(), "3000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertFalse((self.state / "power_applied").exists())
        self.assertEqual((self.state / "power_sig").read_text() if (self.state / "power_sig").exists() else None,
                         signature)
        self.assertTrue((self.state / "apl_urgent").exists())
        self.assertEqual(self.shell(code, FAIL="0", NOW="1002"), "rc=0")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "power_thermal_active").read_text(), "1")
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "3000000")
        self.assertFalse((self.state / "apl_urgent").exists())
        self.shell('power_thermal_limit_ma() { echo 2800; }; power_apply inf', NOW="1003")
        self.assertEqual((self.state / "power_thermal_active").read_text(), "1")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1003")
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "2800000")
        self.shell('power_restore')
        self.assertEqual(before, {p.name: p.read_text() for p in self.nodes.iterdir()})
        self.assertFalse((self.state / "power_thermal_active").exists())

    def test_thermal_hard_cap_second_node_failure_keeps_safe_gate_and_cap(self):
        (self.state / "apl_target_ma").write_text("12000")
        thermal_limit = '''
power_thermal_limit_ma() {
  if [ "${THERMAL:-0}" = 1 ]; then echo 3000; else echo "$1"; fi
}
'''
        self.base += thermal_limit
        self.shell('power_apply inf', CAP="20000")
        self.assertEqual((self.nodes / "th").read_text(), "1")
        self.assertEqual((self.nodes / "curr").read_text(), "12000000")
        signature = (self.state / "power_sig").read_text()
        (self.state / "cg_last_write_ts").write_text("1000")
        (self.state / "apl_urgent").write_text("1")
        writes_before = (self.sb / "writes").read_text().splitlines()

        failure = '''
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "${FAIL_CURRENT2:-0}" = 1 ] && [ "$1" = "$WIRED_CURR2" ] && [ "$2" = 3000000 ]; then return 1; fi
  printf '%s' "$2" > "$1"
}
power_apply inf; echo rc=$?
'''
        self.assertEqual(self.shell(failure, NOW="1001", CAP="6000", THERMAL="1",
                                    FAIL_CURRENT2="1"), "rc=1")
        self.assertLessEqual(int((self.nodes / "curr").read_text()), 6000000)
        self.assertEqual((self.nodes / "curr").read_text(), "3000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "12000000")
        self.assertEqual((self.state / "power_thermal_active").read_text(), "1")
        self.assertEqual((self.state / "power_target_ma").read_text(), "3000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertFalse((self.state / "power_applied").exists())
        self.assertEqual((self.state / "power_sig").read_text(), signature)
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
        self.assertTrue((self.state / "apl_urgent").exists())
        failed_th = (self.nodes / "th").read_text()
        failed_writes = (self.sb / "writes").read_text().splitlines()[len(writes_before):]

        self.assertEqual(self.shell(failure, NOW="1002", CAP="6000", THERMAL="1",
                                    FAIL_CURRENT2="0"), "rc=0")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.nodes / "th").read_text(), "0")
        for node in ("curr", "curr2"):
            self.assertEqual((self.nodes / node).read_text(), "3000000")
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1002")
        self.assertEqual(failed_th, "0", {"failed_th": failed_th, "writes": failed_writes})
        self.assertEqual(failed_writes, [
            f"{self.nodes / 'th'}=0",
            f"{self.nodes / 'ctrl'}=0",
            f"{self.nodes / 'curr'}=3000000",
            f"{self.nodes / 'curr2'}=3000000",
        ])

    def test_thermal_hard_cap_invalid_final_current_readback_keeps_safe_nodes(self):
        (self.state / "apl_target_ma").write_text("12000")
        self.base += '''
power_thermal_limit_ma() {
  if [ "${THERMAL:-0}" = 1 ]; then echo 3000; else echo "$1"; fi
}
cat() {
  if [ "$1" = "$WIRED_TH" ] && [ -e "$FINAL_READBACK_ARM" ]; then
    return 0
  fi
  if [ "$1" = "$WIRED_CURR" ] && [ -e "$FINAL_READBACK_ARM" ]; then
    _count=0
    [ ! -e "$FINAL_READBACK_COUNT" ] || _count=$(command cat "$FINAL_READBACK_COUNT")
    _count=$((_count + 1))
    printf '%s' "$_count" > "$FINAL_READBACK_COUNT"
    case "$_count" in
      3) printf 'FINAL_READBACK_INVALID\\n' >> "$READ_TRACE"; printf invalid; return ;;
      *) printf 'CURR_READ_%s\\n' "$_count" >> "$READ_TRACE" ;;
    esac
  fi
  command cat "$@"
}
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  printf '%s' "$2" > "$1"
  if [ "$1" = "$WIRED_CURR2" ] && [ "$2" = 3000000 ]; then
    : > "$FINAL_READBACK_ARM"
  fi
}
'''
        self.shell('power_apply inf', CAP="20000")
        signature = (self.state / "power_sig").read_text()
        self.assertEqual((self.nodes / "th").read_text(), "1")
        self.assertEqual((self.nodes / "curr").read_text(), "12000000")
        (self.state / "cg_last_write_ts").write_text("1000")
        (self.state / "apl_urgent").write_text("1")
        writes_before = (self.sb / "writes").read_text().splitlines()
        read_count = self.sb / "final-readback-count"
        trace = self.sb / "final-readback-trace"

        result = self.shell('power_apply inf; echo rc=$?', NOW="1001", CAP="6000", THERMAL="1",
                            FINAL_READBACK_ARM=str(self.sb / "final-readback-arm"),
                            FINAL_READBACK_COUNT=str(read_count), READ_TRACE=str(trace))
        self.assertEqual(result, "rc=0")
        self.assertEqual(read_count.read_text(), "3", trace.read_text())
        self.assertEqual(trace.read_text().splitlines(), [
            "CURR_READ_1", "CURR_READ_2", "FINAL_READBACK_INVALID"])
        self.assertEqual((self.sb / "writes").read_text().splitlines()[len(writes_before):], [
            f"{self.nodes / 'th'}=0",
            f"{self.nodes / 'ctrl'}=0",
            f"{self.nodes / 'curr'}=3000000",
            f"{self.nodes / 'curr2'}=3000000",
        ])
        self.assertEqual((self.nodes / "th").read_text(), "0")
        self.assertEqual((self.nodes / "ctrl").read_text(), "0")
        self.assertEqual((self.nodes / "curr").read_text(), "3000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "3000000")
        self.assertEqual((self.state / "power_thermal_active").read_text(), "1")
        self.assertEqual((self.state / "power_target_ma").read_text(), "3000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertFalse((self.state / "power_applied").exists())
        self.assertEqual((self.state / "power_sig").read_text(), signature)
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1001")
        self.assertTrue((self.state / "apl_urgent").exists())

    def test_thermal_hard_cap_gate_write_failure_does_not_undo_gate(self):
        (self.state / "apl_target_ma").write_text("12000")
        self.base += '''
power_thermal_limit_ma() {
  if [ "${THERMAL:-0}" = 1 ]; then echo 3000; else echo "$1"; fi
}
'''
        self.shell('power_apply inf', CAP="20000")
        signature = (self.state / "power_sig").read_text()
        (self.state / "cg_last_write_ts").write_text("1000")
        (self.state / "apl_urgent").write_text("1")
        writes_before = (self.sb / "writes").read_text().splitlines()
        failure = '''
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  if [ "${FAIL_THERMAL:-0}" = 1 ] && [ "$1" = "$WIRED_TH" ] && [ "$2" = 0 ]; then return 1; fi
  printf '%s' "$2" > "$1"
}
power_apply inf; echo rc=$?
'''
        self.assertEqual(self.shell(failure, NOW="1001", CAP="6000", THERMAL="1",
                                    FAIL_THERMAL="1"), "rc=1")
        writes = (self.sb / "writes").read_text().splitlines()
        self.assertEqual(writes[len(writes_before):], [
            f"{self.nodes / 'th'}=0",
            f"{self.nodes / 'ctrl'}=0",
        ])
        self.assertEqual((self.nodes / "th").read_text(), "1")
        self.assertEqual((self.nodes / "curr").read_text(), "12000000")
        self.assertEqual((self.state / "power_thermal_active").read_text(), "1")
        self.assertEqual((self.state / "power_target_ma").read_text(), "3000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertFalse((self.state / "power_applied").exists())
        self.assertEqual((self.state / "power_sig").read_text(), signature)
        self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), "1000")
        self.assertTrue((self.state / "apl_urgent").exists())

    def test_thermal_inf_without_hard_cap_invalid_current_readback_preserves_safe_reduction(self):
        (self.state / "power_sig").write_text("previous-signature")
        (self.state / "power_applied").write_text("inf")
        (self.state / "apl_urgent").write_text("1")
        self.base += '''
power_thermal_limit_ma() { echo 3000; }
cat() {
  if [ "$1" = "$WIRED_CURR" ] && [ -e "$READBACK_ARM" ]; then
    printf 'POSTWRITE_CURR_READ_INVALID\\n' >> "$READ_TRACE"
    printf '%s' "$INVALID_READBACK"
    return 0
  fi
  command cat "$@"
}
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  printf '%s' "$2" > "$1"
  if [ "$1" = "$WIRED_CURR2" ] && [ "$2" = 3000000 ]; then : > "$READBACK_ARM"; fi
}
'''
        trace = self.sb / "thermal-invalid-readback-trace"
        arm = self.sb / "thermal-invalid-readback-arm"
        (self.state / "power_target_ma").write_text("12000")
        # APL is disabled so _hard_cap_ma stays empty and _hard_cap_reduce remains zero.
        out = self.shell('power_apply inf; echo rc=$?', APL_ON="0", THERMAL="1",
                         READBACK_ARM=str(arm), READ_TRACE=str(trace), INVALID_READBACK="bad")
        self.assertEqual(out, "rc=0")
        failure_snapshot = {
            "read_trace": trace.read_text(),
            "writes": (self.sb / "writes").read_text(),
            "nodes": {p.name: p.read_text() for p in self.nodes.iterdir()},
            "state": {p.name: p.read_text() for p in self.state.iterdir() if p.is_file()},
        }
        self.assertGreaterEqual(len(trace.read_text().splitlines()), 1, failure_snapshot)
        self.assertEqual((self.nodes / "th").read_text(), "0", failure_snapshot)
        self.assertEqual((self.nodes / "ctrl").read_text(), "0")
        self.assertEqual((self.nodes / "curr").read_text(), "3000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "3000000")
        self.assertEqual((self.state / "power_thermal_active").read_text(), "1")
        self.assertEqual((self.state / "power_target_ma").read_text(), "3000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertEqual((self.state / "power_sig").read_text(), "previous-signature")
        self.assertFalse((self.state / "power_applied").exists())
        self.assertTrue((self.state / "apl_urgent").exists())

    def test_thermal_noninf_first_curr2_postwrite_invalid_readback_stays_pending(self):
        (self.state / "power_sig").write_text("previous-signature")
        self.base += '''
power_thermal_limit_ma() { echo 3000; }
cat() {
  if [ "$1" = "$WIRED_CURR2" ] && [ -e "$READBACK_ARM" ]; then
    printf 'CURR2_POSTWRITE_INVALID\\n' >> "$READ_TRACE"
    printf bad
    return 0
  fi
  command cat "$@"
}
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  printf '%s' "$2" > "$1"
  if [ "$1" = "$WIRED_CURR2" ] && [ "$2" = 3000000 ]; then : > "$READBACK_ARM"; fi
}
'''
        trace = self.sb / "thermal-noninf-readback-trace"
        arm = self.sb / "thermal-noninf-readback-arm"
        out = self.shell('power_apply 5; echo rc=$?', READBACK_ARM=str(arm), READ_TRACE=str(trace))
        self.assertEqual(out, "rc=0")
        failure_snapshot = {
            "read_trace": trace.read_text(),
            "writes": (self.sb / "writes").read_text(),
            "nodes": {p.name: p.read_text() for p in self.nodes.iterdir()},
            "state": {p.name: p.read_text() for p in self.state.iterdir() if p.is_file()},
        }
        self.assertIn("CURR2_POSTWRITE_INVALID", trace.read_text().splitlines(), failure_snapshot)
        for node in ("curr", "curr2"):
            self.assertLessEqual(int((self.nodes / node).read_text()), 3000000, failure_snapshot)
        self.assertEqual((self.nodes / "th").read_text(), "0", failure_snapshot)
        self.assertEqual((self.nodes / "ctrl").read_text(), "14", failure_snapshot)
        self.assertEqual((self.state / "power_thermal_active").read_text(), "1", failure_snapshot)
        self.assertEqual((self.state / "power_target_ma").read_text(), "3000", failure_snapshot)
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending", failure_snapshot)
        self.assertEqual((self.state / "power_sig").read_text(), "previous-signature", failure_snapshot)
        self.assertFalse((self.state / "power_applied").exists(), failure_snapshot)

    def test_thermal_noninf_below_target_readback_is_applied(self):
        self.base += '''
power_thermal_limit_ma() { echo 3000; }
cat() {
  case "$1" in
    "$WIRED_CURR"|"$WIRED_CURR2")
      if [ -e "$READBACK_ARM" ]; then
        printf '%s=%s\\n' "$1" "$(command cat "$1")" >> "$READ_TRACE"
      fi
      ;;
  esac
  command cat "$@"
}
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  case "$1" in
    "$WIRED_CURR") printf 2500000 > "$1" ;;
    "$WIRED_CURR2") printf 2800000 > "$1"; : > "$READBACK_ARM" ;;
    *) printf '%s' "$2" > "$1" ;;
  esac
}
'''
        trace = self.sb / "thermal-below-target-readback-trace"
        arm = self.sb / "thermal-below-target-readback-arm"
        out = self.shell('power_apply 5; echo rc=$?', THERMAL="1", READBACK_ARM=str(arm),
                         READ_TRACE=str(trace))
        self.assertEqual(out, "rc=0")
        self.assertEqual((self.state / "power_target_ma").read_text(), "3000")
        self.assertEqual((self.state / "power_thermal_active").read_text(), "1")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.assertEqual((self.state / "power_applied").read_text(), "5")
        reads = trace.read_text().splitlines()
        self.assertTrue(any(line.endswith("=2500000") for line in reads), reads)
        self.assertTrue(any(line.endswith("=2800000") for line in reads), reads)
        for node in ("curr", "curr2"):
            self.assertLessEqual(int((self.nodes / node).read_text()), 3000000)
        self.assertTrue((self.sb / "writes").exists())

    def test_thermal_noninf_numeric_overreadback_retries_same_signature(self):
        self.base += '''
power_thermal_limit_ma() { echo 3000; }
cat() {
  case "$1" in
    "$WIRED_CURR"|"$WIRED_CURR2")
      if [ -e "$READBACK_ARM" ]; then
        printf '%s=%s\\n' "$1" 3500000 >> "$READ_TRACE"
        printf '%s' 3500000
        return 0
      fi
      ;;
  esac
  command cat "$@"
}
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  printf '%s' "$2" > "$1"
  case "$1" in "$WIRED_CURR"|"$WIRED_CURR2") : > "$READBACK_ARM" ;; esac
}
'''
        arm = self.sb / "thermal-noninf-overreadback-arm"
        evidence = Path(tempfile.mkdtemp(prefix="xj-power-node-thermal-overreadback-"))
        trace = evidence / "read-trace.log"
        writes = evidence / "write-log.log"
        print(f"THERMAL_OVERREADBACK_EVIDENCE={evidence}")
        out = self.shell('power_apply 5; echo rc=$?', NOW="1000", THERMAL="1",
                         READBACK_ARM=str(arm), READ_TRACE=str(trace), WRITE_LOG=str(writes))
        self.assertEqual(out, "rc=0")
        first_writes = writes.read_text().splitlines()
        first_current_writes = [line for line in first_writes if line in (
            f"{self.nodes / 'curr'}=3000000", f"{self.nodes / 'curr2'}=3000000")]
        self.assertEqual(first_current_writes, [
            f"{self.nodes / 'curr'}=3000000", f"{self.nodes / 'curr2'}=3000000"])
        self.assertEqual((self.nodes / "curr").read_text(), "3000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "3000000")
        self.assertEqual((self.state / "power_thermal_active").read_text(), "1")
        self.assertEqual((self.state / "power_target_ma").read_text(), "3000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertFalse((self.state / "power_applied").exists())
        self.assertFalse((self.state / "power_sig").exists())
        self.assertFalse((self.state / "power_write_ts").exists())

        out = self.shell('power_apply 5; echo rc=$?', NOW="1001", THERMAL="1",
                         READBACK_ARM=str(arm), READ_TRACE=str(trace), WRITE_LOG=str(writes))
        self.assertEqual(out, "rc=0")
        all_writes = writes.read_text().splitlines()
        second_current_writes = [line for line in all_writes[len(first_writes):] if line in (
            f"{self.nodes / 'curr'}=3000000", f"{self.nodes / 'curr2'}=3000000")]
        self.assertGreaterEqual(len(trace.read_text().splitlines()), 2)
        self.assertEqual((self.nodes / "curr").read_text(), "3000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "3000000")
        self.assertEqual((self.state / "power_thermal_active").read_text(), "1")
        self.assertEqual((self.state / "power_target_ma").read_text(), "3000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending")
        self.assertFalse((self.state / "power_applied").exists())
        self.assertFalse((self.state / "power_sig").exists())
        self.assertFalse((self.state / "power_write_ts").exists())
        self.assertEqual(second_current_writes, [
            f"{self.nodes / 'curr'}=3000000", f"{self.nodes / 'curr2'}=3000000"])

    def test_thermal_noninf_overreadback_within_tolerance_stays_pending(self):
        self.base += '''
power_thermal_limit_ma() { echo 3000; }
cat() {
  case "$1" in
    "$WIRED_CURR"|"$WIRED_CURR2")
      if [ -e "$READBACK_ARM" ]; then
        printf '%s=%s\\n' "$1" 3001000 >> "$READ_TRACE"
        printf '%s' 3001000
        return 0
      fi
      ;;
  esac
  command cat "$@"
}
wnode() {
  printf '%s=%s\\n' "$1" "$2" >> "$WRITE_LOG"
  printf '%s' "$2" > "$1"
  case "$1" in "$WIRED_CURR"|"$WIRED_CURR2") : > "$READBACK_ARM" ;; esac
}
'''
        arm = self.sb / "thermal-near-overreadback-arm"
        trace = self.sb / "thermal-near-overreadback-trace"
        before = (self.sb / "writes")
        out = self.shell('power_apply 5; echo rc=$?', NOW="1000", THERMAL="1",
                         READBACK_ARM=str(arm), READ_TRACE=str(trace))
        self.assertEqual(out, "rc=0")
        self.assertEqual(trace.read_text().splitlines(), [
            f"{self.nodes / 'curr'}=3001000", f"{self.nodes / 'curr2'}=3001000"])
        self.assertEqual((self.nodes / "curr").read_text(), "3000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "3000000")
        self.assertEqual((self.state / "power_thermal_active").read_text(), "1")
        self.assertEqual((self.state / "power_target_ma").read_text(), "3000")
        self.assertEqual((self.state / "power_apply_state").read_text(), "pending",
                         "thermal current above exact target must not be published applied")
        self.assertFalse((self.state / "power_applied").exists())
        self.assertFalse((self.state / "power_sig").exists())
        self.assertFalse((self.state / "power_write_ts").exists())
        self.assertTrue(before.exists())

    def test_restore_partial_failure_preserves_remaining_snapshots(self):
        self.shell('power_apply 5')
        code = '''
wnode() {
  if [ "$1" = "$FAIL_NODE" ]; then return 1; fi
  printf '%s' "$2" > "$1"
}
power_restore; echo rc=$?
'''
        self.assertEqual(self.shell(code, FAIL_NODE=str(self.nodes / "th")), "rc=1")
        self.assertTrue((self.state / "power_orig_th").exists())
        self.assertTrue((self.state / "power_orig_curr").exists())
        self.assertEqual(self.shell(code, FAIL_NODE=str(self.nodes / "curr2")), "rc=1")
        self.assertFalse((self.state / "power_orig_th").exists())
        self.assertFalse((self.state / "power_orig_curr").exists())
        self.assertEqual((self.state / "power_orig_curr2").read_text(), "11000000")
        self.shell('power_restore')
        self.assertEqual((self.state / "power_apply_state").read_text(), "idle")
        self.assertFalse(list(self.state.glob("power_orig*")))

    def test_invalid_saved_current_is_never_restored(self):
        (self.state / "power_orig_curr2").write_text("12000")
        self.assertEqual(self.shell('restore_current; echo rc=$?'), "rc=1")
        self.assertEqual((self.nodes / "curr2").read_text(), "11000000")
        self.assertEqual((self.state / "power_orig_curr2").read_text(), "12000")

    def test_successful_rollback_discards_new_snapshots_across_retry(self):
        code = '''
wnode() {
  if [ "$FAIL" = 1 ] && [ "$1" = "$WIRED_CURR2" ]; then return 1; fi
  printf '%s' "$2" > "$1"
}
power_apply 5 || :
'''
        self.shell(code, FAIL="1")
        self.assertEqual((self.nodes / "curr").read_text(), "12000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "11000000")
        self.assertFalse(list(self.state.glob("power_orig*")))
        self.shell(code, FAIL="0", NOW="1001")
        self.assertEqual((self.state / "power_apply_state").read_text(), "applied")
        self.shell('power_restore')
        self.assertEqual((self.nodes / "curr").read_text(), "12000000")
        self.assertEqual((self.nodes / "curr2").read_text(), "11000000")


if __name__ == "__main__":
    unittest.main(verbosity=2)
