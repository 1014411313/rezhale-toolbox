#!/usr/bin/env python3
import os
import pathlib
import re
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
K5 = ROOT / "k5"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def run(*args, env=None):
    return subprocess.run(args, text=True, capture_output=True, env=env, timeout=25)


def function(source, name):
    match = re.search(r"(?ms)^" + re.escape(name) + r"\(\) [({]\n.*?^[})]$", source)
    require(match is not None, f"missing function {name}")
    return match.group(0) + "\n"


def shell(code, env, expected=0):
    result = run("sh", "-c", code, env=env)
    require((result.returncode == 0) == (expected == 0),
            f"unexpected rc={result.returncode}, expected {'zero' if expected == 0 else 'nonzero'}: {result.stderr}")
    require("Syntax error" not in result.stderr, f"fixture syntax error: {result.stderr}")
    return result


def settings_valid(path):
    return run("sh", "-c", '. "$1"; tc_settings_valid "$2"', "sh",
               str(K5 / "lib/common.sh"), str(path)).returncode == 0


def integer_settings_regression():
    default = (K5 / 'assets/defaults/default_settings.json').read_text()
    with tempfile.TemporaryDirectory(prefix='k5-json-integer-') as tmp:
        config = pathlib.Path(tmp) / 'settings.json'
        for value in ('0', '-0', '1', '60', '80', '123456', '-1', '-60', '-123456'):
            config.write_text(default.replace('"game_fps": 0,', f'"game_fps": {value},'))
            require(settings_valid(config), f'valid JSON integer rejected: {value}')
            print(f'PASS JSON integer {value}: validator rc=0')
        for value in ('00', '060', '080', '-00', '-01', '-060', '+1'):
            config.write_text(default.replace('"game_fps": 0,', f'"game_fps": {value},'))
            require(not settings_valid(config), f'invalid JSON integer accepted: {value}')
            print(f'PASS invalid JSON integer {value}: validator nonzero')


def escaped_settings_regression():
    default = (K5 / 'assets/defaults/default_settings.json').read_text()
    with tempfile.TemporaryDirectory(prefix='xj-json-escape-') as tmp:
        config = pathlib.Path(tmp) / 'settings.json'
        for value in (r'\"', r'\\', r'\/', r'\b', r'\f', r'\n', r'\r', r'\t', r'\u4e2d'):
            config.write_text(default.replace('"game_apps": "",', '"game_apps": "' + value + '",'))
            require(settings_valid(config), f'valid JSON escape rejected: {value}')
        for value in (r'\q', r'\x41', r'\u123', r'\uZZZZ'):
            config.write_text(default.replace('"game_apps": "",', '"game_apps": "' + value + '",'))
            require(not settings_valid(config), f'invalid JSON escape accepted: {value}')
        print('PASS JSON strings: nine valid escapes accepted, four invalid escapes rejected')


