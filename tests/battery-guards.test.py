#!/usr/bin/env python3
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor


PROJECT = Path(__file__).resolve().parents[1]
MODULE = PROJECT / "module"
RUNNERS = [shutil.which("sh"), "/system/bin/sh"]
MKSH_WARNING = 'WARNING: linker: Warning: failed to find generated linker configuration from "/linkerconfig/ld.config.txt"'


def meaningful_diagnostics(text):
    return text.replace(MKSH_WARNING, "").strip()


def process_table():
    processes = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
            if fields[0] == "Z":
                continue
            argv = (entry / "cmdline").read_bytes().split(b"\0")
            processes[int(entry.name)] = (
                int(fields[1]), int(fields[19]),
                [os.fsdecode(arg) for arg in argv if arg],
            )
        except (OSError, ValueError, IndexError):
            continue
    return processes


class GuardSandbox:
    def __init__(self, runner):
        self.runner = runner
        self.temporary = tempfile.TemporaryDirectory(prefix="xbt-battery-case-")
        self.root = Path(self.temporary.name)
        self.bin = self.root / "bin"
        self.state = self.root / "state"
        self.scripts = self.root / "scripts" / "battery"
        for directory in (self.bin, self.state, self.scripts, self.root / "lib"):
            directory.mkdir(parents=True, exist_ok=True)
        self.registered = {}
        self.commands = []
        self.command_lock = threading.Lock()
        self.env = dict(os.environ)
        self.env.update(PATH=str(self.bin) + os.pathsep + os.environ["PATH"])
        self.write_executable("sh", "#!/bin/sh\nexec " + shlex.quote(runner) + ' "$@"\n')
        self.write_executable("flock", "#!/bin/sh\nexec /system/bin/toybox flock \"$@\"\n")
        self.write_executable(
            "setsid",
            "#!" + sys.executable + "\n"
            "import os, sys\n"
            "from pathlib import Path\n"
            "root = Path(__file__).resolve().parent.parent\n"
            "with (root / 'setsid.calls').open('a') as output: output.write('call\\n')\n"
            "if (root / 'setsid.fail').exists(): sys.exit(1)\n"
            "os.execv('/usr/bin/setsid', ['/usr/bin/setsid', *sys.argv[1:]])\n",
        )
        self.write_executable(
            "inotifyd",
            "#!" + sys.executable + "\n"
            "import os, signal\n"
            "from pathlib import Path\n"
            "root = Path(__file__).resolve().parent.parent\n"
            "with (root / 'inotify.starts').open('a') as output:\n"
            "    output.write(str(os.getpid()) + '\\n')\n"
            "while True:\n"
            "    signal.pause()\n",
        )
        (self.root / "fv-node").write_text("40\n")
        (self.root / "cycle-node").write_text("101\n")
        (self.root / "cycle-node2").write_text("102\n")
        (self.state / "cycle_fake").write_text("7\n")
        for name in ("fv", "cycle"):
            source = (MODULE / "scripts" / "battery" / f"battery_{name}.sh").read_text()
            source = source.replace("/system/bin/inotifyd", str(self.bin / "inotifyd"))
            source = source.replace("/sys/class/xm_power/fg_master/cyclecount", str(self.root / "cycle-node"))
            source = source.replace("/sys/class/power_supply/battery/cycle_count", str(self.root / "cycle-node2"))
            (self.scripts / f"battery_{name}.sh").write_text(source)
        real_lib = (MODULE / "lib" / "battery.sh").read_text()
        helpers = ""
        if "xbt_guard_alive() {" in real_lib:
            helpers = real_lib[real_lib.index("xbt_guard_alive() {"):real_lib.index("CYCLE_NODE=")]
        pids_helper = "xbt_pids() {" + real_lib.split("xbt_pids() {", 1)[1].split("\n}", 1)[0] + "\n}\n"
        (self.root / "lib" / "battery.guards.sh").write_text(pids_helper + helpers)
        (self.root / "lib" / "battery.sh").write_text(
            'BTSTATE="$MODDIR/state"\n'
            'BTLOG="$MODDIR/battery.log"\n'
            'FV_NODE="$MODDIR/fv-node"\n'
            'BAA_STOCK="$MODDIR/missing-stock"\n'
            'DEV_CODE=unsupported\n'
            'cfg_get() { case "$1" in cycle_fake) cat "$MODDIR/state/cycle_fake" ;; *) printf "%s\\n" "$2" ;; esac; }\n'
            'log() { printf "%s\\n" "$*" >> "$BTLOG"; }\n'
            'cycle_real_capture() { :; }\n'
            '. "$MODDIR/lib/battery.guards.sh"\n'
        )

    def write_executable(self, name, content):
        path = self.bin / name
        path.write_text(content)
        path.chmod(0o700)

    def discover(self):
        table = process_table()
        owned = {
            pid for pid, (_, _, argv) in table.items()
            if any(arg.startswith(str(self.root) + "/") for arg in argv)
        }
        owned.update(pid for pid, (_, started, _) in table.items()
                     if self.registered.get(pid) == started)
        while True:
            children = {pid for pid, (parent, _, _) in table.items() if parent in owned}
            if children <= owned:
                break
            owned.update(children)
        for pid in owned:
            self.registered[pid] = table[pid][1]
        return {pid: table[pid] for pid in owned}

    def workers(self, name):
        script = str(self.scripts / f"battery_{name}.sh")
        return {
            pid for pid, (_, _, argv) in self.discover().items()
            if any(argv[index:index + 2] == [script, "_spawn"]
                   for index in range(len(argv) - 1))
        }

    def watchers(self):
        path = str(self.bin / "inotifyd")
        return {pid for pid, (_, _, argv) in self.discover().items() if path in argv}

    def launch(self, name, action):
        with self.command_lock:
            index = len(self.commands)
            output = (self.root / f"command-{index}.log").open("w+")
            errors = (self.root / f"command-{index}.err").open("w+")
            process = subprocess.Popen(
                [self.runner, str(self.scripts / f"battery_{name}.sh"), action],
                cwd=self.root, env=self.env, stdin=subprocess.DEVNULL,
                stdout=output, stderr=errors,
            )
            self.commands.append((process, output, errors))
        self.discover()
        return process, output

    def run(self, name, action, timeout=15):
        process, output = self.launch(name, action)
        process.wait(timeout=timeout)
        self.discover()
        output.seek(0)
        error_file = next(errors for candidate, _, errors in self.commands if candidate is process)
        error_file.seek(0)
        return process.returncode, output.read(), error_file.read()

    def track(self, pid):
        entry = process_table().get(pid)
        if entry is not None:
            self.registered[pid] = entry[1]

    def wait_for(self, predicate, timeout=3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.05)
        return bool(predicate())

    def close(self):
        try:
            for requested_signal in (signal.SIGTERM, signal.SIGKILL):
                for pid, (_, started, _) in self.discover().items():
                    current = process_table().get(pid)
                    if current is not None and current[1] == started and pid > 1:
                        try:
                            os.kill(pid, requested_signal)
                        except ProcessLookupError:
                            pass
                self.wait_for(lambda: not self.discover(), timeout=2)
            for process, output, errors in self.commands:
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
                output.close()
                errors.close()
        finally:
            self.temporary.cleanup()


