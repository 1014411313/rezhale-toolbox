#!/usr/bin/env python3
"""电池恢复负例回归；全部节点、挂载、pm 与 dumpsys 均在临时沙箱模拟。"""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path

from baa_target_regression import CHARGER_DIRS, PAYLOAD, PRELUDE, ROOT
from battery_idle_regression import Sandbox


def baa_recovery_case():
    with tempfile.TemporaryDirectory(prefix="baa-recovery-") as raw:
        sandbox = Path(raw)
        source = (ROOT / "engine/lib/battery.sh").read_text()
        for directory in CHARGER_DIRS:
            source = source.replace(directory, str(sandbox) + directory)
        library = sandbox / "battery.sh"
        library.write_text(source)
        for directory in ("module/battery/baa/modes", "state", "log", "odm/etc/charger"):
            (sandbox / directory).mkdir(parents=True)
        payload = sandbox / "module/battery/baa/payload_BAA_config_dada.json"
        payload.write_text(PAYLOAD)
        target = sandbox / "odm/etc/charger/BAA_config_haotian.json"
        target.write_text("stock-original")
        common_src = sandbox / "module/battery/baa/payload_BAA_config_common.json"
        common_src.write_text(PAYLOAD)
        common_tgt = sandbox / "odm/etc/charger/BAA_config_common.json"
        common_tgt.write_text("stock-common")
        calls = sandbox / "calls.log"
        calls.touch()
        mounted = sandbox / "mounted"
        mounted.touch()
        record = sandbox / "state/baa_target"
        record.write_text(f"haotian|{target}|active\n")
        mounted.write_text(f"bind {target} bind\n")
        env = dict(os.environ, SANDBOX=raw, TEST_LIBRARY=str(library), TEST_DEV="haotian",
                   CALL_LOG=str(calls))

        def run(code, **overrides):
            result = subprocess.run(["sh", "-c", PRELUDE + code], env=dict(env, **overrides),
                                    text=True, capture_output=True, timeout=10)
            assert result.returncode == 0, (result.stdout, result.stderr)
            return result.stdout

        # 服务重启失败保留目标所有权；后续重试只清理记录目标，不推测当前机型新目标。
        calls.write_text("")
        out = run('setprop() { echo "setprop $*" >> "$CALL_LOG"; return 1; }\n'
                  'baa_umount; echo "cleanup-rc=$?"')
        assert "cleanup-rc=1" in out, out
        assert not mounted.read_text(), mounted.read_text()
        assert record.read_text() == f"haotian|{target}|active\n"
        assert f"setprop ctl.restart batteryantiaging" in calls.read_text()
        conflict = sandbox / "vendor/etc/charger/BAA_config_haotian.json"
        conflict.parent.mkdir(parents=True, exist_ok=True)
        conflict.write_text("other-target")
        calls.write_text("")
        out = run('TEST_DEV=unknown\nbaa_umount; echo "cleanup-rc=$?"')
        assert "cleanup-rc=0" in out, out
        assert not record.exists()
        assert f"umount {conflict}" not in calls.read_text()
        assert f"setprop ctl.restart batteryantiaging" in calls.read_text()
        conflict.unlink()
        # 已知目标但缺同身份源时，禁止使用任意另一个机型的源。
        out = run('baa_src; echo " src-rc=$?"\nbaa_refresh_src; echo "refresh-rc=$?"')
        assert "src-rc=1" in out, out
        assert "refresh-rc=1" in out, out
        assert payload.read_text() == PAYLOAD
        # 配置落盘失败不得触发包括 common 在内的挂载或 PSS 操作。
        calls.write_text("")
        out = run('cfg_set() { return 1; }\nbattery_unlock_on; echo "cfg-rc=$?"')
        assert "cfg-rc=1" in out, out
        assert not calls.read_text(), calls.read_text()
        # 没有机型目标也必须清理 common；机型缺失错误仍向上传递。
        target.rename(target.with_suffix(".absent"))
        mounted.write_text(f"bind {common_tgt} bind\n")
        out = run('baa_umount; echo "cleanup-rc=$?"')
        assert "cleanup-rc=2" in out, out
        assert not mounted.read_text(), mounted.read_text()
        assert f"umount {common_tgt}" in calls.read_text()
        # common 卸载失败，或命令成功但挂载仍存在，都不能报告成功。
        for has_target in (False, True):
            if has_target:
                target.write_text("stock-original")
            for flag in ("UMOUNT_FAIL", "UMOUNT_STICKY"):
                mounted.write_text(f"bind {common_tgt} bind\n")
                out = run('baa_umount; echo "cleanup-rc=$?"', **{flag: str(common_tgt)})
                assert "cleanup-rc=1" in out, (has_target, flag, out)
                assert str(common_tgt) in mounted.read_text()
        # 机型卸载失败不能跳过 common 的独立清理。
        mounted.write_text(f"bind {target} bind\nbind {common_tgt} bind\n")
        out = run('baa_umount; echo "cleanup-rc=$?"', UMOUNT_FAIL=str(target))
        assert "cleanup-rc=1" in out, out
        assert str(target) in mounted.read_text()
        assert str(common_tgt) not in mounted.read_text()
        # 未识别机型：通用明文变体也不能被作为机型变体。
        (sandbox / "module/battery/baa/modes/normal_nocloud_plain.json").write_text("{\"test\":true}")
        out = run('cfg_get() { [ "$1" = baa_fmt ] && printf plain || printf "%s" "${2:-}"; }\n'
                  'baa_mode_file; echo "mode-rc=$?"', TEST_DEV="unknown")
        assert "mode-rc=1" in out, out


