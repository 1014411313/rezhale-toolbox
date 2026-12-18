#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import select
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "engine/xjctl.sh"
COMMON = ROOT / "k5/lib/common.sh"
BRIDGE_SNAPSHOT = BRIDGE.read_text()
COMMON_SNAPSHOT = COMMON.read_text()
FREEPPS_REASON = '本测试包未适配 FreePPS 二进制固定路径，能力暂不可用'
DANGEROUS = ("pm", "am", "mount", "umount", "dd", "su", "nsenter", "reboot", "kill",
             "busybox", "magisk", "ksud", "setprop", "dumpsys", "getprop", "blockdev")
SETTINGS = {
    "schema": 2,
    "enabled": True, "default_mode": "default", "charge_mode": False,
    "charge_level": "default", "sleep_level": "default", "time_start": 0,
    "time_end": 0, "time_level": "default", "game_mode": False,
    "game_level": "default", "game_apps": "com.example.app", "game_fps": 0,
    "game_bypass": False, "bypass_temp_on": 0, "bypass_temp_off": 0,
    "bypass_level": 0, "bypass_current": 0, "hyperos4": False,
    "power_on": True, "power_mode": "custom", "power_custom_w": 120,
}
ENV_STUB = r'''
DATA_DIR="$K5_TEST_ROOT/userdata"
CONFDIR="$DATA_DIR/config"
CACHE="$DATA_DIR/cache"
STATE="$DATA_DIR/state"
LOGDIR="$DATA_DIR/log"
BT_CONF="$DATA_DIR/battery/settings.conf"
BT_STATE="$DATA_DIR/battery/state"
mod_version() { echo test-fixture; }
js_line() { printf '%s\t%s\t%s\n' "$1" "$2" "$3"; }
js_emit() {
  awk -F'\t' '
    {
      if (NR > 1) printf ","
      v=$2
      if ($3 != "num") { gsub(/\\/, "\\\\", v); gsub(/"/, "\\\"", v); v="\"" v "\"" }
      printf "\"%s\":%s", $1, v
    }
    END { printf "\n" }
  ' ${1:+"$1"} | sed 's/^/{/; s/$/}/'
}
cfg_get() { case "$1" in rearscreen) echo "${K5_REARSCREEN:-0}" ;; *) echo "${2:-}" ;; esac; }
cfg_set() { printf '%s\t%s\n' "$1" "$2" >> "$K5_TEST_CFG_LOG"; }
'''


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise AssertionError(f"fixture replacement drift: {old!r} occurs {source.count(old)} times")
    return source.replace(old, new, 1)


def parser_only_common(source: str) -> str:
    functions = []
    for name in ('tc_json_get', 'tc_settings_valid'):
        matches = re.findall(r'^' + name + r'\(\) \{\n.*?^\}\n', source, re.M | re.S)
        if len(matches) != 1:
            raise AssertionError(f"common.sh pure configuration function drift: {name} count={len(matches)}")
        function = matches[0]
        if re.search(r'\b(?:' + '|'.join(DANGEROUS) + r')\b|/(?:sys|proc|data|odm)/|/dev/(?!null\b)', function):
            raise AssertionError(f"common.sh {name} contains non-configuration operations")
        functions.append(function)
    return '\n'.join(functions)


