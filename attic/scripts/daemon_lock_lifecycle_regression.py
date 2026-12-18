#!/usr/bin/env python3
import argparse
import os
import shutil
import shlex
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANCHOR = 'locked_dispatch "$_daemon_mode" || exit $?\n'
INSTANCE_INVOKE = 'sh "$DIR/xjdaemon.sh" --locked "$mode" "$@" 8>&8\n'
DIST_INSTANCE_INVOKE = '      sh "$DIR/xjdaemon.sh" --locked "$mode" "$@" 8>&8\n'


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def safe_new_file(path, data, mode=0o600):
    path = Path(path)
    try:
        os.lstat(path)
    except FileNotFoundError:
        pass
    else:
        raise RuntimeError("refusing to create over existing path: " + str(path))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data if isinstance(data, bytes) else data.encode())
    return path


def safe_mkdir(path):
    Path(path).mkdir(mode=0o700)
    return Path(path)


def safe_replace_text(path, old, new, count=1):
    path = Path(path)
    info = os.lstat(path)
    require(stat.S_ISREG(info.st_mode), "refusing to rewrite non-regular file: " + str(path))
    text = path.read_text()
    require(text.count(old) == count,
            "expected %d match(es) in %s; got %d" % (count, path, text.count(old)))
    temp = path.with_name(path.name + ".replacement")
    safe_new_file(temp, text.replace(old, new, count).encode(), stat.S_IMODE(info.st_mode))
    os.replace(temp, path)


def copy_tree_regular(source, destination):
    source = Path(source)
    destination = safe_mkdir(destination)
    for current, dirs, files in os.walk(source, followlinks=False):
        current = Path(current)
        relative = current.relative_to(source)
        target_dir = destination / relative
        for name in list(dirs):
            src = current / name
            require(not src.is_symlink(), "source tree contains symlink: " + str(src))
            safe_mkdir(target_dir / name)
        for name in files:
            src = current / name
            info = os.lstat(src)
            require(stat.S_ISREG(info.st_mode), "source tree contains non-regular file: " + str(src))
            safe_new_file(target_dir / name, src.read_bytes(), stat.S_IMODE(info.st_mode))
    return destination


def command_result(command, env, timeout=10):
    result = subprocess.run(command, env=env, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=timeout)
    return result


def explain_result(result):
    return "rc=%d stdout=%r stderr=%r" % (result.returncode, result.stdout[-1200:], result.stderr[-1200:])


