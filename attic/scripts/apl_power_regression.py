#!/usr/bin/env python3
"""APL 静态能力与动态 FCC 的隔离回归，拒绝真实 sysfs 和设备命令。"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class AplPowerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="xj-apl-power-")
        self.addCleanup(self.tmp.cleanup)
        self.sb = Path(self.tmp.name)
        for name in ("state", "conf", "battery", "nodes"):
            (self.sb / name).mkdir()
        self.state = self.sb / "state"
        self.mode = self.sb / "conf/current_mode"
        self.mode.write_text("level_5")
        (self.sb / "boot").write_text("test-boot")
        (self.sb / "battery/status").write_text("Charging")
        for name, value in {"curr": "12000000", "curr2": "11000000", "th": "1", "ctrl": "0"}.items():
            (self.sb / "nodes" / name).write_text(value)
        fixture_path = self.sb / "fixture-bin"
        fixture_path.mkdir(mode=0o700)
        system_path = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        for name in "sh awk cat chmod cksum cut date grep head mkdir mv od rm sed tail tr wc".split():
            executable = shutil.which(name, path=system_path)
            if executable:
                wrapper = fixture_path / name
                wrapper.write_text(f"#!/bin/sh\nexec {executable} \"$@\"\n")
                wrapper.chmod(0o700)
        self.assertEqual(fixture_path.stat().st_mode & 0o777, 0o700)
        self.assertTrue(all(not path.is_symlink() for path in self.sb.rglob("*")))
        self.env = dict(os.environ, PATH=str(fixture_path), ROOT=str(ROOT), STATE=str(self.state), BT_STATE=str(self.state),
                        CONFDIR=str(self.mode.parent), BAT=str(self.sb / "battery"),
                        DIR=str(ROOT / "engine"), BOOT=str(self.sb / "boot"),
                        WIRED_CURR=str(self.sb / "nodes/curr"), WIRED_CURR2=str(self.sb / "nodes/curr2"),
                        WIRED_TH=str(self.sb / "nodes/th"), WIRED_CTRL=str(self.sb / "nodes/ctrl"),
                        IS_CHARGING="1", USB_CONNECTED="1", BAT_CUR="-7000000", BAT_VOLT="4000000",
                        BAT_CAP="20", BAT_TEMP="300", BAT_TEMP_VALID="1", NOW="1000", DT="22000", FCC="20000000",
                        USER_CAP="", GOV="true", FAULT="1")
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
                                text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertEqual(result.stderr, "", result.stderr)
        return result.stdout.strip()

    def seed_tick(self, target=5000, stable=0, lock=0):
        (self.state / "apl_target_ma").write_text(str(target))
        (self.state / "apl_state").write_text(f"1 0 {lock} 0 {stable} 0 7000 900 0 level_5 2\n")
        (self.state / "apl_profile.test.kv").write_text("adp=9000000\nseen=1000\n")

    def seed_soc_profiles(self, low=None, high=8000):
        (self.state / "apl_target_ma").unlink(missing_ok=True)
        (self.state / "apl_state").write_text("1 0 0 0 0 0 0 0 0 level_5 2\n")
        profile = self.state / "apl_profile.test.kv"
        profile.write_text("adp=9000000\nseen=1000\nb8=%s\n" % high +
                           ("" if low is None else "b2=%s\n" % low))

    def test_low_soc_uses_its_own_learning_profile(self):
        self.seed_soc_profiles(low=9500, high=11000)
        self.run_shell("apl_tick", BAT_CAP="25", BAT_CUR="-10000000", FCC="12000000", NOW="1003")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "9500")

    def test_soc_segment_change_drops_stale_target_to_current_profile(self):
        self.seed_tick(target=15000)
        (self.state / "apl_state").write_text("1 0 0 0 0 0 7000 900 0 level_5 5\n")
        (self.state / "apl_profile.test.kv").write_text("adp=9000000\nseen=1000\nb2=11000\nb8=15000\n")
        self.run_shell("apl_tick", BAT_CAP="25", BAT_CUR="-10000000", DT="12000", FCC="20000000", NOW="1003")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "11000")
        self.assertEqual((self.state / "apl_state").read_text().split()[10], "2")

    def test_legacy_or_invalid_segment_reselects_current_profile_and_keeps_lock(self):
        for segment_field in ("", "x", "10", "2 extra"):
            for fault, current, expected, lock_until in (("1", "-7000000", "5000", "1030"), ("0", "-3000000", "2400", "1033")):
                with self.subTest(segment_field=segment_field, fault=fault):
                    self.seed_tick(target=5000, lock=1030)
                    legacy = "1 0 1030 0 0 0 5000 1000 0 level_5"
                    (self.state / "apl_state").write_text(legacy + (" " + segment_field if segment_field else "") + "\n")
                    (self.state / "apl_profile.test.kv").write_text("adp=9000000\nseen=1000\nb2=11000\n")
                    self.run_shell("apl_tick", NOW="1003", BAT_CAP="20", DT="12000", FAULT=fault, BAT_CUR=current)
                    self.assertEqual((self.state / "apl_state").read_text().split()[2], lock_until)
                    self.assertEqual((self.state / "apl_target_ma").read_text(), expected)
                    self.assertEqual((self.state / "apl_state").read_text().split()[10], "2")

    def test_soc_segment_change_preserves_fault_lock_and_allows_lower_limits(self):
        for dt, fault, current, expected in (("12000", "1", "-5000000", "5000"),
                                              ("4000", "1", "-4000000", "3000"),
                                              ("12000", "0", "-3000000", "2400")):
            with self.subTest(dt=dt, fault=fault):
                self.seed_tick(target=5000, lock=1030)
                (self.state / "apl_state").write_text("1 0 1030 0 0 0 5000 1000 0 level_5 1\n")
                (self.state / "apl_profile.test.kv").write_text("adp=9000000\nseen=1000\nb2=11000\n")
                (self.state / "power_target_ma").write_text("5000")
                self.run_shell("apl_tick", NOW="1003", BAT_CAP="20", DT=dt, FAULT=fault, BAT_CUR=current)
                self.assertEqual((self.state / "apl_target_ma").read_text(), expected)
                self.assertEqual((self.state / "apl_state").read_text().split()[10], "2")
                self.run_shell("apl_tick", NOW="1006", BAT_CAP="20", DT=dt, BAT_CUR=current)
                self.assertEqual((self.state / "apl_target_ma").read_text(), expected)

    def test_segment_migration_respects_temperature_and_power_thermal_gate(self):
        for segment in ("", "x", "10", "2 extra", "1"):
            for temperature, active in (("510", "0"), ("300", "1")):
                with self.subTest(segment=segment, temperature=temperature, active=active):
                    self.seed_tick(target=2100)
                    old = "1 0 0 0 0 0 2100 900 0 level_5"
                    (self.state / "apl_state").write_text(old + (" " + segment if segment else "") + "\n")
                    (self.state / "power_thermal_active").write_text(active)
                    self.run_shell("apl_tick; power_apply inf", BAT_TEMP=temperature, BAT_CUR="-2100000")
                    self.assertEqual((self.state / "apl_target_ma").read_text(), "2100")
                    saved = (self.state / "apl_state").read_text().split()
                    self.assertEqual(saved[2], "0")
                    self.assertEqual(saved[10], "2")
                    if active == "1":
                        self.assertEqual(saved[4], "0")
                    for node in ("curr", "curr2"):
                        self.assertLessEqual(int((self.sb / "nodes" / node).read_text()), 2100000)

    def test_legacy_or_invalid_segment_without_lock_reselects_current_profile(self):
        for segment in ("", "x", "10", "2 extra"):
            for old_target in (5000, 15000):
                with self.subTest(segment=segment, old_target=old_target):
                    self.seed_tick(target=old_target)
                    old = "1 0 0 0 0 0 5000 1000 0 level_5"
                    (self.state / "apl_state").write_text(old + (" " + segment if segment else "") + "\n")
                    (self.state / "apl_profile.test.kv").write_text("adp=9000000\nseen=1000\nb2=11000\n")
                    self.run_shell("apl_tick; power_apply inf", NOW="1003", DT="12000", BAT_CUR="-11000000")
                    self.assertEqual((self.state / "apl_target_ma").read_text(), "11000")
                    self.assertEqual((self.state / "apl_state").read_text().split()[10], "2")
                    for node in ("curr", "curr2"):
                        self.assertEqual(int((self.sb / "nodes" / node).read_text()), 11000000)

    def test_locked_segment_migration_publishes_bounded_targets_to_nodes(self):
        for segment in ("", "x", "10", "1"):
            for dt, fault, current, expected, lock_until in (
                ("12000", "1", "-5000000", "5000", "1030"),
                ("4000", "1", "-4000000", "3000", "1030"),
                ("12000", "0", "-3000000", "2400", "1033"),
            ):
                with self.subTest(segment=segment, dt=dt, fault=fault):
                    self.seed_tick(target=5000)
                    old = "1 0 1030 0 0 0 5000 1000 0 level_5"
                    (self.state / "apl_state").write_text(old + (" " + segment if segment else "") + "\n")
                    (self.state / "apl_profile.test.kv").write_text("adp=9000000\nseen=1000\nb2=11000\n")
                    (self.state / "cg_last_write_ts").unlink(missing_ok=True)
                    (self.state / "power_apply_state").unlink(missing_ok=True)
                    self.run_shell("apl_tick; power_apply inf", NOW="1003", DT=dt, FAULT=fault, BAT_CUR=current)
                    self.assertEqual((self.state / "apl_target_ma").read_text(), expected)
                    saved = (self.state / "apl_state").read_text().split()
                    self.assertEqual(saved[2], lock_until)
                    self.assertEqual(saved[3], "0")
                    self.assertEqual(saved[10], "2")
                    for node in ("curr", "curr2"):
                        self.assertEqual(int((self.sb / "nodes" / node).read_text()), int(expected) * 1000)
                    self.assertFalse((self.state / "apl_urgent").exists())

    def test_no_hard_fault_collapse_relocks_only_after_two_low_ticks(self):
        self.seed_tick(target=10000, lock=1030)
        (self.state / "apl_state").write_text("1 0 1030 0 0 0 10000 1000 0 level_5 1\n")
        (self.state / "apl_profile.test.kv").write_text("adp=9000000\nseen=1000\nb2=11000\n")
        for now, expected, low_count, lock_until in (
            ("1003", "10000", "1", "1030"),
            ("1006", "6000", "0", "1066"),
            ("1009", "6000", "1", "1066"),
            ("1012", "6000", "0", "1066"),
        ):
            with self.subTest(now=now):
                self.run_shell("apl_tick", NOW=now, DT="12000", FAULT="1", BAT_CUR="-3000000")
                self.assertEqual((self.state / "apl_target_ma").read_text(), expected)
                saved = (self.state / "apl_state").read_text().split()
                self.assertEqual(saved[2:4], [lock_until, low_count])
                self.assertEqual(saved[10], "2")
                self.assertFalse((self.state / "apl_urgent").exists())

    def test_collapse_deadline_never_shortens_an_existing_lock(self):
        for deadline, ticks in ((1100, (1000, 1003)), (1030, (1000, 1003)),
                                (0, (1000, 1003)), (990, (1000, 1003)),
                                (1100, (1003, 1000))):
            with self.subTest(deadline=deadline, ticks=ticks):
                self.seed_tick(target=10000, stable=5, lock=deadline)
                (self.state / "apl_state").write_text(
                    f"1 0 {deadline} 0 5 0 3000 900 0 level_5 2 10000\n")
                previous_target = 10000
                for sample, now in enumerate(ticks):
                    self.run_shell("apl_tick", NOW=str(now), DT="12000", BAT_CUR="-3000000")
                    target = int((self.state / "apl_target_ma").read_text())
                    saved = (self.state / "apl_state").read_text().split()
                    self.assertLessEqual(target, previous_target)
                    self.assertEqual(target, 10000 if sample == 0 else 6000)
                    self.assertEqual(int(saved[2]), deadline if sample == 0 else max(deadline, now + 60))
                    self.assertEqual(saved[3:5], ["1", "0"] if sample == 0 else ["0", "0"])
                    self.assertEqual(int(saved[11]), target if sample > 0 or deadline > now else 0)
                    self.assertFalse((self.state / "apl_urgent").exists())
                    previous_target = target

    def test_low_soc_without_profile_uses_conservative_fallback(self):
        self.seed_soc_profiles(high=11000)
        self.run_shell("apl_tick", BAT_CAP="25", BAT_CUR="-10000000", FCC="12000000", NOW="1003")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "9000")

    def test_static_dt_survives_dynamic_fcc_changes(self):
        for fcc in ("3000000", "5000000", "3000000"):
            with self.subTest(fcc=fcc):
                self.assertEqual(self.run_shell("apl_ceiling_ma", FCC=fcc), str(int(fcc) // 1000))
        for fcc in ("bad", "0"):
            self.assertEqual(self.run_shell("apl_ceiling_ma", FCC=fcc), "20000")
        self.assertEqual(self.run_shell("apl_ceiling_ma", DT="6000", FCC="9000000"), "6000")
        self.assertEqual(self.run_shell("apl_ceiling_ma", DT="22000", FCC="3000000"), "3000")
        self.assertEqual(self.run_shell("apl_ceiling_ma", USER_CAP="6500", FCC="20000000"), "6500")
        self.assertEqual(self.run_shell("apl_ceiling_ma", USER_CAP="22000", FCC="20000000"), "20000")

    def test_unknown_capability_and_units_fail_closed(self):
        for dt in ("", "bad", "0", "22", "22000000"):
            with self.subTest(dt=dt):
                self.assertEqual(self.run_shell("apl_ceiling_ma", DT=dt, FCC="6000000"), "6000")
                for fcc in ("", "bad", "0", "6000", "200000000"):
                    self.assertEqual(self.run_shell("apl_ceiling_ma", DT=dt, FCC=fcc, USER_CAP="20000"), "0")
        self.assertEqual(self.run_shell("apl_ceiling_ma", DT="", FCC="6000000", USER_CAP="4000"), "4000")

    def test_low_target_accumulates_stability_then_recovers(self):
        self.seed_tick()
        for tick in range(5):
            self.run_shell("apl_tick", FCC="20000000", NOW=str(1000 + tick * 3))
            self.assertEqual((self.state / "apl_target_ma").read_text(), "5000")
            self.assertEqual(int((self.state / "apl_state").read_text().split()[4]), tick + 1)
        self.run_shell("apl_tick", NOW="1015", FCC="20000000")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "5300")
        self.assertEqual((self.state / "apl_state").read_text().split()[4], "0")
        self.run_shell("apl_tick", NOW="1018", FCC="20000000")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "5300")

    def test_unlimited_low_target_recovers_without_floor_jump(self):
        self.mode.write_text("unlimited")
        self.seed_tick()
        self.run_shell("apl_tick")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "5000")
        self.assertEqual((self.state / "apl_state").read_text().split()[4], "1")

    def test_unlimited_sub_2a_old_target_is_preserved(self):
        self.mode.write_text("unlimited")
        self.seed_tick(target=1500)
        self.run_shell("apl_tick", BAT_CUR="-1500000", NOW="1003", FCC="20000000")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "1500")

    def test_thermal_reduction_is_not_stability_at_full_goal(self):
        self.seed_tick(target=12000, stable=5)
        (self.state / "power_target_ma").write_text("5000")
        (self.state / "power_thermal_active").write_text("1")
        self.run_shell("apl_tick", BAT_CUR="-5000000")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "12000")
        saved = (self.state / "apl_state").read_text().split()
        self.assertEqual(saved[3:5], ["0", "0"])
        self.run_shell("apl_tick", BAT_CUR="-5000000", NOW="1003")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "12000")

    def test_upward_probe_uses_stable_ticks_and_preserves_protection_gates(self):
        def seed_probe(target=5000, stable=0, lock=0):
            self.seed_tick(target=target, stable=stable, lock=lock)
            (self.state / "apl_state").write_text(
                f"1 0 {lock} 0 {stable} 0 7000 1000 0 level_5 2\n")

        for cap, expected in (("", 5300), ("5100", 5100)):
            with self.subTest(stable_samples=6, user_cap=cap):
                seed_probe()
                for sample in range(1, 7):
                    self.run_shell("apl_tick", NOW=str(1000 + sample * 3), USER_CAP=cap)
                    target = int((self.state / "apl_target_ma").read_text())
                    self.assertEqual(target, expected if sample == 6 else 5000)
                    if cap:
                        self.assertLessEqual(target, int(cap))
                self.assertEqual((self.state / "apl_state").read_text().split()[4], "0")
                self.run_shell("apl_tick", NOW="1021", USER_CAP=cap)
                self.assertEqual(int((self.state / "apl_target_ma").read_text()), expected)
                self.assertEqual((self.state / "apl_state").read_text().split()[4], "1")

        with self.subTest(resumed_stable_samples=9):
            seed_probe(target=8000, stable=8)
            self.run_shell("apl_tick", NOW="1003", BAT_CUR="-8000000")
            self.assertEqual((self.state / "apl_target_ma").read_text(), "8240")
            self.assertEqual((self.state / "apl_state").read_text().split()[4], "0")

        for gate, temperature, lock, active in (
            ("temperature", "481", 0, False),
            ("fault_lock", "300", 1030, False),
            ("thermal_active", "300", 0, True),
        ):
            with self.subTest(gate=gate):
                seed_probe(stable=5, lock=lock)
                if active:
                    (self.state / "power_thermal_active").write_text("1")
                self.run_shell("apl_tick", NOW="1003", BAT_TEMP=temperature)
                self.assertEqual((self.state / "apl_target_ma").read_text(), "5000")
                if active:
                    self.assertEqual((self.state / "apl_state").read_text().split()[4], "0")
                    (self.state / "power_thermal_active").unlink()

        with self.subTest(effective_cap=5000):
            seed_probe(stable=5)
            self.run_shell("apl_tick", NOW="1003", DT="5000")
            self.assertEqual((self.state / "apl_target_ma").read_text(), "5000")

    def test_warmup_grace_matches_90_second_ramp_window(self):
        self.seed_soc_profiles(high=8000)
        (self.state / "apl_state").write_text("0 0 0 0 0 0 0 0 0 level_5\\n")
        out = self.run_shell('''
for NOW in 1000 1040 1041 1060 1089 1090; do
  apl_tick || exit 1
  printf '%s:%s:%s\\n' "$NOW" "$(cat "$APL_TGT")" "$(cut -d' ' -f4 "$APL_STATE")"
done
''', BAT_CUR="-1000000", BAT_CAP="20", FCC="20000000")
        self.assertEqual(out.splitlines(), [
            "1000:20000:0", "1040:20000:0", "1041:20000:0",
            "1060:20000:0", "1089:20000:0", "1090:20000:1",
        ])

    def test_fault_lock_and_cv_are_preserved(self):
        self.seed_tick(lock=1100, stable=8)
        self.run_shell("apl_tick")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "5000")
        self.seed_tick(target=3000, stable=8)
        self.run_shell("apl_tick", FAULT="0", BAT_CUR="-3200000")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "2560")
        self.assertEqual((self.state / "apl_urgent").read_text(), "1")
        self.run_shell("apl_tick", BAT_VOLT="4550000")
        self.assertFalse((self.state / "apl_target_ma").exists())

    def test_missing_capability_does_not_publish_or_apply_inf_target(self):
        self.seed_tick()
        rc = subprocess.run(["sh", "-c", self.base + "apl_tick"], env=dict(self.env, DT="", FCC="bad"),
                            text=True, capture_output=True, timeout=10)
        self.assertEqual(rc.returncode, 1, (rc.stdout, rc.stderr))
        self.assertFalse((self.state / "apl_target_ma").exists())
        out = self.run_shell("power_apply inf; echo rc=$?", DT="", FCC="bad")
        self.assertEqual(out, "rc=1")
        self.assertEqual((self.sb / "nodes/curr").read_text(), "12000000")
        self.assertEqual((self.sb / "nodes/th").read_text(), "1")

    def test_static_ceiling_apply_preserves_write_gap_and_thermal_gate(self):
        def assert_output(ma, state, timestamp):
            for node in ("curr", "curr2"):
                self.assertEqual((self.sb / "nodes" / node).read_text().strip(), str(ma * 1000))
            self.assertEqual((self.state / "power_apply_state").read_text(), state)
            self.assertEqual((self.state / "cg_last_write_ts").read_text().strip(), timestamp)
            self.assertFalse((self.state / "apl_urgent").exists())

        self.mode.write_text("unlimited")
        self.seed_tick(target=12000)
        self.run_shell("power_apply inf", NOW="1000")
        assert_output(12000, "applied", "1000")

        (self.state / "apl_target_ma").write_text("14000")
        self.run_shell("power_apply inf", NOW="1030")
        assert_output(14000, "applied", "1030")
        self.assertEqual((self.state / "power_target_ma").read_text(), "14000")
        self.run_shell("power_apply inf", NOW="1033")
        assert_output(14000, "applied", "1030")

        for node in ("curr", "curr2"):
            (self.sb / "nodes" / node).write_text("13000000")
        self.run_shell("power_apply inf", NOW="1036")
        assert_output(13000, "pending", "1030")
        self.assertEqual((self.state / "power_target_ma").read_text(), "14000")

        (self.state / "apl_target_ma").write_text("13500")
        for now in ("1039", "1042", "1089"):
            self.run_shell("power_apply inf", NOW=now)
            assert_output(13000, "pending", "1030")
            self.assertEqual((self.state / "power_target_ma").read_text(), "13500")
        self.run_shell("power_apply inf", NOW="1090")
        assert_output(13500, "applied", "1090")

        (self.state / "apl_target_ma").write_text("16000")
        self.run_shell("power_apply inf", BAT_TEMP="600", NOW="1093")
        assert_output(13500, "pending", "1090")
        self.assertEqual((self.sb / "nodes/th").read_text().strip(), "0")
        self.assertEqual((self.state / "thermal_gate").read_text(), "0")

    def test_unknown_device_stays_bounded_by_dynamic_fcc(self):
        self.seed_tick(target=12000, stable=8)
        self.run_shell("apl_tick", DT="", FCC="3000000")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "3000")
        self.run_shell("apl_tick", DT="", FCC="5000000", NOW="1060")
        self.assertLessEqual(int((self.state / "apl_target_ma").read_text()), 5000)
        self.seed_tick(target=5000)
        self.run_shell("apl_tick", DT="1000", NOW="1120")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "1000")

    def test_same_process_ticks_match_cross_process_stability(self):
        self.seed_tick()
        out = self.run_shell('''
for NOW in 1000 1003 1006 1009 1012 1015; do
  apl_tick || exit 1
  cat "$APL_TGT"; echo
 done
''')
        self.assertEqual(out.splitlines(), ["5000"] * 5 + ["5300"])

    def test_mode_switch_is_applied_after_loading_state(self):
        self.seed_tick()
        self.run_shell('''
apl_tick || exit 1
printf unlimited > "$CONFDIR/current_mode"
NOW=1003
apl_tick
''')
        self.assertEqual((self.state / "apl_state").read_text().split()[9], "unlimited")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "5000")

    def test_adapter_reset_is_consumed_in_current_tick_only(self):
        self.seed_tick(stable=5)
        out = self.run_shell('''
apl_adp_check() { [ "$NOW" = 1000 ] && printf '适配器变更'; return 0; }
apl_tick || exit 1
cut -d' ' -f5 "$APL_STATE"
NOW=1003
apl_tick || exit 1
cut -d' ' -f5 "$APL_STATE"
NOW=1006
apl_tick || exit 1
cut -d' ' -f5 "$APL_STATE"
printf 'reset=%s' "${APL_ADP_RESET:-0}"
''', USER_CAP="5000")
        self.assertEqual(out.splitlines(), ["1", "2", "3", "reset=0"])

    def test_offline_loads_persisted_state_and_clears_urgent(self):
        self.seed_tick()
        (self.state / "apl_urgent").write_text("1")
        self.run_shell("apl_tick", USB_CONNECTED="0", IS_CHARGING="0")
        self.assertEqual((self.state / "apl_state").read_text().split()[0], "0")
        self.assertFalse((self.state / "apl_target_ma").exists())
        self.assertFalse((self.state / "apl_urgent").exists())
        self.run_shell("apl_tick")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "20000")

    def test_cv_and_disabled_clear_stale_urgent(self):
        for code, env in (("apl_tick", {"BAT_VOLT": "4550000"}),
                          ("apl_tick", {"BAT_CAP": "95"}),
                          ('cfg_get() { [ "$1" = apl_enable ] && echo 0 || echo "${2:-}"; }; apl_tick', {})):
            with self.subTest(env=env, code=code):
                self.seed_tick()
                (self.state / "apl_urgent").write_text("1")
                self.run_shell(code, **env)
                self.assertFalse((self.state / "apl_target_ma").exists())
                self.assertFalse((self.state / "apl_urgent").exists())

    def test_target_publish_failure_does_not_commit_state_or_urgent(self):
        self.seed_tick(target=3000, stable=5)
        before = (self.state / "apl_state").read_bytes()
        (self.state / "apl_urgent").write_text("1")
        out = self.run_shell('''
mv() { case "$1" in -f) [ "$2" != "$APL_TGT.tmp" ] || return 1;; esac; command mv "$@"; }
apl_tick
rc=$?
printf 'rc=%s\n' "$rc"
printf 'memory=%s' "${apl_stable_cnt:-unset}"
''', FAULT="0", BAT_CUR="-3200000")
        self.assertEqual(out.splitlines(), ["rc=1", "memory=1"])
        self.assertEqual((self.state / "apl_state").read_bytes(), before)
        self.assertEqual((self.state / "apl_target_ma").read_text(), "3000")
        self.assertFalse((self.state / "apl_urgent").exists())

    def test_real_fault_marker_retries_after_target_publish_failure(self):
        self.seed_tick(target=3000, stable=5)
        marker = self.state / "apl_dmesg_mark"
        marker.write_text("test-boot|1.000|old|1\n")
        previous_marker = marker.read_bytes()
        (self.state / "test_dmesg").write_text("[2.000] cp work abnormal\n")
        self.base = self.base.replace(
            'apl_hard_fault() { return "$FAULT"; }',
            'dmesg() { command cat "$STATE/test_dmesg"; }')
        out = self.run_shell('''
mv() {
  [ "$2" != "$APL_TGT.tmp" ] || return 1
  command mv "$@"
}
apl_tick
printf 'rc=%s' "$?"
''', BAT_CUR="-3200000")
        self.assertEqual(out, "rc=1")
        self.assertEqual(marker.read_bytes(), previous_marker)
        self.assertFalse((self.state / "apl_dmesg_mark.pending").exists())
        self.assertEqual((self.state / "apl_target_ma").read_text(), "3000")
        self.assertEqual((self.state / "apl_state").read_text(), "1 0 0 0 5 0 7000 900 0 level_5 2\n")
        self.assertFalse((self.state / "apl_urgent").exists())

        self.run_shell("apl_tick", BAT_CUR="-3200000", NOW="1003")
        committed_marker = marker.read_bytes()
        self.assertNotEqual(committed_marker, previous_marker)
        self.assertEqual((self.state / "apl_target_ma").read_text(), "2560")
        self.assertEqual((self.state / "apl_urgent").read_text(), "1")
        self.assertEqual((self.state / "apl_state").read_text().split()[2], "1033")

        (self.state / "apl_urgent").unlink()
        self.run_shell("apl_tick", BAT_CUR="-2000000", NOW="1006")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "2560")
        self.assertEqual(marker.read_bytes(), committed_marker)
        self.assertFalse((self.state / "apl_urgent").exists())
        self.assertEqual((self.state / "apl_state").read_text().split()[2], "1033")

    def test_urgent_is_published_after_target_and_retained_until_apply(self):
        self.seed_tick(target=3000)
        out = self.run_shell('''
apl_tgt_write() {
  [ ! -f "$STATE/apl_urgent" ] || { echo early_urgent; return 1; }
  printf '%s' "$1" > "$APL_TGT.tmp" && mv -f "$APL_TGT.tmp" "$APL_TGT"
}
apl_tick || exit 1
FAULT=1
NOW=1003
apl_tgt_write() { printf '%s' "$1" > "$APL_TGT.tmp" && mv -f "$APL_TGT.tmp" "$APL_TGT"; }
apl_tick
''', FAULT="0", BAT_CUR="-3200000")
        self.assertEqual(out, "")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "2560")
        self.assertEqual((self.state / "apl_urgent").read_text(), "1")

    def test_sub_2a_fault_target_and_small_cap_never_jump_up(self):
        self.mode.write_text("unlimited")
        self.seed_tick(target=1500)
        self.run_shell("apl_tick", FAULT="0", BAT_CUR="-1500000")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "1200")
        self.seed_tick(target=5000)
        self.run_shell("apl_tick", DT="1000", BAT_CUR="-1000000")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "1000")

    def test_thermal_recovery_requires_full_goal_stability(self):
        self.seed_tick(target=12000, stable=5)
        (self.state / "power_target_ma").write_text("5000")
        (self.state / "power_thermal_active").write_text("1")
        self.run_shell("apl_tick", BAT_CUR="-5000000")
        self.assertEqual((self.state / "apl_state").read_text().split()[4], "0")
        (self.state / "power_thermal_active").write_text("0")
        (self.state / "power_target_ma").write_text("12000")
        self.run_shell("apl_tick", BAT_CUR="-12000000", NOW="1003")
        self.assertEqual((self.state / "apl_state").read_text().split()[4], "1")
        self.assertEqual((self.state / "apl_target_ma").read_text(), "12000")

    def test_unknown_current_node_units_do_not_write_gates(self):
        (self.sb / "nodes/curr").write_text("12000")
        self.seed_tick(target=20000)
        out = self.run_shell("power_apply inf; echo rc=$?")
        self.assertEqual(out, "rc=1")
        self.assertEqual((self.sb / "nodes/curr").read_text(), "12000")
        self.assertEqual((self.sb / "nodes/th").read_text(), "1")
        self.assertFalse((self.state / "power_orig_curr").exists())


class AplSplitStateTest(unittest.TestCase):
    run_shell = AplPowerTest.run_shell
    seed_tick = AplPowerTest.seed_tick

    def setUp(self):
        AplPowerTest.setUp(self)
        self.bt_state = self.sb / "battery/state"
        self.bt_state.mkdir()
        self.env.update(BT_STATE=str(self.bt_state), DT="6000", BAT_CUR="-4500000")
        (self.state / "power_thermal_active").write_text("0")
        for node in ("curr", "curr2"):
            (self.sb / "nodes" / node).write_text("4500000")

    def test_real_power_marker_blocks_ticks_and_restarts_stability_and_learning(self):
        self.seed_tick(target=4500, stable=5)
        (self.state / "apl_state").write_text("1 0 0 0 5 3 4500 900 0 level_5 2\n")
        profile = self.state / "apl_profile.test.kv"
        profile.write_text("adp=9000000\nseen=1000\nb8=6000\n")
        (self.bt_state / "power_thermal_ma").write_text(
            "level_5|2100|1000|test-boot|4500\n")
        output = self.run_shell('''
power_apply inf || exit 1
[ "$(cat "$BT_STATE/power_thermal_active")" = 1 ] || exit 2
trace_tick() {
  printf '%s|%s|%s|%s|%s|%s|%s|%s|%s\\n' "$1" "$NOW" \
    "$(cat "$APL_TGT")" "$(cut -d' ' -f5 "$APL_STATE")" \
    "$(cut -d' ' -f6 "$APL_STATE")" \
    "$(cat "$BT_STATE/power_thermal_active" 2>/dev/null)" \
    "$(apl_prof_get b2)" "$(cat "$BT_STATE/power_target_ma")" "$(cat "$WIRED_CURR")"
}
for NOW in 1001 1002 1003 1004 1005 1006 1007; do
  apl_tick || exit 3
  power_apply inf || exit 4
  trace_tick active
done
i=0
while [ -f "$BT_STATE/power_thermal_active" ] && [ "$i" -lt 30 ]; do
  NOW=$((NOW + 3))
  apl_tick || exit 5
  power_apply inf || exit 6
  trace_tick recover
  i=$((i + 1))
done
[ ! -f "$BT_STATE/power_thermal_active" ] || exit 7
for i in 1 2 3 4 5 6; do
  NOW=$((NOW + 3))
  apl_tick || exit 8
  power_apply inf || exit 9
  trace_tick fresh
done
''')
        rows = [line.split("|") for line in output.splitlines()]
        active = [row for row in rows if row[0] == "active"]
        recover = [row for row in rows if row[0] == "recover"]
        fresh = [row for row in rows if row[0] == "fresh"]
        self.assertEqual(len(active), 7)
        self.assertTrue(recover)
        for row in active + recover:
            self.assertEqual(row[2:5], ["4500", "0", "0"], row)
            self.assertEqual(row[6], "", row)
            self.assertLessEqual(int(row[7]), 4500, row)
            self.assertLessEqual(int(row[8]), 4500000, row)
        self.assertTrue(all(row[5] == "1" for row in active))
        self.assertEqual(recover[-1][5], "")
        self.assertEqual(len(fresh), 6)
        for sample, row in enumerate(fresh, 1):
            self.assertEqual(row[2], "4770" if sample == 6 else "4500", row)
            self.assertEqual(int(row[3]), 0 if sample == 6 else sample, row)
            self.assertEqual(int(row[4]), sample, row)
            self.assertEqual(row[6], "" if sample < 3 else "4500", row)
        self.assertEqual((self.state / "power_thermal_active").read_text(), "0")
        self.assertFalse((self.state / "power_target_ma").exists())
        self.assertIn("b2=4500\n", profile.read_text())
        self.assertTrue(all(not path.is_symlink() for path in self.sb.rglob("*")))
        print("APL_SPLIT active_ticks=7 stable=0 learn=0 recovery_fresh_ticks=6 "
              "target_ma=4500->4770 learning_b2=4500 ordinary_fixtures=1")

    def test_unlocked_cold_soc_switch_waits_for_real_thermal_marker_release(self):
        self.seed_tick(target=3000, stable=5, lock=0)
        (self.state / "apl_state").write_text(
            "1 0 0 0 5 3 6500 900 0 level_5 2 0\n")
        profile = self.state / "apl_profile.test.kv"
        profile.write_text("adp=9000000\nseen=1000\nb2=3000\nb3=6000\n")
        (self.bt_state / "power_thermal_ma").write_text(
            "level_5|1800|1000|test-boot|3000\n")
        output = self.run_shell('''
expected_profile=$(cat "$STATE/apl_profile.test.kv")
power_apply inf || exit 1
[ "$(cat "$BT_STATE/power_thermal_active")" = 1 ] || exit 2
[ "$(cat "$STATE/power_thermal_active")" = 0 ] || exit 3
trace_soc_tick() {
  printf '%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s|%s\n' \
    "$1" "$(cat "$APL_TGT")" "$apl_stable_cnt" "$apl_stab_ibat" \
    "$apl_lock_until" "$apl_lock_target_ma" "$_apl_locked" \
    "$_apl_up_ok" "$apl_warm_start" "$apl_last_seg" \
    "$(apl_prof_get b3)" "$(cat "$BT_STATE/power_thermal_active" 2>/dev/null)"
  if [ "$1" != fresh ]; then
    [ "$(cat "$_apl_prof")" = "$expected_profile" ] || exit 12
  fi
}
for NOW in 1001 1002 1003; do
  BAT_CAP=35
  [ "$(cat "$BT_STATE/power_thermal_active")" = 1 ] || exit 4
  apl_tick || exit 5
  trace_soc_tick active
  power_apply inf || exit 6
done
BAT_TEMP=300
NOW=1006
i=0
while [ -f "$BT_STATE/power_thermal_active" ] && [ "$i" -lt 30 ]; do
  apl_tick || exit 7
  trace_soc_tick recover
  power_apply inf || exit 8
  NOW=$((NOW + 3))
  i=$((i + 1))
done
[ ! -f "$BT_STATE/power_thermal_active" ] || exit 9
for sample in 1 2 3 4 5 6; do
  apl_tick || exit 10
  trace_soc_tick fresh
  power_apply inf || exit 11
  NOW=$((NOW + 3))
done
''', DT="7000", BAT_CUR="-6500000", BAT_TEMP="300")
        rows = [line.split("|") for line in output.splitlines()]
        active = [row for row in rows if row[0] == "active"]
        recover = [row for row in rows if row[0] == "recover"]
        fresh = [row for row in rows if row[0] == "fresh"]
        self.assertEqual(len(active), 3)
        self.assertTrue(recover)
        for row in active + recover:
            self.assertEqual(row[1:4], ["3000", "0", "0"], row)
            self.assertEqual(row[4:10], ["0", "0", "0", "1", "0", "3"], row)
            self.assertEqual(row[10:12], ["6000", "1"], row)
        self.assertEqual(len(fresh), 6)
        learned = ["6000", "6000", "6350", "6455", "6486", "6495"]
        for sample, row in enumerate(fresh, 1):
            self.assertEqual(row[1], "3200" if sample == 6 else "3000", row)
            self.assertEqual(int(row[2]), 0 if sample == 6 else sample, row)
            self.assertEqual(int(row[3]), sample, row)
            self.assertEqual(row[4:10], ["0", "0", "0", "1", "0", "3"], row)
            self.assertEqual(row[10], learned[sample - 1], row)
            self.assertEqual(row[11], "", row)
        self.assertEqual(profile.read_text(), "adp=9000000\nseen=1000\nb2=3000\nb3=6495\n")
        self.assertEqual((self.state / "power_thermal_active").read_text(), "0")
        self.assertFalse((self.state / "apl_urgent").exists())
        self.assertFalse((self.bt_state / "power_thermal_active").exists())
        self.assertTrue(all(not path.is_symlink() for path in self.sb.rglob("*")))
        print("APL_SPLIT_SOC lock=0 warmup=0 up_ok=1 old_target_ma=3000 "
              "new_profile_ma=6000 thermal_target_ma=3000 fresh_ticks=6 target_ma=3200")

    def test_real_power_marker_preserves_soc_gate_and_replug_lock(self):
        self.seed_tick(target=3000, stable=5, lock=1060)
        (self.state / "apl_state").write_text("1 0 1060 0 5 3 3000 900 0 level_5 2 3000\n")
        profile = self.state / "apl_profile.test.kv"
        profile.write_text("adp=9000000\nseen=1000\nb2=6000\n")
        before = profile.read_bytes()
        (self.bt_state / "power_thermal_ma").write_text(
            "level_5|1800|1000|test-boot|3000\n")
        output = self.run_shell('''
power_apply inf || exit 1
[ "$(cat "$BT_STATE/power_thermal_active")" = 1 ] || exit 2
for NOW in 1001 1002; do
  BAT_CAP=35
  apl_tick || exit 3
  power_apply inf || exit 4
  printf 'soc|%s|%s|%s|%s|%s\\n' "$(cat "$APL_TGT")" \
    "$(cut -d' ' -f5 "$APL_STATE")" "$(cut -d' ' -f6 "$APL_STATE")" \
    "$(cut -d' ' -f11 "$APL_STATE")" "$(cat "$BT_STATE/power_thermal_active")"
done
NOW=1003 USB_CONNECTED=0 IS_CHARGING=0
apl_tick || exit 5
[ ! -f "$APL_TGT" ] || exit 6
[ ! -f "$STATE/apl_urgent" ] || exit 7
NOW=1004 USB_CONNECTED=1 IS_CHARGING=1 BAT_CAP=25
apl_tick || exit 8
power_apply inf || exit 9
printf 'replug|%s|%s|%s|%s|%s\\n' "$(cat "$APL_TGT")" \
  "$(cut -d' ' -f5 "$APL_STATE")" "$(cut -d' ' -f6 "$APL_STATE")" \
  "$(cut -d' ' -f11 "$APL_STATE")" "$(cat "$BT_STATE/power_thermal_active")"
''', BAT_CUR="-3000000")
        rows = [line.split("|") for line in output.splitlines()]
        self.assertEqual(rows, [["soc", "3000", "0", "0", "3", "1"]] * 2 +
                         [["replug", "3000", "0", "0", "2", "1"]])
        self.assertEqual(profile.read_bytes(), before)
        saved = (self.state / "apl_state").read_text().split()
        self.assertEqual(saved[2], "1060")
        self.assertEqual(saved[11], "3000")
        self.assertEqual((self.state / "power_thermal_active").read_text(), "0")
        for node in ("curr", "curr2"):
            self.assertLessEqual(int((self.sb / "nodes" / node).read_text()), 3000000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
