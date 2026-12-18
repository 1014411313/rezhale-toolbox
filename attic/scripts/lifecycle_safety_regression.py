#!/usr/bin/env python3
"""Sandbox regression for daemon ownership, uninstall drain, and archive retention."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DAEMON = ROOT / "engine/xjdaemon.sh"
UNINSTALL = ROOT / "dist/HyperOS_XJ_New/uninstall.sh"
XJCTL = ROOT / "engine/xjctl.sh"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def shell(command: str, *, env: dict[str, str], timeout: float = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["sh", "-c", command], env=env, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)


def dangerous_events(lines: list[str]) -> list[str]:
    return [line for line in lines if line.startswith(("ctl:", "node-write:", "hardware-write:"))]


def extract(source: str, start: str, end: str) -> str:
    return source.split(start, 1)[1].split(end, 1)[0]


def lock_harness(tmp: Path) -> tuple[Path, dict[str, str]]:
    source = DAEMON.read_text()
    functions = source[source.index("proc_starttime() {"):source.index("screen_on() {")]
    ctl_source = XJCTL.read_text()
    mutates = ctl_source[ctl_source.index("xjctl_mutates() {"):ctl_source.index("\n}\n\ncase \"${XJCTL_LOCK_MODE:-}\"") + 2]
    tmp.mkdir(parents=True, exist_ok=True)
    fixture = tmp / "module/engine/xjdaemon.sh"
    fixture.parent.mkdir(parents=True, exist_ok=True)
    fixture.write_text("""#!/system/bin/sh
STATE=$TEST_STATE
MODDIR=$TEST_MODULE
DIR=$TEST_MODULE/engine
LOCKDIR=$STATE/daemon.lock.d
LOCKFILE=$TEST_LOCKFILE
INSTANCE_LOCKFILE=$TEST_INSTANCE_LOCKFILE
UNINSTALLING=$STATE/uninstalling
. /dev/null
log() { printf '%s\\n' "$*" >> "$TEST_LOG"; }
run_tick() {
  printf 'tick-start\\n' >> "$TEST_EVENTS"
  sleep "${TEST_HOLD:-0}"
  printf 'tick-end\\n' >> "$TEST_EVENTS"
}
config_set_stub() {
  [ "$1:$2" = setting:set ] || return 2
  mkdir "$TEST_CONFIG_LOCK" 2>/dev/null || return 1
  printf '%s=%s\\n' "$3" "$4" > "$TEST_CONFIG.tmp.$$" || { rmdir "$TEST_CONFIG_LOCK"; return 1; }
  mv -f "$TEST_CONFIG.tmp.$$" "$TEST_CONFIG" || { rm -f "$TEST_CONFIG.tmp.$$"; rmdir "$TEST_CONFIG_LOCK"; return 1; }
  printf 'config.changed\\n' >> "$TEST_EVENTS"
  rmdir "$TEST_CONFIG_LOCK"
}
""" + functions + "\n" + mutates + """
if [ "$1" = --locked ]; then
  mode=$2
  shift 2
  locked_dispatch "$mode" || exit $?
  case "$mode" in
    daemon) run_locked tick ;;
    once|tick) run_tick ;;
    uninstall) printf 'pps-restore\\n' >> "$TEST_EVENTS" ;;
    ctl) printf 'ctl:%s\\n' "$*" >> "$TEST_EVENTS" ;;
  esac
  exit $?
fi
case "$1" in
  --once) run_locked once ;;
  --uninstall-restore) run_locked uninstall ;;
  --xjctl)
    shift
    if xjctl_mutates "$@"; then
      run_locked ctl "$@"
    else
      config_set_stub "$@"
    fi
    exit $? ;;
  *) run_locked "$1" ;;