class BatteryGuardTests(unittest.TestCase):
    def test_worker_identity_and_status(self):
        """输入 _spawn；等待真实循环 PID；status 应为 running，覆盖脚本身份失配。"""
        for runner in RUNNERS:
            for name in ("fv", "cycle"):
                with self.subTest(runner=runner, guard=name):
                    sandbox = GuardSandbox(runner)
                    try:
                        sandbox.launch(name, "_spawn")
                        self.assertTrue(sandbox.wait_for(lambda: len(sandbox.workers(name)) == 1))
                        pidfile = sandbox.state / f"{name}_guard.pid"
                        self.assertTrue(sandbox.wait_for(pidfile.exists))
                        worker = int(pidfile.read_text().strip())
                        self.assertIn(worker, sandbox.workers(name))
                        code, output, errors = sandbox.run(name, "status")
                        self.assertEqual(code, 0, errors)
                        self.assertTrue(output.startswith("running (pid "),
                                        f"活循环 PID={worker}，status={output!r}")
                    finally:
                        sandbox.close()

    def test_start_serializes_six_concurrent_callers(self):
        """六路并发 start；每类守护仅一循环，FV另仅一inotify监听；覆盖锁竞争与进程数边界。"""
        for runner in RUNNERS:
            for name in ("fv", "cycle"):
                with self.subTest(runner=runner, guard=name):
                    sandbox = GuardSandbox(runner)
                    try:
                        with ThreadPoolExecutor(max_workers=6) as pool:
                            results = list(pool.map(lambda _: sandbox.run(name, "start"), range(6)))
                        for code, output, errors in results:
                            self.assertEqual(code, 0, errors)
                            self.assertRegex(output, r"(started|already running) \(pid [0-9]+\)\n\Z")
                        self.assertEqual(len(sandbox.workers(name)), 1)
                        self.assertEqual(len(sandbox.watchers()), 1 if name == "fv" else 0)
                        pidfile = sandbox.state / f"{name}_guard.pid"
                        self.assertEqual(int(pidfile.read_text()), next(iter(sandbox.workers(name))))
                        _, status, errors = sandbox.run(name, "status")
                        self.assertEqual(meaningful_diagnostics(errors), "")
                        self.assertTrue(status.startswith("running (pid "), status)
                        before = set(sandbox.discover())
                        code, output, errors = sandbox.run(name, "stop")
                        self.assertEqual(code, 0, errors)
                        self.assertEqual(output.strip(), "stopped")
                        self.assertFalse(pidfile.exists())
                        self.assertTrue(sandbox.wait_for(lambda: not sandbox.workers(name)))
                        self.assertTrue(sandbox.wait_for(lambda: not sandbox.watchers()))
                        self.assertTrue(sandbox.wait_for(lambda: not (set(sandbox.discover()) & before)))
                    finally:
                        sandbox.close()

    def test_pidfile_recovery_and_direct_spawn_lock(self):
        """删除/写入陈旧PID后 start 应找回唯一守护；重复直调_spawn应因排他锁退出，覆盖自恢复与入口防重。"""
        for runner in RUNNERS:
            for name in ("fv", "cycle"):
                with self.subTest(runner=runner, guard=name):
                    sandbox = GuardSandbox(runner)
                    try:
                        code, output, errors = sandbox.run(name, "start")
                        self.assertEqual(code, 0, errors)
                        pidfile = sandbox.state / f"{name}_guard.pid"
                        original = int(pidfile.read_text())
                        self.assertEqual(sandbox.workers(name), {original})
                        pidfile.unlink()
                        code, output, errors = sandbox.run(name, "start")
                        self.assertEqual(code, 0, errors)
                        self.assertIn("already running", output)
                        self.assertEqual(int(pidfile.read_text()), original)
                        self.assertEqual(sandbox.workers(name), {original})
                        pidfile.write_text("99999999\n")
                        code, output, errors = sandbox.run(name, "start")
                        self.assertEqual(code, 0, errors)
                        self.assertIn("already running", output)
                        self.assertEqual(int(pidfile.read_text()), original)

                        duplicate, _ = sandbox.launch(name, "_spawn")
                        duplicate.wait(timeout=3)
                        self.assertEqual(duplicate.returncode, 1)
                        self.assertEqual(sandbox.workers(name), {original})

                        code, _, errors = sandbox.run(name, "stop")
                        self.assertEqual(code, 0, errors)
                        pidfile.write_text("99999999\n")
                        code, output, errors = sandbox.run(name, "start")
                        self.assertEqual(code, 0, errors)
                        self.assertTrue(output.startswith("started (pid "), output)
                        replacement = int(pidfile.read_text())
                        self.assertNotEqual(replacement, original)
                        self.assertEqual(sandbox.workers(name), {replacement})
                        code, _, errors = sandbox.run(name, "stop")
                        self.assertEqual(code, 0, errors)
                        self.assertFalse(pidfile.exists())
                    finally:
                        sandbox.close()

    def test_stop_does_not_kill_unrelated_pidfile_target(self):
        """PIDFILE指向本测试的 sleep 无关进程；status不认领、stop仅删PIDFILE且不杀该进程。"""
        for runner in RUNNERS:
            for name in ("fv", "cycle"):
                with self.subTest(runner=runner, guard=name):
                    sandbox = GuardSandbox(runner)
                    sleeper = None
                    try:
                        sleeper = subprocess.Popen(["sleep", "30"], stdin=subprocess.DEVNULL)
                        sandbox.track(sleeper.pid)
                        pidfile = sandbox.state / f"{name}_guard.pid"
                        pidfile.write_text(f"{sleeper.pid}\n")
                        code, status, errors = sandbox.run(name, "status")
                        self.assertEqual(code, 0, errors)
                        self.assertTrue(status.startswith("not running"), status)
                        code, output, errors = sandbox.run(name, "stop")
                        self.assertEqual(code, 0, errors)
                        self.assertEqual(output.strip(), "stopped")
                        self.assertFalse(pidfile.exists())
                        self.assertIsNone(sleeper.poll(), "stop误杀了PIDFILE指向的无关sleep")
                        cleanup = subprocess.run(
                            [runner, "-c", '. "$1"; GUARD_WATCH="$2"; GUARD_SLEEP="$2"; '
                             'PIDFILE="$3"; xbt_guard_cleanup', "guard-cleanup",
                             str(sandbox.root / "lib" / "battery.guards.sh"),
                             str(sleeper.pid), str(pidfile)],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5,
                        )
                        self.assertEqual(cleanup.returncode, 0, cleanup.stderr)
                        self.assertIsNone(sleeper.poll(), "cleanup误杀了已复用监听或等待PID的无关sleep")
                        sleeper.terminate()
                        sleeper.wait(timeout=3)
                    finally:
                        if sleeper is not None and sleeper.poll() is None:
                            sleeper.terminate()
                            sleeper.wait(timeout=3)
                        sandbox.close()

    def test_setsid_failure_does_not_fallback_to_duplicate_spawn(self):
        """setsid明确失败；start应返回失败且不执行直接_spawn回退，不残留守护。"""
        for runner in RUNNERS:
            with self.subTest(runner=runner):
                sandbox = GuardSandbox(runner)
                try:
                    (sandbox.root / "setsid.fail").touch()
                    code, output, errors = sandbox.run("cycle", "start", timeout=10)
                    self.assertEqual(code, 1, output + errors)
                    self.assertIn("guard start failed", errors)
                    self.assertEqual((sandbox.root / "setsid.calls").read_text().splitlines(), ["call"])
                    self.assertEqual(sandbox.workers("cycle"), set())
                    self.assertEqual(sandbox.watchers(), set())
                    self.assertFalse((sandbox.state / "cycle_guard.pid").exists())
                finally:
                    sandbox.close()

    def test_stop_finds_duplicate_workers_without_pidfile(self):
        """预置两组同身份守护并删除PID文件，start拒绝叠加，stop仍停净所有循环和监听。"""
        for runner in RUNNERS:
            for name in ("fv", "cycle"):
                with self.subTest(runner=runner, guard=name):
                    sandbox = GuardSandbox(runner)
                    try:
                        helpers_path = sandbox.root / "lib" / "battery.guards.sh"
                        helpers = helpers_path.read_text()
                        lock = "flock -n 8 8>&8 || return 1"
                        self.assertEqual(helpers.count(lock), 1)
                        helpers_path.write_text(helpers.replace(lock, ":"))
                        sandbox.launch(name, "_spawn")
                        self.assertTrue(sandbox.wait_for(lambda: len(sandbox.workers(name)) == 1))
                        second, _ = sandbox.launch(name, "_spawn")
                        self.assertTrue(sandbox.wait_for(lambda: len(sandbox.workers(name)) == 2))
                        pidfile = sandbox.state / f"{name}_guard.pid"
                        self.assertTrue(sandbox.wait_for(
                            lambda: pidfile.exists() and pidfile.read_text().strip() == str(second.pid)))
                        if name == "fv":
                            self.assertTrue(sandbox.wait_for(lambda: len(sandbox.watchers()) == 2))
                        helpers_path.write_text(helpers)
                        code, _, errors = sandbox.run(name, "start")
                        self.assertEqual(code, 1, errors)
                        self.assertIn("multiple guards running", errors)
                        self.assertEqual(len(sandbox.workers(name)), 2)
                        pidfile.unlink()
                        if name == "cycle":
                            (sandbox.state / "cycle_fake").write_text("")
                        before = set(sandbox.discover())
                        code, output, errors = sandbox.run(name, "stop")
                        self.assertEqual(code, 0, errors)
                        self.assertEqual(output.strip(), "stopped")
                        self.assertTrue(sandbox.wait_for(lambda: not sandbox.workers(name)))
                        self.assertTrue(sandbox.wait_for(lambda: not sandbox.watchers()))
                        self.assertTrue(sandbox.wait_for(lambda: not (set(sandbox.discover()) & before)))
                        self.assertFalse(pidfile.exists())
                    finally:
                        sandbox.close()

    def test_stopping_one_guard_preserves_the_other(self):
        """同时运行FV与cycle后只停FV；cycle循环及status应保持活动。"""
        for runner in RUNNERS:
            with self.subTest(runner=runner):
                sandbox = GuardSandbox(runner)
                try:
                    for name in ("fv", "cycle"):
                        code, _, errors = sandbox.run(name, "start")
                        self.assertEqual(code, 0, errors)
                    self.assertEqual(len(sandbox.workers("fv")), 1)
                    self.assertEqual(len(sandbox.workers("cycle")), 1)
                    self.assertEqual(len(sandbox.watchers()), 1)
                    code, _, errors = sandbox.run("fv", "stop")
                    self.assertEqual(code, 0, errors)
                    self.assertTrue(sandbox.wait_for(lambda: not sandbox.workers("fv")))
                    self.assertTrue(sandbox.wait_for(lambda: not sandbox.watchers()))
                    self.assertEqual(len(sandbox.workers("cycle")), 1)
                    code, status, errors = sandbox.run("cycle", "status")
                    self.assertEqual(code, 0, errors)
                    self.assertTrue(status.startswith("running (pid "), status)
                    code, _, errors = sandbox.run("cycle", "stop")
                    self.assertEqual(code, 0, errors)
                    self.assertTrue(sandbox.wait_for(lambda: not sandbox.workers("cycle")))
                finally:
                    sandbox.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
