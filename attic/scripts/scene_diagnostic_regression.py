#!/usr/bin/env python3
"""档位决策诊断隔离回归；真实函数仅操作临时节点与日志。"""
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SOURCE_PATH = os.environ.get("PATH", "")
_FIXTURE_ROOTS = []


def register_fixture_root(root):
    root = Path(os.path.abspath(root))
    if root.is_symlink() or not root.is_dir():
        raise AssertionError(f"invalid fixture root: {root}")
    _FIXTURE_ROOTS.append(root)


def fixture_path(root):
    root = Path(root)
    path = root / ".test-tools"
    if path.is_symlink() or path.exists():
        raise AssertionError(f"unsafe fixture PATH already exists: {path}")
    path.mkdir()
    commands = "sh cat cksum date grep readlink tr cut sed awk wc cp mv rm mkdir sleep head tail sort dirname basename find stat chmod cmp od touch mktemp sha256sum env xargs expr id ps uname tee rmdir timeout flock printf".split()
    for name in commands:
        source = shutil.which(name, path=_SOURCE_PATH)
        if source is None:
            continue
        source = Path(source).resolve(strict=True)
        target = path / name
        if target.is_symlink() or target.exists():
            raise AssertionError(f"fixture PATH target already exists: {target}")
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o700)
        with source.open("rb") as src, os.fdopen(fd, "wb") as dst:
            shutil.copyfileobj(src, dst)
        os.chmod(target, stat.S_IMODE(source.stat().st_mode))
    for name in ("sh", "cat", "cp", "grep", "readlink", "tr", "wc"):
        if not (path / name).is_file() or (path / name).is_symlink():
            raise AssertionError(f"required fixture command missing: {name}")
    return path


def safe_write_text(path, data, encoding=None, errors=None, newline=None):
    path = Path(os.path.abspath(path))
    for root in _FIXTURE_ROOTS:
        try:
            relative = path.relative_to(root)
        except ValueError:
            continue
        current = root
        if current.is_symlink():
            raise AssertionError(f"fixture root is a symlink: {current}")
        for part in relative.parts[:-1]:
            current = current / part
            if current.is_symlink():
                raise AssertionError(f"fixture parent is a symlink: {current}")
        if path.is_symlink():
            raise AssertionError(f"fixture target is a symlink: {path}")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o666)
        with os.fdopen(fd, "w", encoding=encoding, errors=errors, newline=newline) as stream:
            return stream.write(data)
    raise AssertionError(f"fixture write outside registered temporary roots: {path}")


def assert_no_fixture_symlinks(root):
    for path in Path(root).rglob("*"):
        if path.is_symlink():
            raise AssertionError(f"fixture symlink would be executed: {path} -> {os.readlink(path)}")


Path.write_text = safe_write_text


def copy_fixture_binary(source, target):
    source = Path(source).resolve(strict=True)
    target = Path(target)
    if target.is_symlink() or target.exists():
        raise AssertionError(f"fixture executable already exists: {target}")
    if not stat.S_ISREG(source.stat().st_mode):
        raise AssertionError(f"fixture executable source is not regular: {source}")
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o700)
    with source.open("rb") as src, os.fdopen(fd, "wb") as dst:
        shutil.copyfileobj(src, dst)
    os.chmod(target, stat.S_IMODE(source.stat().st_mode))
    if target.is_symlink() or not stat.S_ISREG(target.lstat().st_mode):
        raise AssertionError(f"unsafe fixture executable: {target}")


def function(name):
    source = (ROOT / "engine/xjdaemon.sh").read_text()
    return re.search(rf"^{name}\(\) \{{\n.*?^\}}", source, re.M | re.S).group(0)