class BridgeRegression(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="k5-bridge-regression-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        os.chmod(self.root, 0o700)
        self.module = self.root / "module"
        self.engine = self.module / "engine"
        self.k5 = self.module / "core"
        self.cfg = self.k5 / "config"
        self.settings = self.cfg / "settings.json"
        self.battery = self.cfg / "battery.conf"
        self.calls = self.root / "k5.calls"
        self.danger = self.root / "danger.calls"
        self.fakebin = self.root / "bin"
        self.sh = shutil.which("sh")
        self.assertIsNotNone(self.sh)
        for path in (self.fakebin, self.root / "userdata/state", self.root / "userdata/config",
                     self.root / "userdata/cache", self.root / "userdata/log", self.k5 / "state"):
            path.mkdir(parents=True)

        source = replace_once(BRIDGE_SNAPSHOT,
                              'MODDIR=${MODDIR:-/data/adb/modules/rezhale_toolbox}',
                              f'MODDIR={shlex.quote(str(self.module))}')
        source = replace_once(source, '"/proc/$_pid/cmdline"',
                              '"$K5_TEST_ROOT/mock_proc/$_pid/cmdline"')
        source = replace_once(source, '"/proc/$1/stat"',
                              '"$K5_TEST_ROOT/mock_process_stats/$1/stat"')
        source = replace_once(source, '/proc/sys/kernel/random/boot_id',
                              '"$K5_TEST_ROOT/mock_boot_id"')
        write(self.root / 'mock_boot_id', 'fixture-boot\n')
        inspected = source.split('\n', 1)[1]
        self.assertIsNone(re.search(r'/(?:sys|proc|data|vendor|odm|mnt|sdcard|system)/|/dev/(?!null\b)', inspected),
                          "bridge gained an unremapped device path")
        self.assertIsNone(re.search(r'/(?:bin|usr)/', inspected),
                          "bridge gained an absolute executable bypass")
        self.xjctl = self.engine / "xjctl.sh"
        write(self.xjctl, source)
        syntax = subprocess.run([self.sh, '-n', str(self.xjctl)], text=True,
                                capture_output=True, timeout=10)
        self.assertEqual(syntax.returncode, 0, f'copied bridge syntax failure: {syntax.stderr}')
        common_parser = parser_only_common(COMMON_SNAPSHOT)
        write(self.k5 / "lib/common.sh", common_parser)
        write(self.k5 / "lib/battery.sh",
              'cfg_set() { printf \'%s\\t%s\\n\' "$1" "$2" >> "$K5_TEST_CFG_LOG"; }\n')
        guards = ''.join(
            f'{name}() {{ printf \'%s\\t%s\\n\' {shlex.quote(name)} "$*" >> "$K5_TEST_DANGER"; return 97; }}\n'
            for name in DANGEROUS)
        write(self.engine / "lib/env.sh", guards + ENV_STUB)
        write(self.engine / "lib/data.sh", 'data_read() { echo fixture=data; }\ndata_sysinfo() { :; }\ndata_detect() { :; }\n')
        write(self.engine / "lib/rear.sh", '''subscreen_supported_cached() { echo 1; }
rear_enable() { echo rear-on >> "$K5_TEST_REAR"; }
rear_stop() { :; }
rear_status() { echo off; }
rear_push_config() { printf '%s\\n' "${K5_REAR_PUSH_RC:-0}" >> "$K5_TEST_ROOT/rear.push"; return "${K5_REAR_PUSH_RC:-0}"; }
''')
        for name in ("dtbo", "diag", "diag_log", "selfcheck", "update"):
            write(self.engine / f"lib/{name}.sh",
                  f'printf \'%s\\n\' {shlex.quote(name)} >> "$K5_TEST_DANGER"\nreturn 97\n')
        controls = {
            "scripts/thermal_core.sh": "thermal", "scripts/charge_power.sh": "power",
            "scripts/battery/battery_unlock.sh": "unlock",
            "scripts/battery/battery_freepps.sh": "pps",
            "scripts/battery/battery_cloud.sh": "cloud",
        }
        self.allowed_scripts = [str(self.k5 / rel) for rel in controls]
        for rel, label in controls.items():
            pps_response = ''
            if label == 'pps':
                pps_response = '''case "$1" in
  status)
    _rc="${K5_TEST_PPS_STATUS_RC:-0}"
    if [ "$_rc" = 0 ]; then printf '%s' "$K5_TEST_PPS_PAYLOAD"; fi
    ;;
  on) _rc=1; printf '%s\\n' "$K5_TEST_PPS_REASON" >&2 ;;
esac
'''
            write(self.k5 / rel, '#!/bin/sh\n'
                  + f'printf \'%s\' {shlex.quote(label)} >> "$K5_TEST_LOG"\n'
                  + 'for arg do printf \'\\t%s\' "$arg" >> "$K5_TEST_LOG"; done\n'
                  + 'printf \'\\n\' >> "$K5_TEST_LOG"\n'
                  + '_rc="${K5_TEST_RC:-0}"\n' + pps_response
                  + f'printf \'%s\\t%s\\t%s\\n\' {shlex.quote(label)} "$1" "$_rc" >> "$K5_TEST_RC_LOG"\n'
                  + 'exit "$_rc"\n')
        for name in DANGEROUS:
            write(self.fakebin / name, f'#!{self.sh}\nprintf \'%s\\t%s\\n\' {shlex.quote(name)} "$*" >> "$K5_TEST_DANGER"\nexit 97\n')
            os.chmod(self.fakebin / name, 0o700)
        allowed = '|'.join(shlex.quote(path) for path in self.allowed_scripts)
        write(self.fakebin / "sh", f'#!{self.sh}\ncase "$1" in\n'
              + f'  {allowed}) exec {shlex.quote(self.sh)} "$@" ;;\n'
              + '  *) printf \'shell-rejected\\t%s\\n\' "$*" >> "$K5_TEST_DANGER"; exit 97 ;;\nesac\n')
        os.chmod(self.fakebin / "sh", 0o700)
        for name in ("dirname", "awk", "sed", "grep", "tail", "cut", "tr", "uname", "date",
                     "mkdir", "rmdir", "rm"):
            target = shutil.which(name)
            self.assertIsNotNone(target, f"required host utility missing: {name}")
            (self.fakebin / name).symlink_to(target)
        cp_path = shutil.which('cp')
        self.assertIsNotNone(cp_path)
        write(self.fakebin / 'cp', f'''#!{self.sh}
if [ -n "$K5_CP_NOTIFY" ]; then
  printf 'copy-paused\\n' > "$K5_CP_NOTIFY"
  read -r _resume < "$K5_CP_GATE"
fi
exec {shlex.quote(str(cp_path))} "$@"
''')
        os.chmod(self.fakebin / 'cp', 0o700)
        cat_path = shutil.which('cat')
        self.assertIsNotNone(cat_path)
        write(self.fakebin / 'cat', f'''#!{self.sh}
case "$1" in
  "$K5_TEST_ROOT"/mock_process_stats/*/stat)
    printf '123 (fixture) S'
    _i=1; while [ "$_i" -le 18 ]; do printf ' 0'; _i=$((_i + 1)); done
    printf ' 777\\n'
    ;;
  *) exec {shlex.quote(str(cat_path))} "$@" ;;
esac
''')
        os.chmod(self.fakebin / 'cat', 0o700)
        write(self.fakebin / 'sleep', f'''#!{self.sh}
if [ -n "$K5_LOCK_WAIT_NOTIFY" ]; then
  printf 'waiting\\n' > "$K5_LOCK_WAIT_NOTIFY"
  read -r _resume < "$K5_LOCK_WAIT_GATE"
fi
''')
        os.chmod(self.fakebin / 'sleep', 0o700)
        mv_path = shutil.which('mv')
        self.assertIsNotNone(mv_path)
        write(self.fakebin / 'mv', f'''#!{self.sh}
_dst=
for _arg do _dst=$_arg; done
case "$_dst" in
  */settings.json)
    _n=$(cat "$K5_SETTINGS_MV_COUNT" 2>/dev/null); case "$_n" in ''|*[!0-9]*) _n=0 ;; esac
    _n=$((_n + 1)); printf '%s\\n' "$_n" > "$K5_SETTINGS_MV_COUNT"
    if [ "$K5_FAIL_SETTINGS_MV" -gt 0 ] && [ "$_n" -eq "$K5_FAIL_SETTINGS_MV" ]; then exit 73; fi
    ;;
esac
exec {shlex.quote(str(mv_path))} "$@"
''')
        os.chmod(self.fakebin / 'mv', 0o700)
        self.env = {
            "PATH": str(self.fakebin), "HOME": str(self.root), "LC_ALL": "C",
            "K5_TEST_ROOT": str(self.root), "K5_TEST_LOG": str(self.calls),
            "K5_TEST_RC_LOG": str(self.root / 'k5.returncodes'),
            "K5_TEST_CFG_LOG": str(self.root / "cfg.calls"),
            "K5_TEST_DANGER": str(self.danger), "K5_TEST_REAR": str(self.root / "rear.calls"),
            "K5_FAIL_SETTINGS_MV": "0", "K5_SETTINGS_MV_COUNT": str(self.root / "settings.mv.count"),
            "K5_REARSCREEN": "0", "K5_REAR_PUSH_RC": "0",
            "K5_TEST_PPS_STATUS_RC": "0", "K5_TEST_PPS_REASON": FREEPPS_REASON,
            "K5_TEST_PPS_PAYLOAD": f'available=0\nreason={FREEPPS_REASON}\n',
        }
        self.save_settings(SETTINGS)
        self.save_battery()
        write(self.cfg / "current_mode", "default\n")
        self.addCleanup(self.assert_no_danger)

    def assert_no_danger(self) -> None:
        self.assertFalse(self.danger.exists(),
                         f"dangerous call recorded: {self.danger.read_text() if self.danger.exists() else ''}")

    def save_settings(self, values: dict) -> None:
        write(self.settings, json.dumps(values, indent=2) + '\n')

    def load_settings(self) -> dict:
        return json.loads(self.settings.read_text())

    def save_battery(self, *, dev: str = 'dada', unlock: int = 0, pss: int = 1,
                     freepps: int = 0) -> None:
        write(self.battery, f'unlock={unlock}\nfv_guard=1\npss_disable={pss}\npss_low_soc=0\npss_low_hyst=5\n'
              f'cycle_fake=\nbackup_dir={self.root}/backups\ncloud_guard=0\nfreepps={freepps}\n'
              f'power_limit=fast\nfast_w=120\nbaa_fmt=auto\ncg_min_write_gap=60\ncg_disc_min_sec=5\n'
              f'thermal_ceil=\ndev_code={dev}\n')

    def call(self, *args: str, expected: int | None = None, k5_rc: int = 0) -> subprocess.CompletedProcess:
        rc_log = Path(self.env['K5_TEST_RC_LOG'])
        previous = rc_log.read_text().splitlines() if rc_log.exists() else []
        result = subprocess.run([self.sh, str(self.xjctl), *args], text=True, capture_output=True,
                                env={**self.env, "K5_TEST_RC": str(k5_rc)}, cwd=self.root, timeout=10)
        entries = rc_log.read_text().splitlines() if rc_log.exists() else []
        for entry in entries[len(previous):]:
            control, command, actual_rc = entry.split('\t')
            expected_rc = str(k5_rc)
            if control == 'pps' and command == 'status':
                expected_rc = self.env['K5_TEST_PPS_STATUS_RC']
            elif control == 'pps' and command == 'on':
                expected_rc = '1'
            self.assertEqual(actual_rc, expected_rc)
        if expected is not None:
            self.assertEqual(result.returncode, expected,
                             f"argv={args}, stdout={result.stdout!r}, stderr={result.stderr!r}")
        self.assert_no_danger()
        return result

    def recorded(self) -> list[list[str]]:
        return [line.split('\t') for line in self.calls.read_text().splitlines()] if self.calls.exists() else []

    def status(self) -> dict:
        return json.loads(self.call('status', expected=0).stdout)

    def test_power_persisted_custom_boundaries(self) -> None:
        for watt in (5, 40, 119, 120):
            with self.subTest(watt=watt):
                self.save_settings({**SETTINGS, 'power_on': False, 'power_mode': 'inf', 'power_custom_w': 30})
                before = len(self.recorded())
                result = self.call('power', 'set', str(watt), expected=0)
                actual = self.load_settings()
                self.assertIs(actual['power_on'], True)
                self.assertEqual(actual['power_mode'], 'custom')
                self.assertEqual(actual['power_custom_w'], watt)
                self.assertEqual(actual, {**SETTINGS, 'power_custom_w': watt})
                self.assertIn(f'saved={watt}', result.stdout)
                self.assertEqual(self.recorded()[before:], [['power', 'apply']])
                self.assertEqual(self.call('power', 'get', expected=0).stdout.strip(), str(watt))

    def test_inf_is_explicit_fullspeed(self) -> None:
        self.call('power', 'set', 'inf', expected=0)
        actual = self.load_settings()
        self.assertIs(actual['power_on'], True)
        self.assertEqual(actual['power_mode'], 'inf')
        self.assertEqual(self.recorded(), [['power', 'apply']])
        self.assertEqual(self.call('power', 'get', expected=0).stdout.strip(), 'inf')

    def test_main_config_power_readback_ignores_stale_battery_fast(self) -> None:
        for mode, custom, expected in (('custom', 120, '120'), ('custom', 5, '5'), ('inf', 120, 'inf'),
                                       ('fast', 120, '40'), ('mid', 120, '25'), ('slow', 120, '10'),
                                       ('p90', 120, '90'), ('p67', 120, '67')):
            with self.subTest(mode=mode, custom=custom):
                self.save_settings({**SETTINGS, 'power_mode': mode, 'power_custom_w': custom})
                self.assertEqual(self.call('power', 'get', expected=0).stdout.strip(), expected)
                self.assertEqual(self.status()['power_tier'], expected)

    def test_120_negative_control_rejects_inf(self) -> None:
        good = self.call('power', 'get', expected=0).stdout.strip()
        self.assertEqual(good, '120')
        self.save_settings({**SETTINGS, 'power_mode': 'inf'})
        changed = self.call('power', 'get', expected=0).stdout.strip()
        with self.assertRaises(AssertionError):
            self.assertEqual(changed, '120')
        self.assertEqual(changed, 'inf')

    def test_rejects_out_of_range_and_nonintegers(self) -> None:
        for value in ('', '0', '4', '121', '-5', '5.0', 'abc', '999999999999999999999999999999'):
            with self.subTest(value=value):
                original = self.settings.read_bytes()
                before = self.recorded()
                result = self.call('power', 'set', value)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('saved=', result.stdout)
                self.assertEqual(self.settings.read_bytes(), original)
                self.assertEqual(self.recorded(), before)

    def test_status_dump_capability_and_pss_independent(self) -> None:
        for unlock, pss in ((0, 1), (1, 0)):
            with self.subTest(unlock=unlock, pss=pss):
                self.save_battery(unlock=unlock, pss=pss)
                status = self.status()
                self.assertEqual(status['backend'], 'k5')
                self.assertEqual(status['ready'], '1')
                self.assertEqual(status['battery_supported'], '1')
                self.assertEqual(status['unlock'], str(unlock))
                self.assertEqual(status['pss_disable'], str(pss))
        dump = self.call('setting', 'dump', expected=0).stdout
        self.assertIn('backend=k5', dump.splitlines())

    def test_empty_game_apps_is_legal_for_dump(self) -> None:
        self.save_settings({**SETTINGS, 'game_apps': ''})
        self.assertEqual(self.status()['ready'], '1')
        dump = self.call('setting', 'dump', expected=0).stdout.splitlines()
        self.assertIn('game_apps=', dump)
        self.assertIn('backend=k5', dump)

    def assert_lock_released(self) -> None:
        self.assertFalse((self.cfg / '.settings.lock').exists())
        self.assertFalse((self.cfg / '.settings.lock.reap').exists())
        self.assertFalse(list(self.cfg.glob('.settings.lock.stale.*')))
        self.assertFalse(list(self.cfg.glob('.settings.lock.release.*')))

    def make_lock(self, owner: str | None) -> Path:
        lock = self.cfg / '.settings.lock'
        lock.mkdir()
        if owner is not None:
            write(lock / 'owner', owner + '\n')
        return lock

    def test_stale_lock_recovery_boot_and_pid_identity(self) -> None:
        for owner in ('123|old-boot|777|old-token', '123|fixture-boot|778|reused-pid'):
            with self.subTest(owner=owner):
                self.make_lock(owner)
                self.call('setting', 'set', 'default_mode', 'level_1', expected=0)
                self.assertEqual(self.load_settings()['default_mode'], 'level_1')
                self.assert_lock_released()

    def test_live_and_empty_owner_not_stolen(self) -> None:
        for owner in ('123|fixture-boot|777|live-token', None):
            with self.subTest(owner=owner):
                lock = self.make_lock(owner)
                before = self.settings.read_bytes()
                notify = self.root / 'lock.notify'
                gate = self.root / 'lock.gate'
                os.mkfifo(notify)
                os.mkfifo(gate)
                notify_fd = os.open(notify, os.O_RDWR | os.O_NONBLOCK)
                gate_fd = os.open(gate, os.O_RDWR | os.O_NONBLOCK)
                process = subprocess.Popen([self.sh, str(self.xjctl), 'setting', 'set', 'default_mode', 'level_2'],
                                           cwd=self.root, env={**self.env, 'K5_LOCK_WAIT_NOTIFY': str(notify),
                                                               'K5_LOCK_WAIT_GATE': str(gate)},
                                           text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                try:
                    ready, _, _ = select.select([notify_fd], [], [], 10)
                    self.assertTrue(ready, 'writer did not wait for protected lock')
                    self.assertEqual(os.read(notify_fd, 4096), b'waiting\n')
                    self.assertEqual(self.settings.read_bytes(), before)
                    self.assertTrue(lock.is_dir())
                    self.assertEqual((lock / 'owner').read_text() if owner else None,
                                     owner + '\n' if owner else None)
                    if owner is not None:
                        (lock / 'owner').unlink()
                    lock.rmdir()
                    os.write(gate_fd, b'resume\n')
                    stdout, stderr = process.communicate(timeout=10)
                    self.assertEqual(process.returncode, 0, f'{stdout!r} {stderr!r}')
                    self.assertEqual(self.load_settings()['default_mode'], 'level_2')
                    self.assert_lock_released()
                finally:
                    if process.poll() is None:
                        process.terminate()
                        process.communicate(timeout=10)
                    os.close(notify_fd)
                    os.close(gate_fd)
                    notify.unlink()
                    gate.unlink()

    def test_concurrent_stale_recovery_preserves_both_writes(self) -> None:
        self.make_lock('123|old-boot|777|stale-token')
        processes = [subprocess.Popen([self.sh, str(self.xjctl), 'setting', 'set', key, value],
                                     cwd=self.root, env=self.env, text=True,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for key, value in (('default_mode', 'level_3'), ('enabled', 'false'))]
        try:
            for process in processes:
                stdout, stderr = process.communicate(timeout=15)
                self.assertEqual(process.returncode, 0, f'{stdout!r} {stderr!r}')
            actual = self.load_settings()
            self.assertEqual(actual['default_mode'], 'level_3')
            self.assertIs(actual['enabled'], False)
            self.assert_lock_released()
        finally:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                    process.communicate(timeout=10)

    def test_recovered_owner_identity_blocks_second_writer_until_release(self) -> None:
        lock = self.make_lock('123|old-boot|778|stale-token')
        before = self.settings.read_bytes()
        fds = {}
        for name in ('copy.notify', 'copy.gate', 'second.notify', 'second.gate'):
            path = self.root / name
            os.mkfifo(path)
            fds[name] = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        first = subprocess.Popen([self.sh, str(self.xjctl), 'setting', 'set', 'default_mode', 'level_4'],
                                 cwd=self.root, env={**self.env, 'K5_CP_NOTIFY': str(self.root / 'copy.notify'),
                                                     'K5_CP_GATE': str(self.root / 'copy.gate')},
                                 text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        second = None
        try:
            ready, _, _ = select.select([fds['copy.notify']], [], [], 10)
            self.assertTrue(ready, 'recovered writer did not reach protected copy')
            self.assertEqual(os.read(fds['copy.notify'], 4096), b'copy-paused\n')
            token = (lock / 'owner').read_text()
            self.assertEqual(token.strip().split('|')[1:3], ['fixture-boot', '777'])
            second = subprocess.Popen([self.sh, str(self.xjctl), 'setting', 'set', 'enabled', 'false'],
                                      cwd=self.root, env={**self.env, 'K5_LOCK_WAIT_NOTIFY': str(self.root / 'second.notify'),
                                                          'K5_LOCK_WAIT_GATE': str(self.root / 'second.gate')},
                                      text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            ready, _, _ = select.select([fds['second.notify']], [], [], 10)
            self.assertTrue(ready, 'second writer bypassed the live recovered owner')
            self.assertEqual(os.read(fds['second.notify'], 4096), b'waiting\n')
            self.assertEqual((lock / 'owner').read_text(), token)
            self.assertEqual(self.settings.read_bytes(), before)
            self.assertIsNone(second.poll())
            os.write(fds['copy.gate'], b'resume\n')
            stdout, stderr = first.communicate(timeout=10)
            self.assertEqual(first.returncode, 0, f'{stdout!r} {stderr!r}')
            self.assert_lock_released()
            os.write(fds['second.gate'], b'resume\n')
            stdout, stderr = second.communicate(timeout=10)
            self.assertEqual(second.returncode, 0, f'{stdout!r} {stderr!r}')
            self.assertEqual(self.load_settings()['default_mode'], 'level_4')
            self.assertIs(self.load_settings()['enabled'], False)
            self.assert_lock_released()
        finally:
            for process in (first, second):
                if process is not None and process.poll() is None:
                    process.terminate()
                    process.communicate(timeout=10)
            for fd in fds.values():
                os.close(fd)

    def test_lock_released_on_success_invalid_value_and_publish_failure(self) -> None:
        self.call('setting', 'set', 'enabled', 'false', expected=0)
        self.assert_lock_released()
        result = self.call('setting', 'set', 'default_mode', 'nonsense')
        self.assertNotEqual(result.returncode, 0)
        self.assert_lock_released()
        write(Path(self.env['K5_SETTINGS_MV_COUNT']), '0\n')
        self.env['K5_FAIL_SETTINGS_MV'] = '1'
        result = self.call('power', 'set', '120')
        self.assertNotEqual(result.returncode, 0)
        self.assert_lock_released()

    def test_freepps_legacy_enabled_config_does_not_report_available(self) -> None:
        self.save_battery(freepps=1)
        original = self.battery.read_bytes()
        status = self.status()
        self.assertEqual(status['freepps'], '0')
        self.assertEqual(status['freepps_supported'], '0')
        self.assertEqual(status['freepps_reason'], FREEPPS_REASON)
        self.assertEqual(status['battery_supported'], '1')
        self.assertEqual(status['ready'], '1')
        self.assertEqual(self.recorded(), [['pps', 'status']])
        self.assertEqual(self.battery.read_bytes(), original)

    def test_freepps_check_failure_preserves_other_capabilities(self) -> None:
        self.save_battery(freepps=1)
        original = self.battery.read_bytes()
        for scenario in ('failed', 'missing_fields', 'conflicting', 'missing'):
            with self.subTest(scenario=scenario):
                reason = 'FreePPS 状态检查失败，已按不可用处理'
                self.env['K5_TEST_PPS_STATUS_RC'] = '0'
                if scenario == 'failed':
                    self.env['K5_TEST_PPS_STATUS_RC'] = '7'
                elif scenario == 'missing_fields':
                    self.env['K5_TEST_PPS_PAYLOAD'] = 'available=0\n'
                elif scenario == 'conflicting':
                    self.env['K5_TEST_PPS_PAYLOAD'] = 'available=1\nreason=legacy-active\n'
                    reason = 'FreePPS 状态与本测试包的禁用策略冲突，已按不可用处理'
                else:
                    (self.k5 / 'scripts/battery/battery_freepps.sh').unlink()
                status = self.status()
                self.assertEqual(status['freepps'], '0')
                self.assertEqual(status['freepps_supported'], '0')
                self.assertEqual(status['freepps_reason'], reason)
                self.assertEqual(status['battery_supported'], '1')
                self.assertEqual(status['ready'], '1')
                self.assertEqual(self.battery.read_bytes(), original)

    def test_freepps_cli_status_and_on_forward_unavailable_response(self) -> None:
        self.save_battery(freepps=1)
        original = self.battery.read_bytes()
        status = self.call('battery', 'pps', 'status', expected=0)
        self.assertEqual(status.stdout, f'available=0\nreason={FREEPPS_REASON}\n')
        self.assertEqual(status.stderr, '')
        rejected = self.call('battery', 'pps', 'on', expected=1)
        self.assertEqual(rejected.stdout, '')
        self.assertEqual(rejected.stderr, FREEPPS_REASON + '\n')
        self.assertEqual(self.recorded(), [['pps', 'status'], ['pps', 'on']])
        self.assertEqual(self.battery.read_bytes(), original)

    def test_rear_set_saves_when_disabled(self) -> None:
        self.env['K5_REARSCREEN'] = '0'
        self.env['K5_REAR_PUSH_RC'] = '0'
        cfg_log = Path(self.env['K5_TEST_CFG_LOG'])
        if cfg_log.exists():
            cfg_log.unlink()
        result = self.call('rear', 'set', 'fields=cap,temp', expected=0)
        self.assertEqual(result.stdout, '')
        self.assertEqual(cfg_log.read_text().splitlines(), ['rear_fields\tcap,temp'])
        self.assertFalse((self.root / 'rear.push').exists())

    def test_rear_set_propagates_enabled_push_failure(self) -> None:
        self.env['K5_REARSCREEN'] = '1'
        self.env['K5_REAR_PUSH_RC'] = '7'
        cfg_log = Path(self.env['K5_TEST_CFG_LOG'])
        if cfg_log.exists():
            cfg_log.unlink()
        result = self.call('rear', 'set', 'fields=cap,temp')
        self.assertEqual(result.returncode, 7,
                         f'expected rear push failure propagation; stdout={result.stdout!r}; stderr={result.stderr!r}')
        self.assertEqual(result.stdout, '')
        self.assertEqual(cfg_log.read_text().splitlines(), ['rear_fields\tcap,temp'])
        self.assertEqual((self.root / 'rear.push').read_text().splitlines(), ['7'])

    def test_unknown_battery_leaves_thermal_and_rear_usable(self) -> None:
        self.save_battery(dev='unsupported')
        status = self.status()
        self.assertEqual(status['ready'], '1')
        self.assertEqual(status['battery_supported'], '0')
        self.assertEqual(status['rearscreen_supported'], '1')
        before = len(self.recorded())
        self.call('thermal', 'set', 'level_2', expected=0)
        self.assertEqual(self.load_settings()['default_mode'], 'level_2')
        self.assertEqual(self.recorded()[before:], [['thermal', str(self.k5), 'tick']])
        self.call('rear', 'on', expected=0)
        self.assertEqual((self.root / 'rear.calls').read_text(), 'rear-on\n')

    def test_legal_settings_read_write_preserve_other_fields(self) -> None:
        for key, value, stored in (('enabled', 'false', False), ('default_mode', 'level_3', 'level_3'),
                                    ('time_start', '23', 23), ('game_apps', 'com.example.game', 'com.example.game')):
            with self.subTest(key=key):
                self.save_settings(SETTINGS)
                self.call('setting', 'set', key, value, expected=0)
                self.assertEqual(self.load_settings(), {**SETTINGS, key: stored})
                actual = self.call('setting', 'get', key, expected=0).stdout.strip().strip('"')
                self.assertEqual(actual, value)

    def test_numeric_settings_normalize_leading_zeroes_to_json_integers(self) -> None:
        for key, supplied, expected in (('game_fps', '060', 60), ('bypass_level', '080', 80)):
            with self.subTest(key=key):
                self.save_settings(SETTINGS)
                self.call('setting', 'set', key, supplied, expected=0)
                actual = self.load_settings()
                self.assertEqual(actual, {**SETTINGS, key: expected})
                self.assertIs(type(actual[key]), int)
                self.assert_lock_released()

    def test_invalid_setting_values_preserve_original(self) -> None:
        cases = (('default_mode', 'nonsense'), ('power_mode', 'nonsense'),
                 ('time_start', '999'), ('game_fps', 'nope'), ('bypass_level', '-1'),
                 ('game_apps', 'com.example.good\ncom.example.injected'))
        for key, value in cases:
            with self.subTest(key=key):
                self.save_settings(SETTINGS)
                original = self.settings.read_bytes()
                before = self.recorded()
                result = self.call('setting', 'set', key, value)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.settings.read_bytes(), original)
                self.assertEqual(self.recorded(), before)

    def test_power_configuration_publish_is_atomic(self) -> None:
        initial = {**SETTINGS, 'power_on': False, 'power_mode': 'inf', 'power_custom_w': 30}
        for fail_at in (1, 2):
            with self.subTest(fail_at=fail_at):
                self.save_settings(initial)
                original = self.settings.read_bytes()
                count_file = Path(self.env['K5_SETTINGS_MV_COUNT'])
                write(count_file, '0\n')
                self.env['K5_FAIL_SETTINGS_MV'] = str(fail_at)
                before = self.recorded()
                result = self.call('power', 'set', '120')
                count = int(count_file.read_text())
                if fail_at == 1 or result.returncode != 0:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn('saved=', result.stdout)
                    self.assertEqual(self.settings.read_bytes(), original,
                                     'failed publish left power_on/mode/custom_w partially changed')
                    self.assertEqual(self.recorded(), before)
                else:
                    self.assertEqual(result.returncode, 0)
                    self.assertEqual(count, 1, 'power configuration used multiple publish transactions')
                    self.assertEqual(self.load_settings(), {**initial, 'power_on': True,
                                                           'power_mode': 'custom', 'power_custom_w': 120})
        self.env['K5_FAIL_SETTINGS_MV'] = '0'

    def test_invalid_json_mutations_fail_and_preserve_original(self) -> None:
        good = json.dumps(SETTINGS, indent=2) + '\n'
        malformed = ('{ invalid json\n', good.rstrip()[:-1] + '\n', good.replace('\n}', ',\n}'),
                     good.replace('"enabled": true,', '"enabled": true,\n  "enabled": false,'))
        for index, text in enumerate(malformed):
            for args in (('setting', 'set', 'default_mode', 'level_1'), ('power', 'set', '120')):
                with self.subTest(malformed=index, args=args):
                    self.settings.write_text(text)
                    before = self.recorded()
                    result = self.call(*args)
                    self.assertNotEqual(result.returncode, 0, f'invalid JSON accepted: {result.stdout!r}')
                    self.assertNotIn('saved=', result.stdout)
                    self.assertEqual(self.settings.read_text(), text)
                    self.assertEqual(self.recorded(), before)

    def test_invalid_json_status_not_ready_and_dump_not_success(self) -> None:
        self.settings.write_text('{ invalid json\n')
        self.assertEqual(self.status()['ready'], '0')
        self.assertNotEqual(self.call('setting', 'dump').returncode, 0)

    def test_supported_battery_corrupt_config_is_not_capability_absence(self) -> None:
        write(self.battery, 'dev_code=dada\nunlock=bad\n')
        status = self.status()
        self.assertEqual(status['battery_supported'], '1')
        self.assertEqual(status['ready'], '0')

    def test_downstream_failure_propagates_without_success_message(self) -> None:
        cases = (
            (('power', 'set', '120'), ['power', 'apply']),
            (('power', 'status'), ['power', 'status']),
            (('power', 'restore'), ['power', 'off']),
            (('thermal', 'set', 'level_1'), ['thermal', str(self.k5), 'tick']),
            (('thermal', 'status'), ['thermal', str(self.k5), 'status']),
            (('battery', 'unlock', 'off'), ['unlock', 'off']),
            (('battery', 'pss', 'on'), ['unlock', 'pssguard', 'on']),
            (('battery', 'pps', 'restore'), ['pps', 'restore']),
            (('battery', 'cloud', 'on'), ['cloud', 'on']),
            (('battery', 'cycle', '123'), ['unlock', 'cycle', '123']),
            (('apply',), ['thermal', str(self.k5), 'tick']),
        )
        for args, argv in cases:
            with self.subTest(args=args):
                self.save_settings(SETTINGS)
                before = len(self.recorded())
                result = self.call(*args, expected=7, k5_rc=7)
                self.assertNotIn('saved=', result.stdout)
                self.assertEqual(self.recorded()[before:], [argv])

    def test_legacy_controls_rejected_without_writes_or_calls(self) -> None:
        cases = (('thermal', 'gov', 'on'), ('battery', 'joyose', 'on'), ('battery', 'cutoff', 'on'),
                 ('battery', 'volt', '4500'), ('battery', 'apl', 'on'),
                 *(('setting', 'set', key, 'true') for key in ('charge_gov', 'joyose_clean', 'charge_cutoff',
                                                            'charge_cutoff_ma', 'term_v', 'apl_enable')))
        for args in cases:
            with self.subTest(args=args):
                original = self.settings.read_bytes(), self.battery.read_bytes()
                before = self.recorded()
                result = self.call(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('saved=', result.stdout)
                self.assertEqual((self.settings.read_bytes(), self.battery.read_bytes()), original)
                self.assertEqual(self.recorded(), before)


if __name__ == '__main__':
    print('bridge sha256=' + hashlib.sha256(BRIDGE_SNAPSHOT.encode()).hexdigest(), flush=True)
    print('common sha256=' + hashlib.sha256(COMMON_SNAPSHOT.encode()).hexdigest(), flush=True)
    unittest.main(verbosity=2)