def wait_for_file(path, process, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if Path(path).is_file():
            return
        if process.poll() is not None:
            break
        time.sleep(0.02)
    output = ""
    if process.poll() is not None:
        try:
            output = process.communicate(timeout=1)[0] or ""
        except subprocess.TimeoutExpired:
            pass
    raise AssertionError("daemon failed to publish lifecycle-ready marker; process_rc=%r output=%r" %
                         (process.poll(), output))


def make_shell_provider(bin_dir, runtime_command):
    path = Path(bin_dir) / "sh"
    body = "#!/bin/sh\nexec %s \"$@\"\n" % " ".join(
        shlex.quote(str(part)) for part in runtime_command)
    safe_new_file(path, body, 0o700)
    return path


def make_toybox_flock_provider(bin_dir, toybox):
    busybox = Path(bin_dir) / "busybox"
    busybox_body = ('#!/bin/sh\n'
                    'if [ "$1" = flock ] && [ "${2:-}" != --help ] &&\n'
                    '   [ -e "$XJ_TEST_ROOT/cache.backend-failed" ]; then\n'
                    '  exit 73\n'
                    'fi\n'
                    'exec %s "$@"\n' % shlex.quote(str(toybox)))
    safe_new_file(busybox, busybox_body, 0o700)
    direct_flock = Path(bin_dir) / "flock"
    safe_new_file(direct_flock, "#!/bin/sh\nexit 127\n", 0o700)
    return busybox


def prepare_variant(source, temp_root, mutate):
    variant_name = "source" if source == ROOT / "engine" else "dist"
    variant_root = safe_mkdir(Path(temp_root) / variant_name)
    engine = copy_tree_regular(source, variant_root / "engine")
    env_file = engine / "lib/env.sh"
    for old, new in (
        ('MODDIR="/data/adb/modules/rezhale_toolbox"', 'MODDIR="$XJ_TEST_ENGINE"'),
        ('DATA_DIR="/data/adb/rezhale_toolbox"', 'DATA_DIR="$XJ_TEST_ROOT/data"'),
        ('CONFDIR="$DATA_DIR/config"', 'CONFDIR="$DATA_DIR/config"'),
    ):
        safe_replace_text(env_file, old, new)
    daemon = engine / "xjdaemon.sh"
    safe_replace_text(daemon, 'LOCKFILE=/data/adb/rezhale_toolbox.daemon.write.lock',
                      'LOCKFILE="$XJ_TEST_ROOT/writer.lock"')
    safe_replace_text(daemon,
                      '      flock_fd 8 -n 8 || { exec 8>&-; return 1; }\n',
                      '      [ "${XJ_TEST_RACE_ATTEMPTS:-0}" != 1 ] || printf "%s|attempt\\n" "$$" >> "$XJ_TEST_RACE_LOG"\n'
                      '      flock_fd 8 -n 8\n'
                      '      _lock_rc=$?\n'
                      '      [ "${XJ_TEST_RACE_ATTEMPTS:-0}" != 1 ] || printf "%s|result|%s\\n" "$$" "$_lock_rc" >> "$XJ_TEST_RACE_LOG"\n'
                      '      if [ "$_lock_rc" -ne 0 ]; then\n'
                      '        exec 8>&-\n'
                      '        return "$_lock_rc"\n'
                      '      fi\n')
    if mutate == "drop-instance-fd":
        instance_invoke = INSTANCE_INVOKE if source == ROOT / "engine" else DIST_INSTANCE_INVOKE
        require(instance_invoke in daemon.read_text(),
                "%s locked invocation shape changed" % variant_name)
        safe_replace_text(daemon, instance_invoke,
                          instance_invoke.replace('8>&8', '8>&-'))
        daemon_text = daemon.read_text()
        mutated_invocations = [line for line in daemon_text.splitlines()
                               if '--locked "$mode"' in line and "8>&" in line]
        require(len(mutated_invocations) == 1,
                "%s instance invocation missing after FD mutation" % variant_name)
        require("8>&8" not in mutated_invocations[0] and "8>&-" in mutated_invocations[0],
                "%s instance invocation still passes FD 8 after mutation" % variant_name)
    elif mutate == "lock-fd-owned":
        start = daemon.read_text().index("lock_fd_owned() {\n")
        end = daemon.read_text().index("\n}\n\nwriter_lock_acquire()", start) + 3
        safe_replace_text(daemon, daemon.read_text()[start:end], "lock_fd_owned() { return 0; }\n")
    hook = '''if [ "${XJ_TEST_LOCK_HOOK:-0}" = 1 ] && [ "$_daemon_mode" = daemon ]; then
  lock_fd_owned "$INSTANCE_LOCKFILE" || exit 88
  writer_lock_acquire || exit 90
  lock_fd_owned "$LOCKFILE" || exit 89
  printf '%s\\n' "$$" >> "$XJ_TEST_ENTERED" || exit 93
  printf '%s\\n' "$$" > "$XJ_TEST_INSTANCE_READY" || exit 92
  while [ ! -e "$XJ_TEST_INSTANCE_RELEASE" ]; do sleep 0.02; done
  writer_lock_release || exit 91
  exit 0
fi
'''
    safe_replace_text(daemon, ANCHOR, ANCHOR + hook)

    prefix = engine / "xjdaemon.prefix.sh"
    daemon_text = daemon.read_text()
    marker = "TICK_N=0\n"
    require(daemon_text.count(marker) == 1, "daemon function prefix marker changed")
    safe_new_file(prefix, daemon_text.split(marker, 1)[0].encode(), 0o600)
    helper = engine / "lock_helper.sh"
    helper_body = '''#!/bin/sh
. "$XJ_TEST_ENGINE/xjdaemon.prefix.sh"
case "$1" in
  writer-try)
    if writer_lock_acquire; then writer_lock_release; exit 0; fi
    exit 20
    ;;
  instance-try)
    find_flock || exit 22
    exec 8>"$INSTANCE_LOCKFILE" || exit 23
    case "$LOCK_KIND" in
      direct) "$LOCK_BIN" -n 8 ;;
      busybox) "$LOCK_BIN" flock -n 8 ;;
      *) exit 24 ;;
    esac
    rc=$?
    exec 8>&-
    [ "$rc" -eq 0 ] && exit 0
    exit 20
    ;;
  writer-check-negative)
    lock_fd_owned "$LOCKFILE" && exit 21
    exit 0
    ;;
  *) exit 2 ;;
esac
'''
    safe_new_file(helper, helper_body, 0o700)
    return engine, daemon, helper


def run_helper(shell_command, helper, mode, env):
    return command_result(shell_command + [str(helper), mode], env)


def run_start_race(daemon, shell_command, env, label):
    ready = Path(env["XJ_TEST_ROOT"]) / "race.ready"
    release = Path(env["XJ_TEST_ROOT"]) / "race.release"
    entered = Path(env["XJ_TEST_ROOT"]) / "race.entered"
    log = Path(env["XJ_TEST_ROOT"]) / "race.log"
    owner = Path(env["XJ_TEST_ROOT"]) / "data/state/daemon.owner"
    wrapper = Path(env["XJ_TEST_ROOT"]) / "race-launcher"
    runtime = " ".join(shlex.quote(str(part)) for part in shell_command)
    wrapper_body = '#!/bin/sh\nprintf "%%s|start\\n" "$$" >> "$XJ_TEST_RACE_LOG"\nexec %s "$@"\n' % runtime
    safe_new_file(wrapper, wrapper_body, 0o700)
    processes = []
    race_env = env.copy()
    race_env.update({"XJ_TEST_LOCK_HOOK": "1",
                     "XJ_TEST_INSTANCE_READY": str(ready),
                     "XJ_TEST_INSTANCE_RELEASE": str(release),
                     "XJ_TEST_ENTERED": str(entered),
                     "XJ_TEST_RACE_ATTEMPTS": "1",
                     "XJ_TEST_RACE_LOG": str(log)})
    try:
        for _ in range(8):
            processes.append(subprocess.Popen(
                [str(wrapper), str(daemon)], env=race_env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and not ready.is_file():
            if all(p.poll() is not None for p in processes):
                break
            time.sleep(0.02)
        if not ready.is_file():
            outputs = []
            for process in processes:
                if process.poll() is not None:
                    outputs.append(process.communicate()[0])
            raise AssertionError(label + ": no simultaneous start published ready: " + repr(outputs[-4:]))
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if sum(1 for p in processes if p.poll() is None) <= 1:
                break
            time.sleep(0.02)
        active = [p for p in processes if p.poll() is None]
        require(len(active) == 1, label + ": concurrent daemon starts did not leave exactly one lock holder")
        attempts = {}
        results = {}
        starts = set()
        for row in log.read_text().splitlines() if log.exists() else []:
            fields = row.split("|")
            if len(fields) == 2 and fields[1] == "start":
                starts.add(fields[0])
            elif len(fields) == 2 and fields[1] == "attempt":
                attempts[fields[0]] = attempts.get(fields[0], 0) + 1
            elif len(fields) == 3 and fields[1] == "result":
                results[fields[0]] = fields[2]
        pids = {str(process.pid) for process in processes}
        require(starts == pids, label + ": not all 8 launchers reached start marker: %r" % starts)
        require(set(attempts) == pids and all(count == 1 for count in attempts.values()),
                label + ": not all 8 contenders reached lock-attempt marker: %r" % attempts)
        require(set(results) == pids, label + ": lock result missing for contenders: %r" % results)
        require(sum(1 for rc in results.values() if rc == "0") == 1,
                label + ": expected exactly one successful instance lock: %r" % results)
        conflict_codes = {"1", "75"}
        unexpected = {pid: rc for pid, rc in results.items() if rc not in conflict_codes | {"0"}}
        require(not unexpected, label + ": non-conflict lock failures: %r" % unexpected)
        require(sum(1 for rc in results.values() if rc in conflict_codes) == 7,
                label + ": expected seven explicit lock conflicts: %r" % results)
        entries = entered.read_text().splitlines() if entered.exists() else []
        require(len(entries) == 1, label + ": concurrent starts double-entered writer lifecycle: %r" % entries)
        owner_pid = owner.read_text().splitlines()[0]
        require(entries[0] == owner_pid, label + ": writer entry and published owner differ")
        safe_new_file(release, "release\\n")
        for process in processes:
            rc = process.wait(timeout=10)
            if process is active[0]:
                require(rc == 0, label + ": race winner failed rc=%d" % rc)
            else:
                require(rc != 0, label + ": racing daemon contender unexpectedly succeeded")
        require(not owner.exists(), label + ": race winner left owner marker")
        print("PASS %s: 8 simultaneous starts; exactly one writer entry, owner cleanup" % label)
    finally:
        if not release.exists():
            safe_new_file(release, "cleanup\\n")
        for process in processes:
            if process.poll() is None:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)


def run_lifecycle(engine, daemon, helper, shell_command, env, label):
    ready = Path(env["XJ_TEST_ROOT"]) / "daemon.ready"
    release = Path(env["XJ_TEST_ROOT"]) / "daemon.release"
    entered = Path(env["XJ_TEST_ROOT"]) / "daemon.entered"
    owner = Path(env["XJ_TEST_ROOT"]) / "data/state/daemon.owner"

    for cycle in range(2):
        for marker in (ready, release):
            if marker.exists():
                marker.unlink()
        run_env = env.copy()
        run_env.update({"XJ_TEST_LOCK_HOOK": "1",
                        "XJ_TEST_INSTANCE_READY": str(ready),
                        "XJ_TEST_INSTANCE_RELEASE": str(release),
                        "XJ_TEST_ENTERED": str(entered)})
        process = subprocess.Popen(shell_command + [str(daemon)], env=run_env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            wait_for_file(ready, process)
            require(owner.is_file(), label + ": daemon owner not published")
            owner_pid = owner.read_text().splitlines()[0]
            require(owner_pid.isdigit(), label + ": invalid published owner PID")
            require(ready.read_text().strip() == owner_pid,
                    label + ": ready process does not match production owner")

            writer_contender = run_helper(shell_command, helper, "writer-try", env)
            require(writer_contender.returncode == 20,
                    label + ": competing writer was not refused: " + explain_result(writer_contender))

            instance_lock_contender = run_helper(shell_command, helper, "instance-try", env)
            require(instance_lock_contender.returncode == 20,
                    label + ": competing process acquired active instance lock: " +
                    explain_result(instance_lock_contender))
            instance_contender = command_result(shell_command + [str(daemon)], env)
            require(instance_contender.returncode != 0,
                    label + ": competing daemon instance was not refused: " + explain_result(instance_contender))
            require(owner.read_text().splitlines()[0] == owner_pid,
                    label + ": contender changed the active daemon owner")

            safe_new_file(release, "release\n")
            rc = process.wait(timeout=10)
            require(rc == 0, label + ": held daemon exit failed, rc=%d" % rc)
            require(not owner.exists(), label + ": EXIT cleanup left daemon owner behind")

            writer_reacquire = run_helper(shell_command, helper, "writer-try", env)
            require(writer_reacquire.returncode == 0,
                    label + ": writer lock not reacquirable after holder exit: " + explain_result(writer_reacquire))
            instance_reacquire = run_helper(shell_command, helper, "instance-try", env)
            require(instance_reacquire.returncode == 0,
                    label + ": instance lock not reacquirable after holder exit: " + explain_result(instance_reacquire))
            print("PASS %s: cycle %d; FD ownership, cross-exec instance lock, writer/instance contention, owner cleanup, release and reacquire" %
                  (label, cycle + 1))
        finally:
            if process.poll() is None:
                if not release.exists():
                    safe_new_file(release, "cleanup\n")
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)


def run_instance_fd_negative_control(daemon, shell_command, env, label):
    result = command_result(shell_command + [str(daemon)], env)
    log_file = Path(env["XJ_TEST_ROOT"]) / "data/log/engine.log"
    log_text = log_file.read_text() if log_file.is_file() else ""
    require(result.returncode != 0,
            label + ": daemon unexpectedly started after FD 8 pass-through removal: " + explain_result(result))
    require("locked dispatch missing flock descriptor" in log_text,
            label + ": failure did not come from missing instance-lock descriptor: " +
            explain_result(result) + " log=%r" % log_text[-1200:])
    require(not (Path(env["XJ_TEST_ROOT"]) / "daemon.ready").exists() and
            not (Path(env["XJ_TEST_ROOT"]) / "daemon.entered").exists(),
            label + ": daemon entered lifecycle without instance-lock FD 8")
    require(not (Path(env["XJ_TEST_ROOT"]) / "data/state/daemon.owner").exists(),
            label + ": daemon published an owner without instance-lock FD 8")
    print("PASS %s: FD 8 mutation rejected by locked dispatch before lifecycle entry" % label)


def run_cache_regression(engine, shell_command, env, label):
    prefix_text = (engine / "xjdaemon.prefix.sh").read_text()
    require(prefix_text.count("flock_probe() {\n  (\n") == 1,
            label + ": probe instrumentation anchor changed")
    prefix_text = prefix_text.replace(
        "flock_probe() {\n  (\n",
        "flock_probe() {\n  printf 'probe\\n' >> \"$XJ_TEST_ROOT/cache.$CACHE_ROLE.events\"\n"
        "  [ \"${CACHE_PROBE_FAIL:-0}\" != 1 ] || return 1\n  (\n  CACHE_IN_PROBE=1\n", 1)
    probe_end = '  exec 8>&-\n  )\n}\n\nfind_flock() {'
    require(prefix_text.count(probe_end) == 1,
            label + ": successful probe instrumentation anchor changed")
    prefix_text = prefix_text.replace(
        probe_end, '  exec 8>&-\n'
        '  printf "probe-ok\\n" >> "$XJ_TEST_ROOT/cache.$CACHE_ROLE.events"\n'
        '  )\n}\n\nfind_flock() {', 1)
    require(prefix_text.count('flock_fd() {\n  local fd="$1"\n') == 1,
            label + ": flock instrumentation anchor changed")
    prefix_text = prefix_text.replace(
        'flock_fd() {\n  local fd="$1"\n',
        'flock_fd() {\n  [ "${CACHE_IN_PROBE:-0}" = 1 ] || '
        'printf "flock %s\\n" "$*" >> "$XJ_TEST_ROOT/cache.$CACHE_ROLE.events"\n'
        '  local fd="$1"\n', 1)
    safe_new_file(engine / "xjdaemon.cache-prefix.sh", prefix_text)
    provider = safe_mkdir(Path(env["XJ_TEST_ROOT"]) / "cache-provider")
    real_flock = shutil.which("flock", path=env["PATH"])
    require(real_flock is not None, label + ": missing cache test provider")
    safe_new_file(provider / "flock",
                  '#!/bin/sh\n[ ! -e "$XJ_TEST_ROOT/cache.backend-failed" ] || exit 73\n'
                  'exec %s "$@"\n' % shlex.quote(real_flock), 0o700)
    driver = engine / "cache_helper.sh"
    safe_new_file(driver, '''#!/bin/sh
CACHE_ROLE=${1:-parent}
. "$XJ_TEST_ENGINE/xjdaemon.cache-prefix.sh"
if [ "$CACHE_ROLE" = contender ]; then
  [ -z "$LOCK_PROBE_OK" ] || exit 70
  if writer_lock_acquire; then
    printf 'contender\\n' >> "$XJ_TEST_ROOT/cache.writes"
    writer_lock_release
    exit 71
  fi
  [ -z "$LOCK_PROBE_OK" ] || exit 72
  exit 0
fi
for round in 1 2; do
  writer_lock_acquire || exit 74
  sh -c '[ "${LOCK_PROBE_OK+x}" != x ]' || exit 75
  sh "$0" contender 9>&- || exit 76
  printf 'parent\\n' >> "$XJ_TEST_ROOT/cache.writes"
  writer_lock_release || exit 77
done
printf 'two-rounds-complete\\n' >> "$XJ_TEST_ROOT/cache.parent.events"
: > "$XJ_TEST_ROOT/cache.backend-failed"
if writer_lock_acquire; then writer_lock_release; exit 78; fi
[ -z "$LOCK_PROBE_OK" ] || exit 79
rm -f "$XJ_TEST_ROOT/cache.backend-failed"
writer_lock_acquire || exit 80
writer_lock_release || exit 81
printf 'backend-recovered\\n' >> "$XJ_TEST_ROOT/cache.parent.events"
LOCK_BIN=
if writer_lock_acquire; then writer_lock_release; exit 82; fi
[ -z "$LOCK_PROBE_OK" ] || exit 83
writer_lock_acquire || exit 84
writer_lock_release || exit 85
LOCK_KIND=
if writer_lock_acquire; then writer_lock_release; exit 86; fi
[ -z "$LOCK_PROBE_OK" ] || exit 87
writer_lock_acquire || exit 88
writer_lock_release || exit 89
LOCK_PROBE_OK=
CACHE_PROBE_FAIL=1
if find_flock; then exit 90; fi
[ -z "$LOCK_PROBE_OK" ] || exit 91
CACHE_PROBE_FAIL=0
writer_lock_acquire || exit 92
writer_lock_release || exit 93
''', 0o700)
    cache_env = env.copy()
    cache_env["PATH"] = str(provider) + os.pathsep + env["PATH"]
    result = command_result(shell_command + [str(driver)], cache_env)
    require(result.returncode == 0,
            label + ": cache checks failed: " + explain_result(result))
    events = (Path(env["XJ_TEST_ROOT"]) / "cache.parent.events").read_text()
    rounds, recovery = events.split("two-rounds-complete\n", 1)
    probe_attempts = rounds.splitlines().count("probe")
    require(probe_attempts >= 1 and rounds.splitlines().count("probe-ok") == 1,
            label + ": two acquisitions did not reuse one successful probe")
    require(rounds.splitlines().count("flock 9 -n 9") == 2 and
            rounds.splitlines().count("flock 9 -u 9") == 2,
            label + ": cached writer did not really acquire/release twice")
    recovered = recovery.split("backend-recovered\n", 1)[0].splitlines()
    require(recovered.count("probe") == probe_attempts and
            recovered.count("probe-ok") == 1 and recovered.count("flock 9 -n 9") == 2,
            label + ": failed cached backend was not retried through a full probe")
    require((Path(env["XJ_TEST_ROOT"]) / "cache.writes").read_text().splitlines() ==
            ["parent", "parent"], label + ": competing writer performed a write")
    print("PASS %s: cache successful probe once, real lock/unlock twice, contenders denied; "
          "backend failure, missing fields and failed probe invalidate cache" % label)


def run_case(source, test_root, shell_name, shell_command, flock_mode, mutate):
    variant = "source" if source == ROOT / "engine" else "dist"
    case_root = safe_mkdir(Path(test_root) / (variant + "-" + shell_name + "-" + flock_mode))
    engine, daemon, helper = prepare_variant(source, case_root, mutate)
    provider = safe_mkdir(case_root / "provider-bin")
    make_shell_provider(provider, shell_command)
    path_parts = [str(provider)]
    path_parts.extend(os.environ.get("PATH", "").split(os.pathsep))
    env = os.environ.copy()
    env.update({"XJ_TEST_ROOT": str(case_root), "XJ_TEST_ENGINE": str(engine),
                "PATH": os.pathsep.join(path_parts)})
    require(not run_helper(shell_command, helper, "writer-check-negative", env).returncode,
            "unowned descriptor unexpectedly passed lock_fd_owned")
    if flock_mode == "toybox-flock":
        toybox = shutil.which("toybox")
        require(toybox is not None, "Toybox flock selected without Toybox")
        make_toybox_flock_provider(provider, Path(toybox))
    label = "%s/%s/%s" % ("source" if source == ROOT / "engine" else "dist", shell_name, flock_mode)
    if mutate == "drop-instance-fd":
        run_instance_fd_negative_control(daemon, shell_command, env, label)
        return
    run_lifecycle(engine, daemon, helper, shell_command, env, label)
    run_start_race(daemon, shell_command, env, label)
    run_cache_regression(engine, shell_command, env, label)


def discover_runtimes(test_root):
    runtimes = [("host-sh", [shutil.which("sh")])]
    for name in ("mksh",):
        runtime = shutil.which(name)
        if runtime:
            runtimes.append((name, [runtime]))
    toybox = shutil.which("toybox")
    if toybox:
        runtimes.append(("toybox-sh", [toybox, "sh"]))
    return [(name, command) for name, command in runtimes if command[0]]


def main():
    parser = argparse.ArgumentParser(description="Real-process daemon flock lifecycle regression")
    parser.add_argument("--mutate-drop-instance-fd", action="store_true",
                        help="temporary negative control: remove FD 8 pass-through in isolated copies")
    parser.add_argument("--mutate-lock-fd-owned", action="store_true",
                        help="temporary negative control: replace lock_fd_owned with a true stub in isolated copies")
    args = parser.parse_args()
    require(not (args.mutate_drop_instance_fd and args.mutate_lock_fd_owned),
            "select at most one negative-control mutation")
    require(shutil.which("flock") is not None, "host flock executable is required")
    with tempfile.TemporaryDirectory(prefix="xj-daemon-lock-regression-") as temp_root:
        runtimes = discover_runtimes(temp_root)
        providers = ["system-flock"]
        if shutil.which("toybox"):
            providers.append("toybox-flock")
        print("RUNTIMES " + ", ".join(name for name, _ in runtimes))
        print("LOCK PROVIDERS " + ", ".join(providers))
        mutation = ("drop-instance-fd" if args.mutate_drop_instance_fd else
                    "lock-fd-owned" if args.mutate_lock_fd_owned else False)
        print("MODE " + ("negative-control: " + mutation + " mutated in temporary copies"
                         if mutation else "source/dist lifecycle"))
        sources = [ROOT / "engine", ROOT / "dist/HyperOS_XJ_New/engine"]
        for source in sources:
            for shell_name, shell_command in runtimes:
                for provider in providers:
                    run_case(source, temp_root, shell_name, shell_command, provider, mutation)
        print("ALL LOCK LIFECYCLE CASES PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (AssertionError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print("FAIL " + str(exc), file=sys.stderr)
        sys.exit(1)