esac
""")
    fixture.chmod(0o755)
    state = tmp / "state"
    state.mkdir()
    events = tmp / "events"
    events.write_text("")
    env = dict(os.environ, TEST_STATE=str(state), TEST_MODULE=str(tmp / "module"),
               TEST_LOCKFILE=str(tmp / "node.write.lock"),
               TEST_INSTANCE_LOCKFILE=str(tmp / "daemon.instance.lock"),
               TEST_EVENTS=str(events), TEST_LOG=str(tmp / "log"),
               TEST_CONFIG=str(tmp / "settings.conf"),
               TEST_CONFIG_LOCK=str(tmp / "config.write.lock"),
               XJ_DAEMON_LOCKFILE=str(tmp / "node.write.lock"),
               XJ_DAEMON_INSTANCE_LOCKFILE=str(tmp / "daemon.instance.lock"),
               PATH=os.environ.get("PATH", "/usr/bin:/bin"))
    (tmp / "module/engine").mkdir(parents=True, exist_ok=True)
    return fixture, env


def test_single_owner_and_once(tmp: Path) -> None:
    fixture, env = lock_harness(tmp)
    env["TEST_HOLD"] = "1"
    first = subprocess.Popen(["sh", str(fixture), "daemon"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 3
    events = Path(env["TEST_EVENTS"])
    while "tick-start" not in events.read_text() and time.monotonic() < deadline:
        time.sleep(0.02)
    require("tick-start" in events.read_text(), "first daemon never entered the owned tick")
    second = shell(f"sh {fixture} daemon", env=env)
    require(second.returncode != 0, "second startup unexpectedly acquired the held node lock")
    once = shell(f"sh {fixture} --once", env=env)
    require(once.returncode != 0, "--once bypassed the held daemon node lock")
    setting = shell(f"sh {fixture} --xjctl setting set enabled false", env=env)
    require(setting.returncode == 0, f"setting update was blocked by the held daemon node lock: {setting.stderr}")
    require(Path(env["TEST_CONFIG"]).read_text() == "enabled=false\n",
            "setting update did not use the mocked configuration-write path")
    event_lines = events.read_text().splitlines()
    require("config.changed" in event_lines, "setting update did not publish the mocked config.changed event")
    require(len(dangerous_events(event_lines)) == 0,
            f"setting update recorded dangerous hardware events while daemon held the node lock: {event_lines}")
    for command in ("power set fast", "thermal set level_2"):
        writer = shell(f"sh {fixture} --xjctl {command}", env=env)
        require(writer.returncode != 0, f"hardware mutator bypassed the held daemon node lock: {command}")
        require(len(dangerous_events(events.read_text().splitlines())) == 0,
                f"hardware mutation recorded a dangerous event while daemon held the node lock: {command}")
    first.communicate(timeout=5)
    require(first.returncode == 0, "first daemon fixture failed")
    lines = events.read_text().splitlines()
    require(lines.count("tick-start") == 1 and lines.count("tick-end") == 1,
            f"competing startup produced unexpected writes: {lines}")
    for command in ("power set fast", "thermal set level_2"):
        writer = shell(f"sh {fixture} --xjctl {command}", env=env)
        require(writer.returncode == 0,
                f"hardware mutator could not acquire the shared writer lock after a daemon tick: {command}")
    lines = events.read_text().splitlines()
    require(sum(line.startswith("ctl:") for line in lines) == 2,
            f"hardware commands did not produce exactly two post-release ctl events: {lines}")


def test_inflight_drain(tmp: Path) -> None:
    fixture, env = lock_harness(tmp)
    env["TEST_HOLD"] = "1"
    events = Path(env["TEST_EVENTS"])
    daemon = subprocess.Popen(["sh", str(fixture), "daemon"], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 3
    while "tick-start" not in events.read_text() and time.monotonic() < deadline:
        time.sleep(0.02)
    require("tick-start" in events.read_text(), "in-flight tick did not start")
    marker = Path(env["TEST_STATE"]) / "uninstalling"
    marker.write_text("stop\\n")
    once = shell(f"sh {fixture} once", env=env)
    require(once.returncode != 0, "new tick entered after uninstall marker")
    writer = shell(f"sh {fixture} --xjctl power set fast", env=env)
    require(writer.returncode != 0, "hardware writer entered during uninstall drain")
    uninstall = subprocess.Popen(["sh", str(fixture), "uninstall"], env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    daemon.communicate(timeout=5)
    uninstall.communicate(timeout=5)
    require(daemon.returncode == 0 and uninstall.returncode == 0,
            "in-flight drain or locked restore failed")
    lines = events.read_text().splitlines()
    require(lines == ["tick-start", "tick-end", "pps-restore"],
            f"PPS restore overlapped or preceded in-flight node writes: {lines}")
    require(len(dangerous_events(lines)) == 0,
            f"dangerous hardware events were recorded during uninstall contention: {lines}")
    require(lines.index("pps-restore") > lines.index("tick-end"),
            "PPS restore ran before the held writer completed")


def archive_functions() -> str:
    source = UNINSTALL.read_text()
    return source[source.index("hash_tree() ("):source.index("make_user_backup() {")]


def test_archive_validation(tmp: Path) -> None:
    tmp.mkdir(parents=True, exist_ok=True)
    functions = archive_functions()
    stage = tmp / "stage/data"
    stage.mkdir(parents=True)
    (stage / "config").mkdir()
    (stage / "config/settings.json").write_text('{"enabled":true}\\n')
    (stage / "battery/state").mkdir(parents=True)
    (stage / "battery/state/restore").write_text("origin=1\\n")
    verify = tmp / "verify"
    verify.mkdir()
    env = dict(os.environ, ARCHIVE_TMP=str(tmp), ARCHIVE_VERIFY=str(tmp / "verify"))
    for suffix, kind in (("zip", "zip"), ("tar.gz", "tar")):
        archive = tmp / ("data." + suffix)
        if kind == "zip":
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
                for path in stage.rglob("*"):
                    if path.is_file():
                        zf.write(path, path.relative_to(tmp / "stage"))
        else:
            with tarfile.open(archive, "w:gz") as tf:
                tf.add(stage, arcname="data")
        shutil.rmtree(verify)
        verify.mkdir()
        env.update(ARCHIVE=str(archive), ARCHIVE_KIND=kind)
        result = shell(functions + '''
verify_archive "$ARCHIVE" "$ARCHIVE_KIND" "$ARCHIVE_TMP"
''', env=env)
        require(result.returncode == 0, f"valid {kind} snapshot failed verification: {result.stderr}")
        require(Path(str(archive) + ".verified").is_file(), f"{kind} manifest was not created")
        archive.write_bytes(b"corrupt archive")
        Path(str(archive) + ".verified").unlink(missing_ok=True)
        shutil.rmtree(verify)
        verify.mkdir()
        result = shell(functions + '''
verify_archive "$ARCHIVE" "$ARCHIVE_KIND" "$ARCHIVE_TMP"
''', env=env)
        require(result.returncode != 0, f"corrupt {kind} snapshot passed verification")


def test_restore_failure_retention_guards() -> None:
    source = UNINSTALL.read_text()
    guard = 'if [ -z "$_restore_failed" ] && [ "$_backup_ok" = 1 ] && [ "$_recovery_ok" = 1 ]; then'
    require(guard in source, "cleanup is not gated on all restores, verified backup, and recovery kit")
    require('rm -rf "$DATA_DIR"' not in source, "user data root can be deleted")
    require(source.index(guard) < source.index("find \"$MODDIR\""), "module cleanup precedes the success gate")
    require("uninstall.restore.results" in source and "log_failure" in source,
            "restore results are not recorded for reporting")
    require("RECOVERY_ENTRY" in source and "copy_recovery_bundle" in source,
            "independent recovery entrypoint is missing")
    require("DTBO 备份路径本轮跳过" in source, "DTBO skip is not explicit")
    require('rm -rf "$DATA_DIR/battery/state/dtbo_backup"' not in source and
            'rm -rf "$DATA_DIR/thermal' not in source,
            "critical DTBO or thermal backup can be deleted from the user data root")
    require("/data/local/tmp/xj_rear.conf" not in source and
            'rm -rf "$DOWNLOAD"' not in source and 'rm -f "$DOWNLOAD"' not in source,
            "uninstall touches the hook fallback or user Download files")
    require('rm -rf "$RECOVERY_DIR"' in source and source.index(guard) < source.index('rm -rf "$RECOVERY_DIR"'),
            "recovery bundle cleanup is not behind the full success gate")
    require(source.count("cleanup_state_markers") == 2 and
            source.index("if cleanup_state_markers; then") > source.index("if write_uninstall_report; then") and
            "_module_clean=0" in source[source.index("if cleanup_state_markers; then"):],
            "state marker cleanup is not gated and checked after report validation")
    require('rm -f "${BACKUP_BASE}.zip"' not in source and
            'rm -f "${BACKUP_BASE}.tar.gz"' not in source,
            "failed backup verification deletes generated user archive artifacts")
    require('rm -rf "$MODDIR"' in source and
            'case "${MODDIR%/*}" in\n        /data/adb/modules|/data/adb/modules_update)' in source,
            "module removal is not constrained to a direct module child")


def test_marker_cleanup_is_exact(tmp: Path) -> None:
    source = UNINSTALL.read_text()
    function = source[source.index("cleanup_state_markers() {"):source.index("\n}\n\n[ -d \"$STATE\" ]") + 2]
    state = tmp / "state"
    (state / "daemon.lock.d").mkdir(parents=True)
    owned = ("uninstalling", "uninstall.started", "daemon.pid", "daemon.owner", "boot.pid",
             "uninstall.restore.results", "daemon.lock.d/pid")
    unrelated = ("config.json", "cache", "other.state", "thermal_backup", "user_file")
    for item in owned + unrelated:
        path = state / item
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("keep-or-remove")
    result = shell(function + '\ncleanup_state_markers\n', env=dict(os.environ, STATE=str(state)))
    require(result.returncode == 0, f"isolated marker cleanup failed: {result.stderr}")
    require(all(not (state / item).exists() for item in owned), "owned stop/daemon markers were not cleared")
    require(all((state / item).exists() for item in unrelated), "marker cleanup removed unrelated state data")


def _copy_system_binary(name: str, root: Path) -> None:
    binary = shutil.which(name)
    require(binary is not None, f"required system command is unavailable: {name}")
    target = root / "bin" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(binary, target)
    result = subprocess.run(["ldd", binary], text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, check=False)
    require(result.returncode == 0, f"cannot inspect trusted system binary {binary}: {result.stderr}")
    for line in result.stdout.splitlines():
        if "=>" in line:
            path = line.split("=>", 1)[1].strip().split(" ", 1)[0]
            if path.startswith("/"):
                dependency = Path(path)
            else:
                continue
        elif line.lstrip().startswith("/"):
            dependency = Path(line.strip().split(" ", 1)[0])
        else:
            continue
        destination = root / dependency.relative_to("/")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            shutil.copy2(dependency, destination)


def _install_chroot_commands(root: Path) -> None:
    for command in ("sh", "date", "stat", "sed", "tr", "grep", "awk", "find", "cp", "rm",
                    "mkdir", "chmod", "cat", "sha256sum", "wc", "unzip", "zip", "tar",
                    "sleep", "kill", "ps", "rmdir", "cmp", "sort"):
        _copy_system_binary(command, root)
    system_sh = root / "system/bin"
    system_sh.mkdir(parents=True, exist_ok=True)
    (system_sh / "sh").symlink_to("/bin/sh")
    (root / "dev").mkdir(exist_ok=True)
    (root / "dev/null").touch()
    (root / "proc").mkdir(exist_ok=True)


def test_uninstall_full_flow_sandbox(tmp: Path) -> None:
    source_bytes = UNINSTALL.read_bytes()
    marker_names = ("uninstalling", "uninstall.started", "daemon.pid", "daemon.owner", "boot.pid",
                    "daemon.lock.d/pid", "uninstall.restore.results")
    cleanup_failures = {
        "contents-remove-fail": "模块内容清理失败或仍有直接子项；未启动目录删除，独立恢复包已保留",
        "final-rmdir-fail": "延迟目录删除失败或验证不通过；独立恢复包已保留",
    }
    cleanup_success = "模块内容清理及延迟目录删除均已验证成功"
    safety_failures = ("marker-cleanup-fail", "report-write-fail")
    run_timestamp = "20261207_000001"
    user_files = {"config/settings.json": b'{"enabled":true}\\n',
                  "log/user.log": b"keep-log\\n",
                  "thermal/backups/user.conf": b"keep-thermal\\n",
                  "battery/state/dtbo_backup/image.bin": b"keep-dtbo",
                  "battery/state/other.state": b"keep-state\\n",
                  "state/config.json": b"keep-state-config\\n",
                  "state/cache": b"keep-state-cache\\n"}
    for case in ("restore-fail", "backup-fail", "recovery-fail", *cleanup_failures, *safety_failures, "success"):
        root = tmp / case
        require(root.is_relative_to(tmp) and not root.exists(), f"unsafe or reused chroot root: {root}")
        module = root / "data/adb/modules/rezhale_toolbox"
        data = root / "data/adb/rezhale_toolbox"
        download = root / "sdcard/Download"
        state = data / "state"
        module.mkdir(parents=True)
        download.mkdir(parents=True)
        (module / "engine").mkdir()
        _install_chroot_commands(root)
        script = module / "uninstall.sh"
        script.write_bytes(source_bytes)
        require(script.read_bytes() == source_bytes, f"{case}: uninstall source copy differs")
        (module / "module.prop").write_text("id=rezhale_toolbox\\n")
        (state / "daemon.lock.d").mkdir(parents=True)
        for relative, content in user_files.items():
            path = data / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        for marker in marker_names[:-1]:
            (state / marker).write_text("owned\\n")
        for filename in ("user.zip", "user.tar", "user.verified", "user-report.txt"):
            (download / filename).write_bytes(b"user-download\\n")
        app_data = root / "data/adb/app-private/user.db"
        app_data.parent.mkdir(parents=True, exist_ok=True)
        app_data.write_bytes(b"app-uninvolved")
        (module / "engine/xjctl.sh").write_text("#!/system/bin/sh\\n")
        (module / "engine/xjdaemon.sh").write_text("""#!/system/bin/sh