def baa_identity_change_case():
    with tempfile.TemporaryDirectory(prefix="baa-identity-") as raw:
        sandbox = Path(raw)
        source = (ROOT / "engine/lib/battery.sh").read_text()
        for directory in CHARGER_DIRS:
            source = source.replace(directory, str(sandbox) + directory)
        library = sandbox / "battery.sh"
        library.write_text(source)
        for directory in ("module/battery/baa/modes", "state", "log", "odm/etc/charger"):
            (sandbox / directory).mkdir(parents=True)
        (sandbox / "module/battery/baa/payload_BAA_config_haotian.json").write_text(PAYLOAD)
        target = sandbox / "odm/etc/charger/BAA_config_haotian.json"
        target.write_text("stock-original")
        calls = sandbox / "calls.log"
        calls.touch()
        (sandbox / "mounted").touch()
        env = dict(os.environ, SANDBOX=raw, TEST_LIBRARY=str(library), TEST_DEV="haotian", CALL_LOG=str(calls))

        def run(code):
            result = subprocess.run(["sh", "-c", PRELUDE + code], env=env, text=True,
                                    capture_output=True, timeout=10)
            assert result.returncode == 0, (result.stdout, result.stderr)
            return result.stdout

        record = sandbox / "state/baa_target"
        record.unlink(missing_ok=True)
        record.mkdir()
        out = run('baa_mount; echo rc=$?')
        assert "rc=1" in out, out
        assert not any(line.startswith("mount ") for line in calls.read_text().splitlines()), calls.read_text()
        record.rmdir()
        assert run('baa_mount; echo rc=$?').strip() == "rc=0"
        recorded = record.read_text()
        conflict = sandbox / "odm/etc/charger/BAA_config_dada.json"
        conflict.write_text("stock-original")
        (sandbox / "module/battery/baa/payload_BAA_config_dada.json").write_text(PAYLOAD)
        calls.write_text("")
        out = run('TEST_DEV=dada\nbaa_mount; echo rc=$?')
        assert "rc=1" in out, out
        assert record.read_text() == recorded
        assert not any(line.startswith("mount ") for line in calls.read_text().splitlines()), calls.read_text()
        calls.write_text("")
        out = run('TEST_DEV=unknown\nUMOUNT_FAIL="' + str(target) + '"\nbaa_umount; echo rc=$?')
        assert "rc=1" in out and record.read_text() == recorded, out
        calls.write_text("")
        out = run('TEST_DEV=unknown\nbaa_umount; echo rc=$?')
        assert f"umount {target}" in calls.read_text(), (out, calls.read_text())
        assert not (sandbox / "mounted").read_text()
        assert not (sandbox / "state/baa_target").exists()
        # 记录不能授予任意路径的卸载权限。
        outside = sandbox / "unrelated"
        outside.write_text("payload")
        (sandbox / "state/baa_target").write_text(str(outside))
        calls.write_text("")
        out = run('baa_umount; echo rc=$?')
        assert "rc=1" in out, out
        assert f"umount {outside}" not in calls.read_text()
        assert (sandbox / "state/baa_target").exists()