def config_regression(battery):
    functions = ''.join(function(battery, name) for name in ('bt_conf_starttime', 'bt_conf_owner_dead', 'bt_conf_lock_release', 'cfg_set', 'cfg_set_many'))
    with tempfile.TemporaryDirectory(prefix="k5-conf-") as tmp:
        root = pathlib.Path(tmp)
        conf = root / "battery.conf"
        conf.write_text("preserve=original\n")
        env = dict(os.environ, MODDIR=tmp, BTCONF=str(conf), TEST_ROOT=tmp)
        bootfile = root / 'fakeproc/sys/kernel/random/boot_id'
        bootfile.parent.mkdir(parents=True)
        bootfile.write_text('boot-test\n')
        isolated = functions.replace('/proc/', str(root / 'fakeproc') + '/')
        require('/proc/' not in isolated, 'config fixture targets real proc')
        stat = '123 (shell) S' + ' 0' * 18 + ' 42'
        prelude = isolated + '\nlog() { :; }\n'
        prelude += '\ncat() { case "$1" in "$TEST_ROOT"/fakeproc/999999/stat) return 1 ;; "$TEST_ROOT"/fakeproc/*/stat) printf "%s\\n" ' + repr(stat) + ' ;; *) command cat "$@" ;; esac; }\n'
        workers = [subprocess.Popen(["sh", "-c", prelude +
                   '\nawk() { sleep 0.03; command awk "$@"; }\ncfg_set "$1" "$2"',
                   "sh", f"worker_{i}", str(i)], env=env, stdout=subprocess.PIPE,
                   stderr=subprocess.PIPE, text=True) for i in range(6)]
        for worker in workers:
            stdout, stderr = worker.communicate(timeout=25)
            require(worker.returncode == 0, f"concurrent config writer failed: {stdout} {stderr}")
        values = dict(line.split("=", 1) for line in conf.read_text().splitlines())
        require(values == {"preserve": "original", **{f"worker_{i}": str(i) for i in range(6)}},
                f"lost config update: {values}")
        shell(prelude + '\ncfg_set_many coupled_a 1 coupled_b 2', env)
        values = dict(line.split("=", 1) for line in conf.read_text().splitlines())
        require(values["coupled_a"] == "1" and values["coupled_b"] == "2", "multi-key transaction incomplete")
        before = conf.read_bytes()
        shell(prelude + '\nmv() { touch "$TEST_ROOT/mv-injected"; return 1; }\ncfg_set_many coupled_a 9 coupled_b 9', env, 1)
        require((root / "mv-injected").exists(), "rename failure injection was not reached")
        require(conf.read_bytes() == before, "failed transaction changed config")
        require(not pathlib.Path(str(conf) + ".lock").exists(), "failed writer leaked lock")
        require(not list(root.glob("battery.conf.tmp.*")), "failed writer leaked temporary file")
        shell(prelude + '\ncfg_set_many duplicate 1 duplicate 2', env, 1)
        require(conf.read_bytes() == before, "invalid transaction changed config")
        shell(prelude + '\ncfg_set only value', env)
        conf.write_text("only=old\n")
        shell(prelude + '\ncfg_set only new', env)
        require(conf.read_text() == "only=new\n", "single-line config update failed")
        lock = pathlib.Path(str(conf) + '.lock')
        lock.mkdir()
        (lock / 'owner').write_text('old-boot|888|42\n')
        shell(prelude + '\nsleep() { :; }\ncfg_set recovered_boot yes', env)
        require('recovered_boot=yes' in conf.read_text(), 'previous-boot owner was not recovered')
        lock.mkdir()
        (lock / 'owner').write_text('boot-test|999999|42\n')
        shell(prelude + '\nsleep() { :; }\ncfg_set recovered_dead yes', env)
        require('recovered_dead=yes' in conf.read_text(), 'dead owner was not recovered')
        lock.mkdir()
        (lock / 'owner').write_text('boot-test|888|41\n')
        shell(prelude + '\nsleep() { :; }\ncfg_set recovered_reused yes', env)
        require('recovered_reused=yes' in conf.read_text(), 'PID reused with different starttime was not recovered')
        lock.mkdir()
        owner = lock / 'owner'
        owner.write_text('boot-test|888|42\n')
        before = conf.read_bytes()
        shell(prelude + '\nsleep() { :; }\ncfg_set rejected yes', env, 1)
        require(conf.read_bytes() == before and owner.read_text() == 'boot-test|888|42\n', 'live owner lock was stolen')
        owner.unlink()
        shell(prelude + '\nsleep() { :; }\ncfg_set rejected yes', env, 1)
        require(lock.is_dir() and not owner.exists(), 'empty owner lock was stolen')
        owner.write_text('old-boot|888|42\n')
        workers = [subprocess.Popen(['sh', '-c', prelude + '\ncfg_set "$1" yes', 'sh', f'recovery_{i}'],
                                   env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for i in range(4)]
        for worker in workers:
            out, err = worker.communicate(timeout=25)
            require(worker.returncode == 0, f'concurrent lock recovery failed: {out} {err}')
        require(all(f'recovery_{i}=yes' in conf.read_text() for i in range(4)), 'concurrent recovery broke mutual exclusion')
        lock.mkdir()
        owner.write_text('boot-test|888|42\n')
        shell(prelude + '\nbt_conf_lock_release "$BTCONF.lock" "old-token"', env, 1)
        require(owner.is_file(), 'old lock releaser deleted new owner')
        print("PASS cfg_set: concurrent updates/transactions, failure cleanup, boot/dead/reused owner recovery, active/empty owner refusal, concurrent recovery")


def battery_restore_regression(battery):
    functions = function(battery, "restore_current_limit") + function(battery, "restore_control_limit")
    with tempfile.TemporaryDirectory(prefix="k5-battery-restore-") as tmp:
        root = pathlib.Path(tmp)
        (root / "state").mkdir()
        node = root / "node"
        node.write_text("0")
        second = root / "second"
        second.write_text("0")
        env = dict(os.environ, MODDIR=tmp, BTLOG=str(root / "log"), TEST_NODE=str(node))
        for name, snapshot in (("restore_current_limit", "direct_current_defaults"),
                               ("restore_control_limit", "direct_control_defaults")):
            snap = root / "state" / snapshot
            snap.write_text(f"{node}|123\n{second}|456")
            shell(functions + "\n" + name, env)
            require(node.read_text() == "123" and second.read_text() == "456", f"{name} success did not restore all nodes")
            snap.write_text(f"{node}|123\n{root / 'missing'}|456\n")
            before = snap.read_bytes()
            shell(functions + "\n" + name, env, 1)
            require(snap.read_bytes() == before, f"{name} deleted failed snapshot")
            snap.write_text(f"{node}|123\n")
            mismatch = '\ncat() { if [ "$1" = "$TEST_NODE" ]; then printf 999; else command cat "$@"; fi; }\n'
            shell(functions + mismatch + name, env, 1)
            directory = root / "directory"
            directory.mkdir(exist_ok=True)
            snap.write_text(f"{node}|123\n{directory}|456\n")
            shell(functions + "\n" + name, env, 1)
            require(snap.is_file(), f"{name} lost snapshot after write failure")
        print("PASS battery restore: both real functions, all nodes, partial missing/write/readback failures, retained snapshots")


def thermal_restore_regression(core, common):
    with tempfile.TemporaryDirectory(prefix="k5-thermal-restore-") as tmp:
        root = pathlib.Path(tmp)
        target = root / "thermal-config"
        target.mkdir()
        backup = root / "backup"
        backup.mkdir()
        (backup / ".done").write_text("done")
        (backup / "thermal-normal.conf").write_text("stock")
        (target / "thermal-normal.conf").write_text("modified")
        conf = root / "config"
        conf.mkdir()
        env = dict(os.environ, THERMAL_PATH=str(target), CONFDIR=str(conf), TEST_BACKUP=str(backup))
        helpers = "".join(function(common, name) for name in ("tc_backup_valid", "tc_copy_tree", "tc_md5"))
        stubs = '''
backup_source() { printf '%s' "$TEST_BACKUP"; }
tc_context_of() { printf context; }
set_status_err() { :; }
log() { :; }
unlock_files() { return 0; }
chattr() { return 0; }
chown() { return 0; }
chmod() { return 0; }
tc_apply_context() { return 0; }
'''
        source = helpers + function(core, "restore_factory") + stubs
        shell(source + '\nrestore_factory strict', env)
        require((target / "thermal-normal.conf").read_text() == "stock", "thermal config restore mismatch")
        require((backup / ".done").is_file() and not (target / ".done").exists(), "thermal backup evidence changed")
        result = shell(source + '\ntc_copy_tree() { echo copy-injected >&2; return 1; }\nrestore_factory strict', env, 1)
        require("copy-injected" in result.stderr, "thermal copy failure injection not reached")
        require((backup / "thermal-normal.conf").read_text() == "stock", "failed restore erased backup")
        (backup / ".done").unlink()
        (target / "preserve").write_text("preserve")
        shell(source + '\nrestore_factory strict', env, 1)
        require((target / "preserve").read_text() == "preserve", "missing backup caused destructive restore")
        current = function(core, "set_charge_current")
        node = root / "charge-node"
        node.write_text("0")
        env["TEST_NODE"] = str(node)
        current_stubs = '\ncharge_node_now() { printf "%s" "$TEST_NODE"; }\nlog() { :; }\n'
        shell(current + current_stubs + 'set_charge_current 123 strict', env)
        require(node.read_text() == "123", "strict thermal charge restore did not write")
        shell(current + current_stubs + '\ncat() { printf mismatch; }\nset_charge_current 123 strict', env, 1)
        fps_source = function(core, 'apply_fps') + function(common, 'tc_int') + function(common, 'tc_uint')
        (conf / 'rt_fps_peak_orig').write_text('120')
        (conf / 'rt_fps_min_orig').write_text('60')
        (conf / '.fps_applied').write_text('0')
        fps_stubs = '''
log() { :; }
tc_atomic_write() { printf '%s' "$2" > "$1"; }
settings() {
  case "$1" in
    put) printf '%s' "$4" > "$CONFDIR/setting_$3" ;;
    get) cat "$CONFDIR/setting_$3" ;;
    delete) printf null > "$CONFDIR/setting_$3" ;;
  esac
}
'''
        shell(fps_source + fps_stubs + '\napply_fps 0 strict', env)
        require((conf / 'setting_peak_refresh_rate').read_text() == '120', 'strict FPS restore not reached')
        require((conf / 'rt_fps_peak_orig').is_file(), 'strict FPS restore deleted retry evidence')
        mismatch = '\nsettings() { if [ "$1" = get ]; then printf mismatch; else return 0; fi; }\n'
        shell(fps_source + fps_stubs + mismatch + 'apply_fps 0 strict', env, 1)
        require((conf / 'rt_fps_peak_orig').is_file(), 'FPS readback failure erased snapshot')
        branch = core.split('    restore)\n', 1)[1].split('\n        ;;', 1)[0]
        branch_stubs = '''
lock_acquire() { return 0; }
lock_release() { printf released >> "$CONFDIR/lock-events"; }
bootstrap() { return 0; }
clear_bypass_state() { return 0; }
restore_factory() { echo factory-failure-reached >&2; return 1; }
'''
        result = shell(branch_stubs + '\n' + branch, env, 1)
        require("factory-failure-reached" in result.stderr, "real thermal restore command branch did not propagate target failure")
        require((conf / "lock-events").read_text() == "released", "failed thermal restore did not release runtime lock")
        print("PASS thermal restore: real factory/current functions and command branch, copy/readback/missing-backup failures")


def thermal_apply_regression(core, common):
    with tempfile.TemporaryDirectory(prefix='k5-thermal-apply-') as tmp:
        root = pathlib.Path(tmp)
        conf = root / 'config'
        conf.mkdir()
        thermal = root / 'thermal-config'
        thermal.mkdir()
        sysroot = root / 'fakesys'
        (sysroot / 'class/power_supply/battery').mkdir(parents=True)
        for key, value in {'temp': '320', 'current_now': '0', 'capacity': '50', 'status': 'Discharging'}.items():
            (sysroot / 'class/power_supply/battery' / key).write_text(value)
        src = root / 'profile'
        src.write_text('K5-profile' * 100)
        (root / 'scripts').mkdir()
        (root / 'scripts/charge_power.sh').write_text('#!/bin/sh\nexit 0\n')
        env = dict(os.environ, MODDIR=tmp, PARENT_MODDIR=tmp, CONFDIR=str(conf), THERMAL_PATH=str(thermal),
                   TEST_SRC=str(src), CMD='apply', IS_DAEMON='0', MTK_MODE='1', FG_INTERVAL='10')
        helpers = ''.join(function(common, name) for name in ('tc_now', 'tc_uint', 'tc_int', 'tc_md5', 'tc_valid_mode'))
        stubs = '''
lock_acquire() { return 0; }
lock_release() { :; }
bootstrap() { return 0; }
save_charge_orig() { :; }
factory_backup() { :; }
ensure_thermal_dir() { :; }
conf() { case "$1" in default_mode) printf level_1 ;; *) printf '%s' "$2" ;; esac; }
hyperos_keepalive() { :; }
screen_on() { return 0; }
uniform_mode_cached() { printf level_1; }
log() { :; }
apply_fps() { return 0; }
guard_apply() { printf '%s' "$1"; }
src_for_mode() { printf '%s' "$TEST_SRC"; }
unlock_files() { :; }
lock_files() { :; }
write_map_files() { printf 0; }
restart_daemon() { return 0; }
tc_atomic_write() { printf '%s' "$2" > "$1"; }
update_status() { :; }
tc_mode_label() { printf '%s' "$1"; }
heal_if_needed() { :; }
write_status_json() { :; }
set_status_err() { printf '%s' "$1" > "$CONFDIR/error-reached"; }
'''
        branch = core.split('    apply|tick)\n', 1)[1].split('\n        ;;', 1)[0]
        actual_tick = function(core, 'tick').replace('/sys/', str(sysroot) + '/')
        require('/sys/' not in actual_tick, 'tick fixture still reads real sysfs')
        source = helpers + function(core, 'apply_conf_mode') + actual_tick + stubs
        shell(source + '\n' + branch, env)
        require((thermal / 'thermal-normal.conf').read_bytes() == src.read_bytes(), 'real apply path did not copy profile')
        (thermal / 'thermal-normal.conf').write_text('old')
        failing = '\ncp() { touch "$CONFDIR/copy-fault-reached"; return 1; }\n'
        shell(source + failing + branch, env, 1)
        require((conf / 'copy-fault-reached').exists() and (conf / 'error-reached').exists(), 'apply failure target was not reached')
        reference = pathlib.Path('/tmp/xj-k5-reference/scripts/thermal_core.sh')
        if reference.is_file():
            original = reference.read_text()
            old_tick = function(original, 'tick').replace('/sys/', str(sysroot) + '/')
            old_branch = original.split('    apply|tick)\n', 1)[1].split('\n        ;;', 1)[0]
            (conf / 'copy-fault-reached').unlink()
            shell(helpers + function(core, 'apply_conf_mode') + old_tick + stubs + failing + old_branch, env)
            require((conf / 'copy-fault-reached').exists(), 'reference false-success reproduction not reached')
        print('PASS thermal apply: real tick/apply_conf_mode/CLI success, copy failure nonzero, reference false-success reproduced')


def stop_restore_regression(stop, battery):
    with tempfile.TemporaryDirectory(prefix="k5-stop-restore-") as tmp:
        root = pathlib.Path(tmp)
        fake = root / "core"
        (fake / "scripts/battery").mkdir(parents=True)
        (fake / "config").mkdir()
        (fake / "state").mkdir()
        (fake / "lib").mkdir()
        fakeproc = root / "fakeproc/12345"
        fakeproc.mkdir(parents=True)
        (fakeproc / "cmdline").write_bytes(b"unrelated\x00")
        isolated = stop.replace("/proc/", str(root / "fakeproc") + "/")
        require("/proc/" not in isolated, "stop fixture still targets real proc")
        (fake / "stop.sh").write_text(isolated)
        (fake / "scripts/thermal_core.sh").write_text('#!/bin/sh\nprintf "thermal\\n" >> "$1/calls"\nexit "${THERMAL_RC:-0}"\n')
        for script in ("battery_baa.sh", "battery_fv.sh", "battery_cycle.sh"):
            (fake / "scripts/battery" / script).write_text('#!/bin/sh\nexit 0\n')
        real_current = function(battery, "restore_current_limit")
        real_control = function(battery, "restore_control_limit")
        lib = '''BTLOG="$MODDIR/log"
PSS=com.miui.securitycenter/com.miui.powercenter.provider.PowerSaveService
'''
        lib += real_current.replace('  _snap=', '  printf "current\\n" >> "$MODDIR/calls"\n  _snap=', 1)
        lib += real_control.replace('  _snap=', '  printf "control\\n" >> "$MODDIR/calls"\n  _snap=', 1)
        lib += ''.join(function(battery, name) for name in ('bt_restore_fv', 'bt_restore_cycle', 'bt_restore_cloud', 'bt_restore_freepps'))
        lib += '\nBTSTATE="$MODDIR/state"\ncfg_get() { printf "%s" "$2"; }\n'
        (fake / "lib/battery.sh").write_text(lib)
        node = root / "node"
        node.write_text("0")
        current_snapshot = fake / "state/direct_current_defaults"
        control_snapshot = fake / "state/direct_control_defaults"
        current_snapshot.write_text(f"{node}|123\n")
        control_snapshot.write_text(f"{node}|123\n")
        env = dict(os.environ)
        result = run("sh", str(fake / "stop.sh"), "restore", env=env)
        require(result.returncode == 0, f"isolated complete restore failed: {result.stderr}")
        require((fake / "calls").read_text().splitlines() == ["thermal", "current", "control"], "restore calls not reached")
        require(node.read_text() == "123", "stop did not use real battery restore")
        (fake / "calls").unlink()
        current_snapshot.write_text(f"{node}|123\n{root / 'missing'}|456\n")
        before = current_snapshot.read_bytes()
        result = run("sh", str(fake / "stop.sh"), "restore", env=env)
        require(result.returncode != 0 and "工具箱 电流限制恢复失败" in result.stderr,
                f"partial restore failure was swallowed: {result.stderr}")
        require((fake / "calls").read_text().splitlines() == ["thermal", "current", "control"], "failed current skipped independent control restore")
        require(current_snapshot.read_bytes() == before and control_snapshot.is_file(), "failed stop deleted restore evidence")
        (fake / "calls").unlink()
        result = run("sh", str(fake / "stop.sh"), "restore", env=dict(env, THERMAL_RC="1"))
        require(result.returncode != 0 and "工具箱 温控恢复失败" in result.stderr, "stop swallowed thermal failure")
        require((fake / "calls").read_text().splitlines() == ["thermal", "current", "control"], "thermal failure skipped independent battery restore")
        require("Syntax error" not in result.stderr, "restore failure was only a fixture syntax error")
        unreadable = root / 'fakeproc/600'
        unreadable.mkdir()
        result = run('sh', str(fake / 'stop.sh'), env=env)
        require(result.returncode != 0 and '进程身份' in result.stderr, 'live missing-cmdline process was silently skipped')
        (unreadable / 'cmdline').write_bytes(b'')
        result = run('sh', str(fake / 'stop.sh'), env=env)
        require(result.returncode == 0, f'successful empty cmdline was treated as unreadable: {result.stderr}')
        identity = function(stop, 'is_k5_pid').replace('/proc/', str(root / 'fakeproc') + '/')
        env.update(MODDIR=str(fake), GONE=str(unreadable))
        shell(identity + '\ntr() { return 1; }\nis_k5_pid 600; [ "$?" = 2 ]', env)
        shell(identity + '\ntr() { rm -f "$GONE/cmdline"; rmdir "$GONE"; return 1; }\nis_k5_pid 600; [ "$?" = 1 ]', env)
        print("PASS stop restore: private proc, real functions, aggregate failures, retained evidence, unreadable/empty/vanished cmdline handling")


def service_and_identity_regression(stop):
    service = (K5 / "service.sh").read_text()
    require('PROP="$MODDIR/module.prop"' in service, 'service writes parent metadata')
    with tempfile.TemporaryDirectory(prefix="k5-service-lock-") as tmp:
        root = pathlib.Path(tmp)
        fake = root / 'core'
        (fake / 'lib').mkdir(parents=True)
        (fake / 'config').mkdir()
        (fake / 'lib/common.sh').write_text('''tc_uint() { case "$1" in ""|*[!0-9]*) return 1 ;; esac; }
tc_atomic_write() { printf '%s' "$2" > "$1"; }
kill() { return 0; }
''')
        prefix = service.split('\nslog() {', 1)[0]
        entry = fake / 'service.sh'
        entry.write_text(prefix + '\nprintf "acquired\\n" >> "$MODDIR/acquired"\nsleep 1\n')
        workers = [subprocess.Popen(['sh', str(entry)], stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(6)]
        results = [worker.communicate(timeout=10) for worker in workers]
        require((fake / 'acquired').read_text().splitlines() == ['acquired'], 'parallel service acquired lock more than once')
        require(all(worker.returncode in (0, 1) for worker in workers), f'unexpected service start rc: {results}')
        lock = fake / 'config/.service_lock'
        lock.mkdir()
        result = run('sh', str(entry))
        require(result.returncode != 0 and lock.is_dir() and not (lock / 'pid').exists(), 'service stole empty-owner lock')
        lock.rmdir()
        full = fake / 'wait-service.sh'
        full.write_text(service)
        (fake / 'lib/common.sh').write_text('''tc_uint() { case "$1" in ""|*[!0-9]*) return 1 ;; esac; }
tc_atomic_write() { printf '%s' "$2" > "$1"; }
tc_log() { :; }
getprop() { : > "$PARENT_MODDIR/disable"; printf 0; }
sleep() { :; }
nohup() { touch "$MODDIR/unexpected-core"; }
''')
        result = run('sh', str(full))
        require(result.returncode == 0 and (root / 'disable').exists(), f'wait fixture did not reach disable: {result.stderr}')
        require(not (fake / 'unexpected-core').exists(), 'core started after disable during boot wait')
        (root / 'disable').unlink()
        procroot = root / 'fakeproc'
        procroot.mkdir()
        env = dict(os.environ, MODDIR=str(fake), MODPATH=str(fake))
        identity = function(stop, 'is_k5_pid').replace('/proc/', str(procroot) + '/')
        for index, (args, expected) in enumerate([
            ([b'/system/bin/inotifyd', str(fake / 'scripts/battery/battery_fv_handler.sh').encode(), b'node:w'], 0),
            ([b'/system/bin/inotifyd', b'/other/k5/scripts/battery/battery_fv_handler.sh', b'node:w'], 1),
            ([b'/bin/sh', b'-c', ('sh ' + str(fake / 'scripts/thermal_core.sh')).encode()], 1),
            ([b'/bin/echo', str(fake / 'scripts/thermal_core.sh').encode()], 1),
        ], start=100):
            proc = procroot / str(index)
            proc.mkdir()
            (proc / 'cmdline').write_bytes(b'\0'.join(args) + b'\0')
            shell(identity + f'\nis_k5_pid {index}', env, expected)
        blocked = fake / 'stop-blocked.sh'
        fixture = stop.replace('/proc/', str(procroot) + '/')
        fixture = fixture.replace('failed=0\nseen=0', 'kill() { printf "blocked\\n" >> "$MODDIR/kill-events"; return 1; }\nsleep() { :; }\nfailed=0\nseen=0')
        blocked.write_text(fixture)
        result = run('sh', str(blocked), 'restore', env=env)
        require(result.returncode != 0 and '仍有 工具箱 进程未确认停止' in result.stderr, 'failed inotify stop did not block restore')
        require((fake / 'kill-events').is_file(), 'inotify kill failure injection not reached')
        require('缺少 工具箱 温控恢复入口' not in result.stderr, 'restore started despite live K5 inotify process')
        print('PASS service/identity: six-way single instance, empty-owner refusal, post-wait gate, inotify ownership and failed stop blocks restore')


def recorded_resources_regression(battery):
    with tempfile.TemporaryDirectory(prefix="k5-recorded-restore-") as tmp:
        root = pathlib.Path(tmp)
        state = root / "state"
        state.mkdir()
        env = dict(os.environ, MODDIR=tmp, BTSTATE=str(state), BTLOG=str(root / "log"))
        fv = root / "smart_fv"
        fv.write_text("0")
        env["FV_NODE"] = str(fv)
        (state / "fv_default").write_text("40\n")
        (state / "fv_default_src").write_text("stock\n")
        real_fv = function(battery, "bt_restore_fv")
        shell(real_fv + '\nbt_restore_fv', env)
        require(fv.read_text() == "40", "FV restore target not reached")
        shell(real_fv + '\ncat() { case "$1" in *smart_fv) printf bad ;; *) command cat "$@" ;; esac; }\nbt_restore_fv', env, 1)
        require((state / "fv_default").is_file(), "FV failed restore erased evidence")
        nodes = [root / "cycle1", root / "cycle2"]
        for node in nodes:
            node.write_text("1")
        (state / "last_real_cycle.txt").write_text("123\n")
        env.update(CYCLE_REAL_FILE=str(state / "last_real_cycle.txt"), CYCLE_REAL_NODE=str(root / "hardware"),
                   CYCLE_NODE=str(nodes[0]), CYCLE_NODE2=str(nodes[1]))
        real_cycle = function(battery, "bt_restore_cycle") + '\ncfg_get() { printf ""; }\nlog() { printf "%s\\n" "$*" >> "$BTLOG"; }\n'
        (root / 'hardware').write_text('123')
        shell(real_cycle + 'bt_restore_cycle', env)
        require(all(node.read_text() == "123" for node in nodes), "cycle restore did not restore both nodes after configuration was cleared")
        nodes[0].write_text('999')
        nodes[1].write_text('999')
        shell(real_cycle + 'bt_restore_cycle', env, 1)
        require(all(node.read_text() == '999' for node in nodes), 'high displayed cycle was forced below the original K5 maximum')
        require('无法确认已还原真实计数' in (root / 'log').read_text(), 'high-cycle failure reason was not reached')
        (root / 'hardware').write_text('999')
        shell(real_cycle + 'bt_restore_cycle', env)
        require(all(node.read_text() == '999' for node in nodes), 'higher valid hardware source was not accepted')
        (root / 'hardware').unlink()
        shell(real_cycle + 'bt_restore_cycle', env, 1)
        real_snapshot = state / 'last_real_cycle.txt'
        real_snapshot.write_text('999\n')
        shell(real_cycle + '\ncfg_get() { printf 999; }\nbt_restore_cycle', env, 1)
        shell(real_cycle + 'bt_restore_cycle', env)
        require(all(node.read_text() == '999' for node in nodes), 'ambiguous cleared configuration was forcibly rewritten')
        real_snapshot.unlink()
        shell(real_cycle + '\ncfg_get() { printf 999; }\nbt_restore_cycle', env, 1)
        require(all(node.read_text() == '999' for node in nodes), 'untrusted cycle restore wrote nodes without snapshot')
        real_snapshot.write_text('invalid\n')
        shell(real_cycle + 'bt_restore_cycle', env, 1)
        require(all(node.read_text() == '999' for node in nodes), 'invalid original sources caused display-only recovery')
        real_snapshot.write_text('123\n')
        (root / 'hardware').write_text('123')
        nodes[0].write_text('1')
        nodes[1].unlink()
        nodes[1].mkdir()
        shell(real_cycle + 'bt_restore_cycle', env, 1)
        require((state / "last_real_cycle.txt").is_file(), "cycle failed restore erased evidence")
        cloud = root / "cloud_config"
        cloud.mkdir()
        qdir = state / "cloud_quarantine"
        qdir.mkdir()
        source = qdir / "20260101_000000__config.json"
        source.write_text("original")
        dest = cloud / "config.json"
        (qdir / "_sources.log").write_text(f"{source.name}|{dest}\n")
        real_cloud = function(battery, "bt_restore_cloud").replace('/data/vendor/batteryantiaging/cloud_config/', str(cloud) + '/')
        shell(real_cloud + '\nbt_restore_cloud', env)
        require(dest.read_text() == "original" and source.read_text() == "original", "cloud restore lost quarantine evidence")
        dest.write_text("conflicting")
        shell(real_cloud + '\nbt_restore_cloud', env, 1)
        require(dest.read_text() == "conflicting" and source.is_file(), "cloud restore overwrote conflicting destination")
        pd = root / "pd_verifed"
        pd.write_text("1")
        snap = state / "freepps_defaults"
        snap.write_text(f"{pd}|0\n")
        real_pd = function(battery, "bt_restore_freepps").replace('/sys/class/qcom-battery/pd_verifed', str(pd))
        shell(real_pd + '\nbt_restore_freepps', env)
        require(pd.read_text() == "0", "recorded FreePPS restore target not reached")
        shell(real_pd + '\ncat() { printf mismatch; }\nbt_restore_freepps', env, 1)
        require(snap.is_file(), "failed FreePPS restore erased evidence")
        real_pss = function(battery, "pss_state")
        for body, expected, rc in [('return 1', 'unknown', 1), ('return 0', 'unknown', 1),
                                   ('printf "disabledComponents:\\nPowerSaveService\\nenabledComponents:\\n"', 'disabled', 0),
                                   ('printf "Package com.miui.securitycenter"', 'enabled', 0)]:
            result = shell(real_pss + '\ndumpsys() { ' + body + '; }\npss_state', env, rc)
            require(result.stdout.strip() == expected, "PSS state mismatch")
        print("PASS recorded restore: FV/cloud/recorded FreePPS faults; cycle hardware-backed clear-config restore, conflicting/active unknown refused, valid higher hardware accepted; PSS unknown")
        print("KNOWN LIMIT cycle: no hardware + cleared config + displayed value equals possibly polluted history keeps K5 result; rc0 is not proof of physical cycle count")


def freepps_entry_regression():
    with tempfile.TemporaryDirectory(prefix="k5-freepps-entry-") as tmp:
        fake = pathlib.Path(tmp) / "core"
        (fake / "scripts/battery").mkdir(parents=True)
        (fake / "lib").mkdir()
        entry = fake / "scripts/battery/battery_freepps.sh"
        entry.write_text((K5 / "scripts/battery/battery_freepps.sh").read_text())
        (fake / "lib/battery.sh").write_text('log() { :; }\nbt_restore_freepps() { return 0; }\ncfg_set() { return 0; }\n')
        for command in ('boot', 'ensure', 'off', 'restore', 'status'):
            result = run('sh', str(entry), command)
            require(result.returncode == 0, f"disabled FreePPS {command} was not idempotent: {result.stderr}")
            if command == 'status': require('available=0' in result.stdout, 'FreePPS unavailable status missing')
        result = run('sh', str(entry), 'on')
        require(result.returncode != 0 and '能力暂不可用' in result.stderr, 'FreePPS on was not rejected')
        require(not list(fake.glob('bin/*')), 'FreePPS fixture unexpectedly created binary')
        print('PASS FreePPS entry: unavailable status, on rejected, boot/ensure/off/restore no binary startup')


def metadata_regression(core, common):
    require('PROP_FILE="$MODDIR/module.prop"' in core, 'core metadata must stay inside K5 root')
    with tempfile.TemporaryDirectory(prefix='k5-metadata-') as tmp:
        root = pathlib.Path(tmp)
        fake = root / 'core'
        fake.mkdir()
        parent = root / 'module.prop'
        child = fake / 'module.prop'
        parent.write_text('id=rezhale_toolbox\nversion=parent-version\ndescription=parent description\n')
        child.write_text('id=K5\nversion=child-version\ndescription=child description\n')
        parent_before = parent.read_bytes()
        temperature = root / 'fakesys/class/power_supply/battery/temp'
        temperature.parent.mkdir(parents=True)
        temperature.write_text('325')
        assignment = re.search(r'^PROP_FILE=.*$', core, re.M).group(0)
        build_version = re.search(r'^BUILD_VER=.*$', core, re.M).group(0)
        helpers = ''.join(function(common, name) for name in ('tc_set_desc', 'tc_now', 'tc_int', 'tc_uint', 'tc_mode_label'))
        real_update = function(core, 'update_status').replace('/sys/', str(root / 'fakesys') + '/')
        require('/sys/' not in real_update, 'metadata fixture reads real sysfs')
        code = helpers + function(core, 'set_desc') + real_update
        code += '\n' + assignment + '\n' + build_version + '\nupdate_status level_1\nprintf "%s\\n" "$BUILD_VER"'
        env = dict(os.environ, MODDIR=str(fake), LAST_DESC='', LAST_MODE='', LAST_DESC_TS='0')
        result = shell(code, env)
        require(result.stdout.strip() == 'child-version', 'core BUILD_VER was not read from K5 metadata')
        require(parent.read_bytes() == parent_before, 'core description update modified parent metadata')
        require('description=运行中｜一档｜32.5℃\n' in child.read_text(), 'real core update_status did not update child description')
        require('version=child-version\n' in child.read_text(), 'description update changed child version')
        print('PASS core metadata: real update_status/set_desc/tc_set_desc updates child description; parent bytes unchanged; build read from child')


def main():
    require((K5 / "config/battery.conf").is_file(), "missing battery config")
    require(not (K5 / "assets/ui").exists(), "K5 UI must not be copied")
    require(not (K5 / "assets/dtbo").exists(), "K5 DTBO assets must not be copied")
    for p in K5.rglob("*.sh"):
        result = run("sh", "-n", str(p))
        require(result.returncode == 0, f"shell syntax error: {p}: {result.stderr}")
        require('/k5' not in p.read_text(), f"obsolete deployment path remains: {p}")
    core = (K5 / "scripts/thermal_core.sh").read_text()
    battery = (K5 / "lib/battery.sh").read_text()
    common = (K5 / "lib/common.sh").read_text()
    stop = (K5 / "stop.sh").read_text()
    init = (K5 / "init.sh").read_text()
    require("bt_dtbo_flow" not in init and "bt_install" not in init, "init must not run installer/DTBO")
    require("tc_settings_valid" in init, "init settings validator missing")
    require("/data/adb/modules/HyperOS_XJ" not in "".join(p.read_text(errors="ignore") for p in K5.rglob("*.sh")),
            "old hard-coded module path remains")
    with tempfile.TemporaryDirectory(prefix="k5-json-") as tmp:
        default = (K5 / "assets/defaults/default_settings.json").read_text()
        config = pathlib.Path(tmp) / "settings.json"
        config.write_text(default)
        require(settings_valid(config), "default settings were rejected")
        cases = {
            "truncated": default.rsplit("}", 1)[0],
            "duplicate close": default + "}\n",
            "duplicate key": default.replace('  "schema": 2,', '  "schema": 2,\n  "schema": 2,'),
            "trailing comma": default.replace('  "power_custom_w": 30', '  "power_custom_w": 30,'),
            "unescaped quote": default.replace('  "game_apps": "",', '  "game_apps": "bad "quote"",'),
        }
        for label, content in cases.items():
            config.write_text(content)
            require(not settings_valid(config), f"accepted invalid settings: {label}")
    with tempfile.TemporaryDirectory(prefix="k5-deploy-") as tmp:
        fake = pathlib.Path(tmp)
        pool = fake / "assets/baa/pool/haotian"
        pool.mkdir(parents=True)
        for name in ("normal.json", "normal_nocloud.json", "normal_plain.json", "normal_nocloud_plain.json",
                     "stock_BAA_config_haotian.json", "payload_BAA_config_haotian.json"):
            (pool / name).write_text("{}\n")
        env = dict(os.environ, MODDIR=tmp)
        deploy = function(battery, "bt_deploy_payload")
        shell(deploy + '\nBT_CODE=haotian; BT_SUPPORTED=1; bt_deploy_payload && bt_deploy_payload', env)
        require(pool.is_dir() and (fake / "state/baa/payload_BAA_config_haotian.json").is_file(), "repeated deploy removed assets")
        before = (fake / "state/baa/payload_BAA_config_haotian.json").read_bytes()
        shell(deploy + '\nBT_CODE=unknown; BT_SUPPORTED=0; bt_deploy_payload', env)
        require((fake / "state/baa/payload_BAA_config_haotian.json").read_bytes() == before, "unknown device erased payload")
    metadata_regression(core, common)
    integer_settings_regression()
    escaped_settings_regression()
    config_regression(battery)
    battery_restore_regression(battery)
    thermal_restore_regression(core, common)
    thermal_apply_regression(core, common)
    stop_restore_regression(stop, battery)
    service_and_identity_regression(stop)
    recorded_resources_regression(battery)
    freepps_entry_regression()
    print("K5 runtime regression: PASS (syntax, settings, deployment, concurrency, restore fault injection; no real sysfs/proc writes)")


if __name__ == "__main__":
    main()