[ "$1" = --uninstall-restore ] || exit 90
case "$XJ_UNINSTALL_CASE" in
  restore-fail) printf '背屏叠加/时钟|1\\n' > /data/adb/rezhale_toolbox/state/uninstall.restore.results ;;
  *) for label in '背屏叠加/时钟' 'BAA挂载与PSS' 'smart_fv与循环计数' '充电节点' '禁用引擎' '温控默认' '公版PPS验证节点'; do printf '%s|0\\n' "$label"; done > /data/adb/rezhale_toolbox/state/uninstall.restore.results ;;
esac
exit 0
""")
        for command in ("cp", "zip", "tar"):
            tool = root / "bin" / command
            real_tool = tool.read_bytes()
            if command == "cp":
                wrapper = '''#!/bin/sh
for arg do
  case "$XJ_UNINSTALL_CASE:$arg" in
    recovery-fail:*engine*) exit 1 ;;
    backup-fail:/data/adb/rezhale_toolbox) exit 1 ;;
  esac
done
exec /bin/cp.real "$@"
'''
                tool.write_text(wrapper)
                tool.chmod(0o755)
                (root / "bin/cp.real").write_bytes(real_tool)
                (root / "bin/cp.real").chmod(0o755)
            else:
                tool.write_text(f'''#!/bin/sh
[ "$XJ_UNINSTALL_CASE" != backup-fail ] || exit 1
exec /bin/{command}.real "$@"
''')
                tool.chmod(0o755)
                (root / f"bin/{command}.real").write_bytes(real_tool)
                (root / f"bin/{command}.real").chmod(0o755)
        module_operand = "/" + module.relative_to(root).as_posix()
        report_path = download / f"rezhale_toolbox_uninstall_{run_timestamp}_report.txt"
        if case == "report-write-fail":
            report_path.mkdir()
        cleanup_trace = root / "cleanup.trace"
        cleanup_trace.touch()
        for name, wrapper in {
            "find": '''#!/bin/sh
if [ "${1:-}" = "$XJ_FIXTURE_MODDIR" ]; then
  case " $* " in
    *' -exec rm -rf {} + '*)
      printf 'find:%s\\n' "$1" >> /cleanup.trace || exit 91
      [ "$XJ_UNINSTALL_CASE" != contents-remove-fail ] || exit 1 ;;
  esac
fi
exec /bin/find.real "$@"
''',
            "rm": '''#!/bin/sh
if [ "$#" -eq 2 ] && [ "$1" = -rf ]; then
  if [ "$2" = "$XJ_FIXTURE_MODDIR" ]; then
    printf 'rm:%s\\n' "$2" >> /cleanup.trace || exit 91
    [ "$XJ_UNINSTALL_CASE" != final-rmdir-fail ] || exit 1
  fi
  case "$2" in
    /sdcard/Download/rezhale_toolbox_uninstall_*_recovery)
      if [ -f "$2/module_cleanup.result" ]; then
        IFS= read -r record < "$2/module_cleanup.result"
        printf 'recovery:%s:%s\\n' "$2" "$record" >> /cleanup.trace
      fi ;;
  esac
fi
if [ "$XJ_UNINSTALL_CASE" = marker-cleanup-fail ]; then
  for arg do
    if [ "$arg" = /data/adb/rezhale_toolbox/state/daemon.pid ]; then
      printf 'marker:%s\\n' "$arg" >> /cleanup.trace || exit 91
      exit 1
    fi
  done
fi
exec /bin/rm.real "$@"
''',
        }.items():
            tool = root / "bin" / name
            tool.rename(tool.with_suffix(".real"))
            tool.write_text(wrapper)
            tool.chmod(0o755)
        date_tool = root / "bin/date"
        date_tool.rename(root / "bin/date.real")
        (root / "bin/date").write_text('''#!/bin/sh
case "$*" in
  *%Y%m%d_%H%M%S*) printf '%s\\n' "$XJ_FIXTURE_TIMESTAMP" ;;
  *) exec /bin/date.real "$@" ;;
esac
''')
        (root / "bin/date").chmod(0o755)
        module_token = os.urandom(16).hex()
        for directory in (module, state, download):
            (directory / ".xj-fixture").write_text(module_token)
        env = {"PATH": "/bin:/usr/bin", "XJ_UNINSTALL_CASE": case, "HOME": "/tmp",
               "XJ_FIXTURE_MODDIR": module_operand, "XJ_FIXTURE_TOKEN": module_token,
               "XJ_FIXTURE_TIMESTAMP": run_timestamp}
        require(root.parent == tmp and root.resolve() == Path(os.path.realpath(root)) and
                all(not p.is_symlink() or p.is_relative_to(root) and
                    (not os.readlink(p).startswith("/") or os.readlink(p) == "/bin/sh")
                    for p in root.rglob("*")), f"{case}: chroot tree contains an escaping symlink")
        fixture_guard = '''
for directory in "$XJ_FIXTURE_MODDIR" /data/adb/rezhale_toolbox/state /sdcard/Download; do
  token=$(cat "$directory/.xj-fixture") || exit 89
  case "$token" in
    "$XJ_FIXTURE_TOKEN"*) ;;
    *) printf 'uninstall fixture boundary check failed: %s\\n' "$directory" >&2; exit 89 ;;
  esac
done
exec /bin/sh "$XJ_FIXTURE_MODDIR/uninstall.sh"
'''
        command = ["/usr/sbin/chroot", str(root), "/bin/sh", "-c", fixture_guard]
        require(command[0] == "/usr/sbin/chroot" and command[1] == str(root) and
                str(root) == str(tmp / case), f"{case}: child argv does not target only its temporary chroot")
        result = subprocess.run(command, cwd=root, env=env, text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=30)
        failed = case != "success"
        require((result.returncode == 0) != failed,
                f"unexpected {case} exit={result.returncode} stdout={result.stdout} stderr={result.stderr}")
        require(data.is_dir(), f"{case}: DATA_DIR was removed")
        for relative, expected in user_files.items():
            path = data / relative
            require(path.is_file() and path.read_bytes() == expected,
                    f"{case}: user data changed or missing: {relative}")
        require(app_data.read_bytes() == b"app-uninvolved", f"{case}: unrelated App data changed")
        for filename in ("user.zip", "user.tar", "user.verified", "user-report.txt"):
            require((download / filename).read_bytes() == b"user-download\\n",
                    f"{case}: user Download file changed or missing: {filename}")
        recovery_dirs = list(download.glob("rezhale_toolbox_uninstall_*_recovery"))
        if case in cleanup_failures:
            require(module.is_dir() and script.is_file() and script.read_bytes() == source_bytes,
                    f"{case}: module directory or uninstall script was not retained intact")
            require(all((state / marker).is_file() for marker in marker_names),
                    f"{case}: state marker or restore result was removed")
        elif case in safety_failures:
            require(not module.exists() and (state / "uninstalling").is_file(),
                    f"{case}: deleted module or missing stop marker after final safety-gate failure")
            if case == "marker-cleanup-fail":
                require((state / "daemon.pid").is_file(), "marker-cleanup-fail: failed marker was not retained")
            else:
                require(all((state / marker).is_file() for marker in marker_names),
                        "report-write-fail: markers were cleared despite failed report validation")
        elif failed:
            require(module.is_dir() and script.is_file() and script.read_bytes() == source_bytes,
                    f"{case}: module directory or uninstall script was not retained intact")
            require(all((state / marker).is_file() for marker in marker_names),
                    f"{case}: state marker or restore result was removed")
        else:
            require(not module.exists(), "success: module directory was not removed")
            require(not any((state / marker).exists() for marker in marker_names),
                    "success: owned stop/daemon marker survived")
        if failed:
            require(len(recovery_dirs) == 1, f"{case}: recovery bundle was not retained")
        else:
            require(not recovery_dirs, "success: current recovery bundle was not cleaned")

        trace = cleanup_trace.read_text().splitlines()
        expected_trace = []
        if case in cleanup_failures or case in safety_failures or not failed:
            reports = list(download.glob("rezhale_toolbox_uninstall_*_report.txt"))
            archives = list(download.glob("rezhale_toolbox_uninstall_*.zip"))
            require(len(archives) == 1 and (case == "report-write-fail" or len(reports) == 1),
                    f"{case}: expected one verified ZIP and the expected report state")
            archive, = archives
            archive_operand = "/" + archive.relative_to(root).as_posix()
            manifest = Path(str(archive) + ".verified")
            require(manifest.is_file() and manifest.read_text().splitlines() == [
                f"file={archive_operand}", f"size={archive.stat().st_size}",
                f"sha256={hashlib.sha256(archive.read_bytes()).hexdigest()}",
            ], f"{case}: generated verification manifest is missing or does not match the archive")
            recovery_entry = next(line.split(": ", 1)[1].split("（", 1)[0]
                                  for line in result.stdout.splitlines() if line.startswith("独立恢复入口:"))
            recovery = root / recovery_entry.lstrip("/")
            recovery = recovery.parent
            recovery_operand = "/" + recovery.relative_to(root).as_posix()
            require(f"独立恢复入口: {recovery_operand}/recovery.sh（" in result.stdout,
                    f"{case}: archive and reported recovery bundle do not belong to the same run")
            outcome = cleanup_failures.get(case, cleanup_success)
            if case == "report-write-fail":
                require(report_path.is_dir() and not any(p.is_file() for p in reports),
                        "report-write-fail: injected report path did not block report creation")
                require("卸载报告无法写入或验证" in result.stderr and
                        "卸载报告读取失败" in result.stderr,
                        f"report-write-fail: expected report failure diagnostics, got {result.stderr}")
            else:
                report = reports[0].read_text().splitlines()
                require(f"模块清理结果: {outcome}" in report and
                        any(line.startswith(f"用户数据备份: 已验证：{archive_operand}（") for line in report),
                        f"{case}: report does not record expected cleanup and verified backup results: {report}")
            expected_trace.append(f"find:{module_operand}")
            if case != "contents-remove-fail":
                expected_trace.append(f"rm:{module_operand}")
            if case == "marker-cleanup-fail":
                expected_trace.append("marker:/data/adb/rezhale_toolbox/state/daemon.pid")
            if case in cleanup_failures:
                require(f"还原失败：{outcome}" in result.stderr.splitlines(),
                        f"{case}: missing cleanup-specific stderr: {result.stderr}")
                require(recovery_dirs == [recovery] and os.access(recovery / "recovery.sh", os.X_OK),
                        f"{case}: executable recovery entrypoint was not retained")
                cleanup_record = recovery / "module_cleanup.result"
                require(cleanup_record.is_file() and cleanup_record.read_text().splitlines() == [f"module_cleanup={outcome}"],
                        f"{case}: missing or incorrect cleanup failure record in recovery bundle")
                for name in ("module.prop", "engine/xjctl.sh", "engine/xjdaemon.sh"):
                    saved = recovery / "module" / name
                    require(saved.is_file() and saved.stat().st_size > 0,
                            f"{case}: missing recovery resource: {name}")
                    live = module / name
                    require(case == "final-rmdir-fail" and not live.exists() or
                            case == "contents-remove-fail" and live.is_file()
                            and live.read_bytes() == saved.read_bytes(),
                            f"{case}: unexpected module resource state: {name}")
            elif case == "marker-cleanup-fail":
                require("白名单标记仍存在或删除失败" in result.stderr,
                        f"marker-cleanup-fail: missing marker cleanup failure diagnostic: {result.stderr}")
                record = recovery / "module_cleanup.result"
                require(record.is_file() and "module directory removed" in record.read_text(),
                        "marker-cleanup-fail: successful module removal was not recorded in recovery bundle")
            elif case == "report-write-fail":
                record = recovery / "module_cleanup.result"
                require(record.is_file() and "module directory removed" in record.read_text(),
                        "report-write-fail: successful module removal was not recorded in recovery bundle")
            else:
                expected_trace.append(f"recovery:{recovery_operand}:0|module directory removed")
        require(trace == expected_trace,
                f"{case}: unexpected deletion trace: {trace}; expected {expected_trace}; stderr={result.stderr}")
        print(f"uninstall chroot {case}: rc={result.returncode} trace={trace}; stderr={result.stderr!r}")


def test_boot_and_source_contracts() -> None:
    boot = (ROOT / "engine/boot.sh").read_text()
    daemon = DAEMON.read_text()
    require("UNINSTALLING=\"$STATE/uninstalling\"" in boot, "boot watcher does not honor uninstall marker")
    require("process_matches_daemon" in boot and "daemon.owner" in boot,
            "boot liveness does not validate exact daemon identity")
    require("--once)\n    run_locked once" in daemon, "--once does not use the shared node lock")
    require("locked_dispatch \"$_daemon_mode\" || exit $?" in daemon,
            "locked execution does not validate ownership")
    require("lock_fd_owned" in daemon and "fdinfo" in daemon,
            "lock descriptor ownership is not verified")
    require('if writer_lock_acquire; then' in daemon and
            'if locked_dispatch tick; then run_tick || _tick_rc=$?' in daemon and
            'writer_lock_release' in daemon,
            "resident daemon does not hold the shared lock around run_tick in its own shell")
    require('locked_dispatch tick && rear_boot_recover' in daemon,
            "boot rear recovery is outside the shared writer lock")
    ctl = (ROOT / "engine/xjctl.sh").read_text()
    require("LOCKFILE=/data/adb/rezhale_toolbox.daemon.write.lock" in ctl and
            "xjctl_lock_owned" in ctl and 'xjctl_mutates "$@"' in ctl,
            "xjctl mutating commands do not verify/use the shared writer lock")
    mutates = extract(ctl, "xjctl_mutates() {", "\n}\n\ncase \"${XJCTL_LOCK_MODE:-}\"")
    require('setting:set' not in mutates and 'power:set' in mutates and 'thermal:set' in mutates,
            "xjctl mutation routing no longer excludes only setting:set while retaining hardware setters")
    require('case "$3" in on|off|restore) return 0 ;; esac' in ctl,
            "battery PPS restore does not enter the shared writer lock")
    require(daemon.index("uninstall_step '公版PPS验证节点'") < daemon.index('rm -f "$STATE/daemon.pid"'),
            "uninstall removes daemon liveness markers before PPS restore")
    pps = (ROOT / "engine/lib/pps.sh").read_text()
    require('if [ "${XJ_UNINSTALL_RESTORE:-0}" != 1 ]; then' in pps and
            'pps_unplugged || { echo' in pps,
            "PPS restore does not retain its unplugged-state guard during locked uninstall")
    restore_failure_exit = '[ "$UNINSTALL_RESTORE_FAILED" = 0 ] || exit 1'
    marker_cleanup = 'rm -f "$STATE/daemon.pid" "$STATE/daemon.owner" "$LOCKDIR/pid"'
    require(restore_failure_exit in daemon and marker_cleanup in daemon and
            daemon.index(restore_failure_exit) < daemon.index(marker_cleanup),
            "daemon liveness markers are removed before restore failures abort uninstall")
    uninstall = UNINSTALL.read_text()
    require(': > "$UNINSTALLING"' in uninstall and 'rm -f "$UNINSTALLING"' not in uninstall,
            "failed outer uninstall can clear the stop marker and restart daemon activity")
    require('battery_unlock_off || exit $?' in ctl and 'battery_cycle_clear || exit $?' in ctl and
            'battery_cycle_set "$3" || exit $?' in ctl,
            "xjctl battery mutation failures can be overwritten by status publication")
    require("daemon_lock_acquire" not in daemon and "rm -rf \"$LOCKDIR\"" not in daemon,
            "unsafe mkdir lock recovery remains")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="xj-lifecycle-") as raw:
        root = Path(raw)
        test_single_owner_and_once(root / "ownership")
        test_inflight_drain(root / "inflight")
        test_archive_validation(root / "archive")
        test_uninstall_full_flow_sandbox(root / "uninstall-flow")
    test_restore_failure_retention_guards()
    test_boot_and_source_contracts()
    print("lifecycle safety regression: PASS (single lock owner, once contention, inflight PPS restore drain, ZIP/tar integrity, failure-retention guards)")


if __name__ == "__main__":
    main()