def pss_command_status_case():
    sb = Sandbox()
    try:
        out = sb.run(r'''
pm() { [ "$1" = disable ] && printf PowerSaveService > "$PSS_STATE" || : > "$PSS_STATE"; return 1; }
pss_disable; echo disable-rc=$?
echo owner=$(test -f "$BAT_STATE/pss_disabled_by_module" && echo 1 || echo 0)
pm() { : > "$PSS_STATE"; return 0; }
pss_enable; echo enable-rc=$?
echo restored=$(test -s "$PSS_STATE" && echo 0 || echo 1)
''')
        for expected in ("disable-rc=0", "owner=1", "enable-rc=0", "restored=1"):
            assert expected in out, out
        out = sb.run(r'''
pm() { printf PowerSaveService > "$PSS_STATE"; return 1; }
pss_state() { n=$(cat "$BAT_STATE/pss_reads" 2>/dev/null); n=$((n + 1)); echo "$n" > "$BAT_STATE/pss_reads"; [ "$n" -eq 2 ] && return 1; [ -s "$PSS_STATE" ] && echo disabled || echo enabled; }
pss_disable; echo unknown-rc=$?
echo pending=$(cat "$BAT_STATE/pss_disable_pending" 2>/dev/null)
printf enabled > "$BAT_STATE/pss_dynamic"
pm() { : > "$PSS_STATE"; return 0; }
pss_guard_soc 20 5 50; echo recover-rc=$?
echo retained=$(test -f "$BAT_STATE/pss_disable_pending" && echo 1 || echo 0)
echo restored=$(test -s "$PSS_STATE" && echo 0 || echo 1)
''')
        for expected in ("unknown-rc=1", "pending=issued", "recover-rc=0", "retained=0", "restored=1"):
            assert expected in out, out
    finally:
        sb.tmp.cleanup()


def fv_zero_case():
    sb = Sandbox()
    try:
        out = sb.run(r'''
tick 0 1 0 80 1 4400000; echo charge-rc=$?
echo held=$(test -f "$BGU_FV_HOLD" && echo 1 || echo 0)
tick 1 0 1 80 0 4300000; echo discharge-rc=$?
tick 2 0 0 80 0 4300000; echo idle-rc=$?
echo pending=$(test -f "$BGU_FV_PENDING" && echo 1 || echo 0)
''')
        for expected in ("charge-rc=1", "held=0", "discharge-rc=1", "idle-rc=1", "pending=1"):
            assert expected in out, out
        assert not (sb.state / "fv_default").exists()
        assert (sb.log / "battery.log").read_text().count("smart_fv 恢复缺少有效原值快照") == 1
    finally:
        sb.tmp.cleanup()


def fv_stale_case():
    sb = Sandbox()
    try:
        (sb.state / "fv_hold").write_text("1")
        (sb.state / "fv_restore_pending").write_text("1")
        (sb.state / "fv_default").write_text("0")
        out = sb.run(r'''
tick 0 1 0 80 0 4300000; echo stale-rc=$?
tick 1 0 0 80 0 4300000; echo idle-rc=$?
battery_restore; echo restore-rc=$?
echo held=$(test -f "$BGU_FV_HOLD" && echo 1 || echo 0)
echo pending=$(test -f "$BGU_FV_PENDING" && echo 1 || echo 0)
echo fv=$(cat "$BGU_SMART_FV")
''')
        for expected in ("stale-rc=1", "idle-rc=1", "restore-rc=1", "held=1", "pending=1", "fv=0"):
            assert expected in out, out
        # 缺少有效快照时保持待恢复标记；后来出现有效非零节点值再保存快照。
        out = sb.run('printf 4450000 > "$BGU_SMART_FV"; '
                     'tick 2 1 1 80 1 4400000; echo takeover-rc=$?; '
                     'tick 3 0 1 80 0 4300000; echo recover-rc=$?; '
                     'echo fv=$(cat "$BGU_SMART_FV"); echo held=$(test -f "$BGU_FV_HOLD" && echo 1 || echo 0)')
        assert "takeover-rc=0" in out and "recover-rc=0" in out, out
        assert "fv=4450000" in out and "held=0" in out, out
        assert (sb.state / "fv_default").read_text() == "4450000"
        assert sb.fv.read_text().strip() == "4450000"
    finally:
        sb.tmp.cleanup()