class SceneDiagnosticRegression(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="xj-scene-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        register_fixture_root(self.base)
        self.tools = fixture_path(self.base)
        for name in ("log", "conf", "state", "nodes/usb", "nodes/wireless", "mod"):
            (self.base / name).mkdir(parents=True)
        (self.base / "conf/current_mode").write_text("level_3")

    def shell(self, code):
        env = dict(os.environ, ROOT=str(ROOT), SB=str(self.base), PATH=str(self.tools))
        assert_no_fixture_symlinks(self.base)
        result = subprocess.run(["sh", "-c", '''
LOGDIR="$SB/log"; CONFDIR="$SB/conf"; STATE="$SB/state"; BT_STATE="$SB/state"; MODDIR="$SB/mod"
XJ_NOW=100; XJ_CONFIG_SIGNATURE=first; XJ_READONLY=0
IS_CHARGING=1; BAT_TEMP=370; BAT_TEMP_VALID=1; MTK_MODE=0
USB_CONNECTED=1; WIRELESS_CONNECTED=0
USB_PRESENT_RAW=1; USB_ONLINE_RAW=1; WIRELESS_PRESENT_RAW=0; WIRELESS_ONLINE_RAW=0
json_get() { case "$1" in default_mode) echo unlimited;; charge_mode) echo false;; *) echo "${2:-}";; esac; }
. "$ROOT/engine/lib/diag_log.sh"
''' + code], env=env, capture_output=True, text=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def events(self):
        log = self.base / "log/diag_charge.log"
        return [line for line in log.read_text().splitlines() if "event=scene" in line]

    def test_reason_fields_dedup_and_heartbeat(self):
        self.shell('''
diag_scene_tick charge_disabled unlimited unlimited unlimited 0
XJ_NOW=101; BAT_TEMP=371
diag_scene_tick charge_disabled unlimited unlimited unlimited 0
XJ_NOW=159
diag_scene_tick charge_disabled unlimited unlimited unlimited 0
XJ_NOW=160
diag_scene_tick charge_disabled unlimited unlimited unlimited 0
''')
        rows = self.events()
        self.assertEqual(len(rows), 2, rows)
        self.assertRegex(rows[0], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d event=scene ")
        for field in ("reason=charge_disabled", "selected=unlimited", "pre_guard=unlimited", "guarded=unlimited", "mode=level_3", "apply_rc=0", "usb_present=1", "usb_online=1", "wireless_present=0", "wireless_online=0", "charging=1", "temp_valid=1", "mtk=0", "default_mode=unlimited", "charge_mode=false"):
            self.assertIn(field, rows[0])
        self.assertIn("temp_0.1C=371", rows[1])
        self.assertRegex(rows[0], r"cfg_sig=\d+")

    def test_raw_connection_config_and_sensor_changes_emit(self):
        self.shell('''
diag_scene_tick charge_disabled unlimited unlimited unlimited 0
USB_ONLINE_RAW=0; XJ_NOW=101
diag_scene_tick charge_disabled unlimited unlimited unlimited 0
BAT_TEMP_VALID=0; XJ_NOW=102
diag_scene_tick charge_disabled unlimited unlimited default 0
XJ_CONFIG_SIGNATURE=second; XJ_NOW=103
diag_scene_tick charge_disabled unlimited unlimited default 0
''')
        rows = self.events()
        self.assertEqual(len(rows), 4, rows)
        self.assertIn("usb_online=0", rows[1])
        self.assertIn("temp_valid=0", rows[2])
        self.assertIn("guarded=default", rows[2])
        signatures = [re.search(r"cfg_sig=(\d+)", row).group(1) for row in rows]
        self.assertNotEqual(signatures[2], signatures[3])

    def test_missing_inputs_and_failed_log_do_not_escape(self):
        self.shell('''
unset USB_PRESENT_RAW USB_ONLINE_RAW WIRELESS_PRESENT_RAW WIRELESS_ONLINE_RAW BAT_TEMP_VALID MTK_MODE
diag_scene_tick charge_disabled unlimited unlimited default 1
''')
        row = self.events()[0]
        self.assertIn("usb_present=-", row)
        self.assertIn("temp_valid=-", row)
        self.assertIn("apply_rc=1", row)

    def test_failed_write_retry_is_independent_of_changing_key(self):
        out = self.shell('''
LOGDIR="$SB/missing/parent"
date() { echo attempt >> "$STATE/attempts"; command date "$@"; }
XJ_NOW=100; USB_ONLINE_RAW=0; diag_scene_tick charge unlimited level_4 level_4 0
XJ_NOW=101; USB_ONLINE_RAW=1; diag_scene_tick charge unlimited level_4 level_4 0
XJ_NOW=159; USB_ONLINE_RAW=0; diag_scene_tick charge unlimited level_4 level_4 0
XJ_NOW=160; USB_ONLINE_RAW=1; diag_scene_tick charge unlimited level_4 level_4 0
wc -l < "$STATE/attempts"
''')
        self.assertEqual(out.strip(), "2")

    def test_readonly_and_single_line_values(self):
        self.shell('''
XJ_READONLY=1
diag_scene_tick charge_disabled unlimited unlimited default 0
[ ! -e "$LOGDIR/diag_charge.log" ] || exit 1
XJ_READONLY=0
USB_PRESENT_RAW='1
injected=1'
diag_scene_tick charge_disabled unlimited unlimited default 0
''')
        rows = (self.base / "log/diag_charge.log").read_text().splitlines()
        self.assertEqual(len(rows), 1, rows)
        self.assertIn("usb_present=invalid", rows[0])
        self.assertNotIn("injected=1", rows[0])

    def test_stable_ticks_do_not_repeat_config_reads_or_commands(self):
        out = self.shell('''
json_get() { echo config >> "$STATE/work"; echo "${2:-}"; }
cksum() { echo checksum >> "$STATE/work"; command cksum; }
date() { echo date >> "$STATE/work"; command date "$@"; }
wc() { echo size >> "$STATE/work"; command wc "$@"; }
diag_scene_tick charge_disabled unlimited unlimited unlimited 0
before=$(command wc -l < "$STATE/work")
XJ_NOW=101
i=0; while [ "$i" -lt 100 ]; do
  BAT_TEMP=$((370 + i))
  diag_scene_tick charge_disabled unlimited unlimited unlimited 0
  i=$((i + 1))
done
after=$(command wc -l < "$STATE/work")
printf '%s|%s' "$before" "$after"
''')
        before, after = out.split("|")
        self.assertEqual(before, after)
        self.assertEqual(len(self.events()), 1)

    def test_existing_protocol_rows_and_retention(self):
        self.shell('''
DIAG_USB_SUPPLY="$SB/nodes/usb"; DIAG_QCOM_SUPPLY="$SB/nodes/qcom"; DIAG_CHARGER_COMMON="$SB/nodes/common"
printf '1\n' > "$DIAG_USB_SUPPLY/online"
_m=level_3; BAT_CUR=3000000
diag_charge_tick
diag_scene_tick charge_disabled unlimited unlimited unlimited 0
diag_charge_tick
. "$ROOT/engine/lib/retention.sh"
printf '2000-01-01 00:00:00 event=scene old=1\n' >> "$LOGDIR/diag_charge.log"
retention_trim_lines "$LOGDIR/diag_charge.log" '2026-01-01 00:00:00'
''')
        rows = (self.base / "log/diag_charge.log").read_text().splitlines()
        self.assertEqual(len(rows), 2, rows)
        self.assertIn("charging=1 mode=level_3", rows[0])
        self.assertIn("event=scene", rows[1])

    def test_sample_columns_and_real_log_collection_remain_compatible(self):
        library = self.base / "mapped_diag_log.sh"
        library.write_text((ROOT / "engine/lib/diag_log.sh").read_text().replace("/sys/", str(self.base / "sys") + "/"))
        source = (ROOT / "engine/lib/diag.sh").read_text()
        start = source.index('  _n=0' + chr(10) + '  for _f in "$LOGDIR"/*; do')
        end = source.index(chr(10) + '  done', start) + len(chr(10) + '  done')
        copy_logs = source[start:end] + chr(10)
        self.shell('''
. "$SB/mapped_diag_log.sh"
BAT_CAP=50; BAT_CUR=3000000; BAT_VOLT=4000000
DIAG_BUF_MAX=1
diag_scene_tick charge_disabled unlimited unlimited unlimited 0
diag_log_tick
_stage="$SB/stage"; mkdir -p "$_stage/log"
''' + copy_logs + '''
cmp -s "$LOGDIR/diag_charge.log" "$_stage/log/diag_charge.log"
''')
        samples = (self.base / "log/diag_samples.log").read_text().splitlines()
        self.assertEqual(len(next(row for row in samples if row.startswith("# soc ")).split()), 14)
        data = [row for row in samples if row and not row.startswith("#")]
        self.assertEqual(len(data), 1)
        self.assertEqual(len(data[0].split()), 13)
        self.assertIn("event=scene", (self.base / "stage/log/diag_charge.log").read_text())

    def test_connection_raw_values_do_not_change_effective_state(self):
        nodes = self.base / "nodes"
        (nodes / "usb/present").write_text("0\n")
        (nodes / "usb/online").write_text("1\n")
        (nodes / "wireless/present").write_text("0\n")
        raw = function("connection_read").replace("/sys/class/power_supply", str(nodes))
        out = self.shell(raw + '''
connection_read
printf '%s|%s|%s|%s|%s|%s\n' "$USB_PRESENT_RAW" "$USB_ONLINE_RAW" "$WIRELESS_PRESENT_RAW" "$WIRELESS_ONLINE_RAW" "$USB_CONNECTED" "$WIRELESS_CONNECTED"
''')
        self.assertEqual(out, "0|1|0|-|1|0\n")

    def run_tick(self, extra="", record=True, invoke=True):
        script = '''
THERMAL_DAEMON=test; THERMAL_PATH="$CONFDIR"; TICK_N=0; FG_INTERVAL=10; BT_GUARDS_EXTERNAL=1
runtime_now() { :; }; runtime_config_refresh() { XJ_CONFIG_CHANGED=0; }
sample() { BAT_CAP=50; BAT_STATUS=Charging; BAT_CUR=3000000; BAT_VOLT=4000000; }
connection_read() { XJ_CONNECTION_CHANGED=0; }
hitemp_guard() { :; }; hyperos_keepalive() { :; }; retention_tick() { :; }
screen_on() { return 0; }; bypass_decide() { echo 0; }; is_gaming() { return 1; }; foreground_pkg() { echo test.game; }
apl_level_temp_c() { :; }; valid_mode() { return 0; }; guard_apply() { echo "$1"; }
apply_fps() { :; }; apply_default() { printf default > "$CONFDIR/current_mode"; }
apply_conf_mode() { printf '%s' "$1" > "$CONFDIR/current_mode"; }
src_for_mode() { echo "$SB/thermal"; }
power_apply() { echo "$1" >> "$STATE/power.calls"; }; effective_tier() { echo inf; }
power_restore() { :; }; diag_charge_tick() { :; }; apl_state_load() { :; }; apl_tick() { :; }
rear_tick() { :; }; rear_stop() { :; }; publish_tick() { :; }; release_charge() { :; }
battery_suspend() { :; }; update_status() { :; }; write_status_json() { :; }
apply_bypass() { printf bypass > "$CONFDIR/current_mode"; }
'''
        if not record:
            script += "diag_scene_tick() { :; }\n"
        (self.base / "thermal").write_text("x" * 600)
        invocation = '\nrun_tick; rc=$?; echo rc=$rc; cat "$CONFDIR/current_mode"\n' if invoke else "\n"
        return self.shell(script + function("run_tick") + "\n" + extra + invocation)

    def test_tick_failures_propagate_after_required_cleanup(self):
        for step, rc in (("apl_tick", 8), ("power_apply", 9)):
            for thermal_rc in (0, 7):
                for diagnostic_rc in (0, 6):
                    with self.subTest(step=step, thermal_rc=thermal_rc, diagnostic_rc=diagnostic_rc):
                        calls = self.base / "state/callbacks"
                        calls.unlink(missing_ok=True)
                        extra = f'''
BT_GUARDS_EXTERNAL=0; TICK_N=11
apply_conf_mode() {{ printf unlimited > "$CONFDIR/current_mode"; return {thermal_rc}; }}
apl_state_load() {{ :; }}
apl_tick() {{ echo apl >> "$STATE/callbacks"; return {rc if step == 'apl_tick' else 0}; }}
power_apply() {{ echo power >> "$STATE/callbacks"; return {rc if step == 'power_apply' else 0}; }}
power_restore() {{ :; }}
battery_guard_tick() {{ echo battery >> "$STATE/callbacks"; return 4; }}
rear_tick() {{ echo rear >> "$STATE/callbacks"; return 5; }}
publish_tick() {{ echo publish >> "$STATE/callbacks"; return 3; }}
update_module_desc() {{ echo desc >> "$STATE/callbacks"; return 2; }}
diag_scene_tick() {{ printf '%s\\n' "$5" >> "$STATE/callbacks"; return {diagnostic_rc}; }}
diag_charge_tick() {{ return {diagnostic_rc}; }}
'''
                        if step == "apl_tick":
                            extra += 'printf 20000 > "$STATE/apl_target_ma"; printf 1 > "$STATE/apl_urgent"\n'
                        out = self.run_tick(extra)
                        self.assertEqual(out, f"rc={thermal_rc or rc}\nunlimited")
                        rows = calls.read_text().splitlines()
                        self.assertEqual(rows[0], str(thermal_rc), rows)
                        self.assertEqual(rows[-4:], ["battery", "rear", "publish", "desc"], rows)
                        if step == "apl_tick":
                            self.assertNotIn("power", rows)

    def test_disconnect_updates_persisted_apl_and_replug_warms_up(self):
        callbacks = '''
apl_state_load() {
  apl_prev_uon=0
  [ ! -f "$STATE/apl_state" ] || read -r apl_prev_uon < "$STATE/apl_state"
}
apl_tick() {
  apl_state_load
  if [ "$USB_CONNECTED" = 0 ]; then
    apl_prev_uon=0
  else
    [ "$apl_prev_uon" = 1 ] || echo warm >> "$STATE/warm.calls"
    apl_prev_uon=1
    printf 12000 > "$STATE/apl_target_ma"
  fi
  printf '%s\n' "$apl_prev_uon" > "$STATE/apl_state"
}
'''
        out = self.run_tick(callbacks + '''
run_tick || exit 1
USB_CONNECTED=0; IS_CHARGING=0; BAT_TEMP_VALID=0
run_tick || exit 1
[ "$(cat "$STATE/apl_state")" = 0 ] || exit 20
USB_CONNECTED=1; IS_CHARGING=1; BAT_TEMP_VALID=1
run_tick || exit 1
''', invoke=False)
        self.assertEqual(out, "")
        self.assertEqual((self.base / "state/warm.calls").read_text(), "warm\nwarm\n")
        self.assertEqual((self.base / "state/apl_state").read_text(), "1\n")

    def test_disconnect_and_replug_across_shell_restarts(self):
        callbacks = '''
apl_tick() {
  previous=0
  [ ! -f "$STATE/apl_state" ] || read -r previous < "$STATE/apl_state"
  if [ "$USB_CONNECTED" = 0 ]; then
    echo 0 > "$STATE/apl_state"
  else
    [ "$previous" = 1 ] || echo warm >> "$STATE/warm.calls"
    echo 1 > "$STATE/apl_state"
  fi
}
'''
        self.run_tick(callbacks)
        self.assertEqual((self.base / "state/apl_state").read_text(), "1\n")
        self.run_tick(callbacks + 'USB_CONNECTED=0; IS_CHARGING=0; BAT_TEMP_VALID=0')
        self.assertEqual((self.base / "state/apl_state").read_text(), "0\n")
        self.run_tick(callbacks)
        self.assertEqual((self.base / "state/warm.calls").read_text(), "warm\nwarm\n")

    def test_apl_failure_restores_only_owned_nodes_and_preserves_retry(self):
        for active in (0, 1):
            for restore_rc in (0, 9):
                for thermal_rc in (0, 7):
                    with self.subTest(active=active, restore_rc=restore_rc, thermal_rc=thermal_rc):
                        calls = self.base / "state/recovery.calls"
                        calls.unlink(missing_ok=True)
                        extra = f'''
XJ_POWER_ACTIVE={active}; BT_GUARDS_EXTERNAL=0
apply_conf_mode() {{ return {thermal_rc}; }}
apl_tick() {{ rm -f "$STATE/apl_target_ma"; return 8; }}
power_apply() {{ echo power >> "$STATE/recovery.calls"; }}
power_restore() {{ echo restore >> "$STATE/recovery.calls"; return {restore_rc}; }}
battery_guard_tick() {{ echo battery >> "$STATE/recovery.calls"; }}
rear_tick() {{ echo rear >> "$STATE/recovery.calls"; }}
publish_tick() {{ echo publish >> "$STATE/recovery.calls"; }}
run_tick; rc=$?
printf '%s|%s' "$rc" "$XJ_POWER_ACTIVE"
'''
                        out = self.run_tick(extra, invoke=False)
                        self.assertEqual(out, f"{thermal_rc or (restore_rc if active else 0) or 8}|{active if restore_rc else 0}")
                        self.assertEqual(calls.read_text().splitlines(), (["restore"] if active else []) + ["battery", "rear", "publish"])
                        if active and restore_rc:
                            retry = self.run_tick('''
XJ_POWER_ACTIVE=1
USB_CONNECTED=0; IS_CHARGING=0
power_restore() { echo retry >> "$STATE/recovery.calls"; }
run_tick; rc=$?
printf '%s|%s' "$rc" "$XJ_POWER_ACTIVE"
''', invoke=False)
                            self.assertEqual(retry, "0|0")
                            self.assertEqual(calls.read_text().splitlines()[-1], "retry")

    def test_regular_daemon_startup_uses_instance_lock_and_writer_recovery(self):
        engine = self.base / "isolated-engine"
        library = engine / "lib"
        library.mkdir(parents=True)
        for name in ("data", "power", "thermal", "rear", "battery", "pps", "apl", "diag_log", "retention"):
            (library / (name + ".sh")).write_text("")
        (library / "env.sh").write_text('''
MODDIR="$SB/mod"; STATE="$SB/state"; CACHE="$SB/cache"; CONFDIR="$SB/conf"
mkdir -p "$CACHE"
profile_get() { echo 1; }
log() { echo "$*" >> "$STATE/startup.log"; }
bootstrap() { echo init >> "$STATE/startup.calls"; }
factory_backup() { :; }; data_detect() { :; }
rear_boot_recover() { echo rear >> "$STATE/startup.calls"; }
app_visible() { return 1; }; battery_poll_interval() { echo 1; }
sleep() { : > "$STATE/uninstalling"; }
''')
        source = (ROOT / "engine/xjdaemon.sh").read_text()
        source = source.replace('/data/adb/rezhale_toolbox.daemon.write.lock', str(self.base / "state/writer.lock"))
        source = source.replace(function("run_tick"), 'run_tick() { echo tick >> "$STATE/startup.calls"; }')
        source = source.replace(function("lock_fd_owned"), 'lock_fd_owned() { [ "${1:-$LOCKFILE}" = "$INSTANCE_LOCKFILE" ] || [ "${1:-$LOCKFILE}" = "$LOCKFILE" ]; }')
        daemon = engine / "xjdaemon.sh"
        daemon.write_text(source)
        env = dict(os.environ, SB=str(self.base))
        result = subprocess.run(["sh", str(daemon)], env=env, text=True, capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual((self.base / "state/startup.calls").read_text().splitlines(), ["init", "rear", "tick"])
        self.assertFalse((self.base / "state/daemon.owner").exists())
        (self.base / "state/uninstalling").unlink()
        result = subprocess.run(["sh", str(daemon), "--once"], env=env, text=True, capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.base / "state/startup.calls").read_text().splitlines(), ["init", "rear", "tick", "tick"])

    def test_fixture_writer_rejects_symlink(self):
        source = self.base / "state/target"
        link = self.base / "state/link"
        source.write_text("untouched")
        link.symlink_to(source)
        self.assertTrue(stat.S_ISLNK(link.lstat().st_mode))
        with self.assertRaisesRegex(AssertionError, "fixture target is a symlink"):
            safe_write_text(link, "modified")
        self.assertEqual(source.read_text(), "untouched")
        self.assertEqual(os.readlink(link), str(source))
        link.unlink()

    def test_fd_lock_probe_inheritance_ownership_and_pid_identity(self):
        source = (ROOT / "engine/xjdaemon.sh").read_text()
        flock_code = re.search(r"^flock_fd\(\) \{\n.*?^\}\n\nflock_probe\(\) \{\n.*?^\}\n\nfind_flock\(\) \{\n.*?^\}\n", source, re.M | re.S).group(0)
        ownership_code = re.search(r"^shell_pid\(\) \{\n.*?^\}\n\nlock_fd_owned\(\) \{\n.*?^\}\n", source, re.M | re.S).group(0)
        for shell in ("/bin/sh", "/system/bin/sh"):
            shell_id = shell.strip("/").replace("/", "-")
            for kind, binary in (("direct", "/usr/bin/flock"), ("busybox", "/system/bin/toybox")):
                with self.subTest(shell=shell, kind=kind):
                    lock = self.base / f"{shell_id}-{kind}.lock"
                    bin_dir = self.base / f"bin-{shell_id}-{kind}"
                    bin_dir.mkdir()
                    if kind == "direct":
                        fixture_flock = bin_dir / "flock"
                        copy_fixture_binary(binary, fixture_flock)
                    else:
                        safe_write_text(bin_dir / "flock", "#!/bin/sh\nexit 1\n")
                        (bin_dir / "flock").chmod(0o755)
                        toybox = bin_dir / "toybox"
                        copy_fixture_binary(binary, toybox)
                        fixture_flock = bin_dir / "busybox"
                        safe_write_text(fixture_flock, f'#!/bin/sh\nexec {shlex.quote(str(toybox))} "$@"\n')
                        fixture_flock.chmod(0o755)
                    code = f'''\nTEST_KIND={kind}; LOCK_KIND={kind}; LOCK_BIN={shlex.quote(str(fixture_flock))}; LOCKFILE="$SB/{lock.name}"; INSTANCE_LOCKFILE="$SB/instance.lock"; STATE="$SB/state"
mkdir -p "$STATE"
{flock_code}{ownership_code}
PATH="$FIXTURE_BIN:$PATH"
[ ! -L "$FIXTURE_BIN/flock" ] || exit 27
find_flock || exit 28
[ "$LOCK_KIND" = "$TEST_KIND" ] || exit 29
LOCK_KIND={kind}; LOCK_BIN={shlex.quote(str(fixture_flock))}
exec 9>"$LOCKFILE" || exit 10
flock_fd 9 -n 9 || exit 11
lock_fd_owned "$LOCKFILE" || exit 12
lock_fd_owned "$SB/unrelated.lock" && exit 16
flock_fd 7 -n 7 && exit 17
exec 9>&-
exec 7>"$SB/unrelated.lock" || exit 18
lock_fd_owned "$SB/unrelated.lock" && exit 19
exec 7>&-
exec 9>"$LOCKFILE" || exit 20
flock_fd 9 -n 9 || exit 21
sh -c 'IFS=" " read -r child_pid rest < /proc/self/stat || exit 22
  [ "$(readlink /proc/$child_pid/fd/9 2>/dev/null)" = "$1" ] || exit 21
  grep -q "lock:.*FLOCK.*WRITE" /proc/$child_pid/fdinfo/9 2>/dev/null || exit 22
  . "$2"
  LOCK_KIND="$3"; LOCK_BIN="$4"
  LOCKFILE="$1"
  lock_fd_owned "$LOCKFILE" || exit 23
  printf "child_pid=%s\\n" "$child_pid"' sh "$LOCKFILE" "$SB/ownership.sh" "$LOCK_KIND" "$LOCK_BIN" 9>&9 || exit 13
( exec 8>"$LOCKFILE" || exit 30; flock_fd 8 -n 8 ) && exit 14
exec 9>&-
( exec 9>"$LOCKFILE" || exit 31; flock_fd 9 -n 9 ) || exit 15
'''
                    # The locked child rechecks using the exact production ownership functions.
                    (self.base / "ownership.sh").write_text(ownership_code)
                    env = dict(os.environ, SB=str(self.base), FIXTURE_BIN=str(bin_dir), PATH=f"{bin_dir}:{self.tools}")
                    assert_no_fixture_symlinks(self.base)
                    result = subprocess.run([shell, "-c", code], env=env,
                                            capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = subprocess.run(["/system/bin/sh", "-c", '''
parent=$$
( IFS=" " read -r current rest < /proc/self/stat || exit 1
  [ "$current" != "$parent" ] || exit 2
  printf '%s|%s' "$parent" "$current" )
'''], env=dict(os.environ, PATH=str(self.tools)), capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        parent, child = result.stdout.split("|")
        self.assertNotEqual(parent, child)

    def test_locked_daemon_dispatch_checks_instance_lock(self):
        dispatch = function("locked_dispatch")
        out = self.shell('''
LOCKFILE="$SB/state/writer.lock"; INSTANCE_LOCKFILE="$SB/state/instance.lock"
UNINSTALLING="$SB/state/uninstalling"; STATE="$SB/state"; LOCKDIR="$SB/state/lockdir"
lock_fd_owned() { [ "${1:-$LOCKFILE}" = "$INSTANCE_LOCKFILE" ]; }
legacy_daemon_alive() { return 1; }
lock_owner_publish() { :; }
lock_owner_remove() { :; }
log() { :; }
''' + dispatch + '''
locked_dispatch daemon
printf 'rc=%s' "$?"
lock_fd_owned() { return 1; }
locked_dispatch daemon
printf '|rc=%s' "$?"
''')
        self.assertEqual(out, "rc=0|rc=1")

    def test_wireless_and_invalid_temperature_keep_existing_gates(self):
        for usb, wireless, valid, expected in ((0, 1, 1, ""), (1, 1, 1, ""), (1, 0, 0, "power\n")):
            with self.subTest(usb=usb, wireless=wireless, valid=valid):
                calls = self.base / "state/gate.calls"
                calls.unlink(missing_ok=True)
                self.run_tick(f'''
USB_CONNECTED={usb}; WIRELESS_CONNECTED={wireless}; BAT_TEMP_VALID={valid}
apl_state_load() {{ echo load >> "$STATE/gate.calls"; }}
apl_tick() {{ echo apl >> "$STATE/gate.calls"; }}
power_apply() {{ echo power >> "$STATE/gate.calls"; }}
''')
                self.assertEqual(calls.read_text() if calls.exists() else "", expected)

    def test_tick_records_requested_guarded_and_actual(self):
        out = self.run_tick('guard_apply() { echo default; }\nBAT_TEMP_VALID=0')
        self.assertEqual(out, "rc=0\ndefault")
        row = self.events()[0]
        for field in ("reason=charge_disabled+guard", "selected=unlimited", "pre_guard=unlimited", "guarded=default", "mode=default", "temp_valid=0"):
            self.assertIn(field, row)
        self.assertEqual((self.base / "state/power.calls").read_text(), "inf\n")

    def test_scene_reasons_follow_existing_priority(self):
        cases = [
            ("charge", "level_4", "screen_on() { return 0; }"),
            ("sleep", "level_2", "screen_on() { return 1; }"),
            ("time", "level_1", "json_time=1; date() { if [ \"$1\" = +%H ]; then echo 12; else command date \"$@\"; fi; }"),
            ("game", "level_5", "json_game=1; is_gaming() { return 0; }"),
            ("default", "unlimited", "USB_CONNECTED=0; IS_CHARGING=0"),
            ("mtk_default", "unlimited", "MTK_MODE=1"),
            ("charge_disabled", "unlimited", "USB_CONNECTED=0; WIRELESS_CONNECTED=1; json_disabled=1"),
        ]
        settings = '''
json_get() {
  case "$1" in
    charge_mode) [ "${json_disabled:-0}" = 0 ] && echo true || echo false ;;
    default_mode) echo unlimited ;; charge_level) echo level_4 ;; sleep_level) echo level_2 ;;
    time_start) [ "${json_time:-0}" = 1 ] && echo 1 || echo 0 ;;
    time_end) [ "${json_time:-0}" = 1 ] && echo 23 || echo 0 ;;
    time_level) echo level_1 ;;
    game_apps) [ "${json_game:-0}" = 1 ] && echo test.game || echo '' ;;
    game_mode) [ "${json_game:-0}" = 1 ] && echo true || echo false ;;
    game_level) echo level_5 ;; *) echo "${2:-}" ;;
  esac
}
'''
        for reason, mode, extra in cases:
            with self.subTest(reason=reason):
                (self.base / "log/diag_charge.log").unlink(missing_ok=True)
                out = self.run_tick(settings + extra)
                self.assertEqual(out, "rc=0\n" + mode)
                self.assertIn("reason=" + reason + " ", self.events()[0])

    def test_disabled_failure_records_original_status_and_reason(self):
        update_status = (ROOT / "engine/lib/thermal.sh").read_text()
        update_status = re.search(r"^update_status\(\) \{\n.*?^\}", update_status, re.M | re.S).group(0)
        extra = '''
: > "$MODDIR/disable"
apply_default() { return 7; }
mode_label() { echo disabled-label; }
''' + update_status
        out = self.run_tick(extra)
        self.assertEqual(out, "rc=1" + chr(10) + "level_3")
        row = self.events()[0]
        self.assertIn("reason=disabled+failure:apply_default", row)
        self.assertIn("apply_rc=7", row)

    def test_disabled_status_update_cannot_overwrite_diagnostic_reason(self):
        (self.base / "mod/module.prop").write_text("id=test" + chr(10) + "description=test" + chr(10))
        update_status = (ROOT / "engine/lib/thermal.sh").read_text()
        update_status = re.search(r"^update_status\(\) \{\n.*?^\}", update_status, re.M | re.S).group(0)
        extra = '''
MODDIR="$SB/mod"
mode_label() { echo default; }
json_get() { if [ "$1" = enabled ]; then echo false; else echo "${2:-}"; fi; }
''' + update_status + chr(10) + 'apply_default() { printf default > "$CONFDIR/current_mode"; return 0; }'
        out = self.run_tick(extra)
        self.assertEqual(out, "rc=0" + chr(10) + "off", "stderr=" + str((self.base / "log/diag_charge.log").read_text() if (self.base / "log/diag_charge.log").exists() else "no diagnostic row"))
        self.assertEqual((self.base / "conf/current_mode").read_text(), "off")
        row = self.events()[0]
        self.assertIn("reason=off ", row)
        self.assertIn("mode=off", row)

    def test_each_disabled_failure_records_step_and_keeps_return_code(self):
        cases = [
            ("release_charge", 'release_charge() { return 3; }'),
            ("battery_suspend", 'battery_suspend() { return 4; }'),
            ("apply_fps", 'apply_fps() { return 5; }'),
            ("rear_stop", 'rear_stop() { return 6; }'),
            ("apply_default", 'apply_default() { return 7; }'),
        ]
        for step, override in cases:
            with self.subTest(step=step):
                (self.base / "log/diag_charge.log").unlink(missing_ok=True)
                extra = ': > "$MODDIR/disable"\n' + override
                out = self.run_tick(extra)
                self.assertEqual(out, "rc=1" + chr(10) + "level_3")
                row = self.events()[0]
                self.assertIn("reason=disabled+failure:" + step, row)
                self.assertIn("apply_rc=" + str(cases.index((step, override)) + 3), row)

    def test_leaving_bypass_failure_records_event_and_keeps_return_code(self):
        (self.base / "conf/bypass_active").write_text("1")
        extra = 'release_charge() { return 9; }'
        out = self.run_tick(extra)
        self.assertEqual(out, "rc=1" + chr(10) + "level_3")
        row = self.events()[0]
        self.assertIn("reason=release_bypass+failure:release_charge", row)
        self.assertIn("selected=level_3", row)
        self.assertIn("mode=level_3", row)
        self.assertIn("apply_rc=9", row)

    def test_bypass_failure_records_event_and_keeps_return_code(self):
        extra = '''
bypass_decide() { echo 1:manual; }
apply_bypass() { return 7; }
'''
        out = self.run_tick(extra)
        self.assertEqual(out, "rc=1" + chr(10) + "level_3")
        row = self.events()[0]
        self.assertIn("reason=bypass:manual+failure:apply_bypass", row)
        self.assertIn("apply_rc=7", row)

    def test_early_return_paths_and_unread_screen(self):
        cases = [
            ("bypass:manual", "bypass", 'bypass_decide() { echo 1:manual; }'),
            ("off", "off", 'json_get() { if [ "$1" = enabled ]; then echo false; else echo "${2:-}"; fi; }'),
            ("default", "unlimited", 'USB_CONNECTED=0; IS_CHARGING=0'),
        ]
        for reason, mode, extra in cases:
            with self.subTest(reason=reason):
                (self.base / "log/diag_charge.log").unlink(missing_ok=True)
                self.assertEqual(self.run_tick(extra), "rc=0" + chr(10) + mode)
                row = self.events()[0]
                self.assertIn("reason=" + reason + " ", row)
                if reason in ("off", "default"):
                    self.assertIn("screen=-", row)

    def test_invalid_selected_mode_records_existing_mode_fallback(self):
        out = self.run_tick('''
json_get() { case "$1" in default_mode) echo bad_mode;; charge_mode|game_mode) echo false;; *) echo "${2:-}";; esac; }
valid_mode() { case "$1" in default|unlimited|level_*) return 0;; *) return 1;; esac; }
''')
        self.assertEqual(out, "rc=0" + chr(10) + "level_3")
        row = self.events()[0]
        self.assertIn("reason=charge_disabled+invalid_mode", row)
        self.assertIn("selected=bad_mode", row)
        self.assertIn("pre_guard=level_3", row)
        self.assertIn("mode=level_3", row)

    def test_thermal_handback_is_recorded_separately(self):
        out = self.run_tick('''
USB_CONNECTED=0; IS_CHARGING=0; BAT_TEMP=500
json_get() { case "$1" in default_mode) echo level_3;; game_mode) echo false;; *) echo "${2:-}";; esac; }
apl_level_temp_c() { echo 40; }
''')
        self.assertEqual(out, "rc=0\ndefault")
        row = self.events()[0]
        self.assertIn("reason=default+thermal_return", row)
        self.assertIn("selected=level_3", row)
        self.assertIn("pre_guard=default", row)

    def test_tick_diagnostics_do_not_change_control_or_return_code(self):
        extra = 'apply_conf_mode() { return 7; }'
        out = self.run_tick(extra, record=True)
        row = self.events()[0]
        self.assertIn("apply_rc=7", row)
        before = (self.base / "state/power.calls").read_text()
        (self.base / "state/power.calls").unlink()
        without = self.run_tick(extra, record=False)
        self.assertEqual(out, without)
        self.assertEqual(before, (self.base / "state/power.calls").read_text())


if __name__ == "__main__":
    unittest.main()