def fv_unreadable_snapshot_case():
    sb = Sandbox()
    try:
        (sb.state / "fv_hold").write_text("1")
        (sb.state / "fv_restore_pending").write_text("1")
        (sb.state / "fv_default").mkdir()
        out = sb.run(r'''
tick 0 1 0 80 0 4300000; echo tick-rc=$?
battery_restore; echo restore-rc=$?
echo held=$(test -f "$BGU_FV_HOLD" && echo 1 || echo 0)
echo pending=$(test -f "$BGU_FV_PENDING" && echo 1 || echo 0)
''')
        for expected in ("tick-rc=1", "restore-rc=1", "held=1", "pending=1"):
            assert expected in out, out
    finally:
        sb.tmp.cleanup()


def pss_backoff_case():
    for failure in ("PM_FAIL", "DUMPSYS_TRUNCATED"):
        sb = Sandbox()
        try:
            sb.write_cfg(pss_low_soc="20")
            out = sb.run(r'''
tick 0 1 0 15 0 3900000; echo initial-rc=$?
tick 1 0 0 15 0 3900000
tick 2 0 0 15 0 3900000
echo idle-dumpsys=$(grep -c '^dumpsys ' "$CALL_LOG" || true)
echo idle-pm=$(grep -c '^pm ' "$CALL_LOG" || true)
tick 60 0 0 15 0 3900000
echo retry-dumpsys=$(grep -c '^dumpsys ' "$CALL_LOG" || true)
tick 61 1 0 15 0 3900000
echo config-dumpsys=$(grep -c '^dumpsys ' "$CALL_LOG" || true)
tick 62 0 1 15 1 3900000
echo connection-dumpsys=$(grep -c '^dumpsys ' "$CALL_LOG" || true)
tick 63 0 0 50 1 3900000
echo high-dumpsys=$(grep -c '^dumpsys ' "$CALL_LOG" || true)
''', **{failure: "1"})
            reads = 2 if failure == "PM_FAIL" else 1
            for expected in ("initial-rc=1", f"idle-dumpsys={reads}", f"retry-dumpsys={2 * reads}",
                             f"config-dumpsys={3 * reads}", f"connection-dumpsys={4 * reads}",
                             f"high-dumpsys={4 * reads + 1}"):
                assert expected in out, (failure, out)
            assert f"idle-pm={1 if failure == 'PM_FAIL' else 0}" in out, out
        finally:
            sb.tmp.cleanup()
    sb = Sandbox()
    try:
        sb.write_cfg(pss_low_soc="20")
        out = sb.run(r'''
tick 0 1 0 15 0 3900000
PM_FAIL=0; export PM_FAIL
tick 59 0 0 15 0 3900000
echo early-owned=$(test -f "$BAT_STATE/pss_disabled_by_module" && echo 1 || echo 0)
tick 60 0 0 15 0 3900000
echo retry-owned=$(test -f "$BAT_STATE/pss_disabled_by_module" && echo 1 || echo 0)
echo retry-state=$(cat "$BAT_STATE/pss_dynamic")
''', PM_FAIL="1")
        for expected in ("early-owned=0", "retry-owned=1", "retry-state=disabled"):
            assert expected in out, out
    finally:
        sb.tmp.cleanup()
    sb = Sandbox()
    try:
        sb.write_cfg(pss_low_soc="0")
        sb.run('tick 0 1 0 15 0 3900000 || :\ntick 60 1 1 15 1 3900000 || :\n'
               'tick 120 0 0 15 1 3900000 || :', PM_FAIL="1")
        assert sb.count("dumpsys ") == 0, sb.calls()
        assert sb.count("pm ") == 0, sb.calls()
    finally:
        sb.tmp.cleanup()


def main():
    cases = {"baa": baa_recovery_case, "baa-identity": baa_identity_change_case,
             "pss-command-status": pss_command_status_case, "fv-zero": fv_zero_case,
             "fv-stale": fv_stale_case, "fv-unreadable": fv_unreadable_snapshot_case,
             "pss-backoff": pss_backoff_case}
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", nargs="*")
    args = parser.parse_args()
    for name in args.cases or cases:
        if name not in cases:
            parser.error(f"unknown case: {name}")
        cases[name]()
        print(f"ok {name}")
    print("battery recovery regression: PASS")


if __name__ == "__main__":
    main()
