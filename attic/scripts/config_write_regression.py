#!/usr/bin/env python3
"""Regression coverage for atomic, cross-process configuration updates."""

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_SH = ROOT / "engine/lib/env.sh"


def shell_script(root, body, setup=""):
    conf = root / "config"
    state = root / "state"
    battery = root / "battery.conf"
    return f'''export XJ_READONLY=1
. "{ENV_SH}"
CONFDIR="{conf}"
STATE="{state}"
BT_STATE="{state}"
BT_CONF="{battery}"
XJ_READONLY=0
{setup}
{body}
'''


def run_script(root, body, setup="", env=None, expected=0):
    result = subprocess.run(
        ["sh", "-c", shell_script(root, body, setup)],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != expected:
        raise AssertionError(
            f"expected rc={expected}, got rc={result.returncode}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def assert_no_temps(root):
    leftovers = list((root / "config").glob("*.tmp.*"))
    leftovers += list(root.glob("battery.conf.tmp.*"))
    if leftovers:
        raise AssertionError(f"temporary paths left behind: {leftovers}")


def wait_for(path, process=None, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        if process is not None and process.poll() is not None:
            raise AssertionError(f"writer exited before barrier {path.name}: rc={process.returncode}")
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for barrier {path.name}")


def concurrent_env(root, barrier, held_key):
    wrapper_dir = root / "bin"
    wrapper_dir.mkdir()
    real_mkdir = shutil.which("mkdir")
    real_awk = shutil.which("awk")
    if not real_mkdir or not real_awk:
        raise AssertionError("mkdir and awk are required")
    mkdir_wrapper = wrapper_dir / "mkdir"
    mkdir_wrapper.write_text(
        "#!/bin/sh\n"
        '"$XJ_REAL_MKDIR" "$@"\n'
        "rc=$?\n"
        'case "$*" in *config.write.lock*) '
        'if [ "$rc" -ne 0 ]; then : > "$XJ_TEST_BARRIER/contended"; fi ;; esac\n'
        'exit "$rc"\n'
    )
    mkdir_wrapper.chmod(0o755)
    awk_wrapper = wrapper_dir / "awk"
    awk_wrapper.write_text(
        "#!/bin/sh\n"
        'key=${XJ_JSON_KEY:-${XJ_CFG_KEY:-}}\n'
        'if [ "$key" = "$XJ_HELD_KEY" ]; then\n'
        '  : > "$XJ_TEST_BARRIER/entered"\n'
        '  while [ ! -e "$XJ_TEST_BARRIER/release" ]; do sleep 0.01; done\n'
        "fi\n"
        'if [ -n "$key" ]; then : > "$XJ_TEST_BARRIER/awk.$key"; fi\n'
        'exec "$XJ_REAL_AWK" "$@"\n'
    )
    awk_wrapper.chmod(0o755)
    env = os.environ.copy()
    env.update(
        PATH=f"{wrapper_dir}:{env.get('PATH', '/usr/bin:/bin')}",
        XJ_REAL_MKDIR=real_mkdir,
        XJ_REAL_AWK=real_awk,
        XJ_TEST_BARRIER=str(barrier),
        XJ_HELD_KEY=held_key,
    )
    return env


def run_pair(root, commands, held_key, waiting_key):
    barrier = root / "barrier"
    barrier.mkdir()
    env = concurrent_env(root, barrier, held_key)
    first = subprocess.Popen(
        ["sh", "-c", shell_script(root, commands[0])],
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    second = None
    try:
        wait_for(barrier / "entered", first)
        second = subprocess.Popen(
            ["sh", "-c", shell_script(root, commands[1])],
            cwd=root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        wait_for(barrier / "contended", second)
        if (barrier / f"awk.{waiting_key}").exists():
            raise AssertionError("second writer reached read-modify-write before the first released the lock")
        (barrier / "release").touch()
        for process in (first, second):
            stdout, stderr = process.communicate(timeout=10)
            if process.returncode:
                raise AssertionError(f"concurrent writer failed rc={process.returncode}: {stdout}{stderr}")
    finally:
        (barrier / "release").touch()
        for process in (first, second):
            if process is not None and process.poll() is None:
                process.terminate()
                process.wait(timeout=5)


def run_reverse_pair(root, first_path, second_path, first_snapshot, second_snapshot, first_command, second_command):
    barrier = root / "reverse-barrier"
    barrier.mkdir()
    first_body = f'''snapshot=$(cat "{first_path}")
[ "$snapshot" = '{first_snapshot.rstrip(chr(10))}' ] || exit 20
: > "{barrier}/first-read"
while [ ! -e "{barrier}/second-done" ]; do sleep 0.01; done
{first_command} || exit 1
'''
    second_body = f'''snapshot=$(cat "{second_path}")
[ "$snapshot" = '{second_snapshot.rstrip(chr(10))}' ] || exit 21
: > "{barrier}/second-read"
while [ ! -e "{barrier}/first-read" ]; do sleep 0.01; done
{second_command} || exit 1
: > "{barrier}/second-done"
'''
    first = subprocess.Popen(
        ["sh", "-c", shell_script(root, first_body)],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    second = None
    try:
        wait_for(barrier / "first-read", first)
        second = subprocess.Popen(
            ["sh", "-c", shell_script(root, second_body)],
            cwd=root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        wait_for(barrier / "second-read", second)
        first_snapshot_after = first_path.read_text()
        second_snapshot_after = second_path.read_text()
        if first_snapshot_after != first_snapshot or second_snapshot_after != second_snapshot:
            raise AssertionError("a configuration changed before both writers captured the old value")
        for process in (first, second):
            stdout, stderr = process.communicate(timeout=10)
            if process.returncode:
                raise AssertionError(f"reverse-order writer failed rc={process.returncode}: {stdout}{stderr}")
    finally:
        (barrier / "second-done").touch()
        for process in (first, second):
            if process is not None and process.poll() is None:
                process.terminate()
                process.wait(timeout=5)


def test_sequential_json(root):
    root.mkdir()
    conf = root / "config"
    conf.mkdir()
    (root / "state").mkdir()
    count = 32
    settings = conf / "settings.json"
    settings.write_text(json.dumps({f"key_{i}": "old" for i in range(count)}, indent=2) + "\n")
    body = "\n".join(f'json_set "key_{i}" "value_{i}" str || exit 1' for i in range(count))
    run_script(root, body)
    data = json.loads(settings.read_text())
    expected = {f"key_{i}": f"value_{i}" for i in range(count)}
    if data != expected:
        raise AssertionError(f"successive writes were lost: {data}")
    assert_no_temps(root)


def test_parallel_json(root):
    conf = root / "config"
    conf.mkdir()
    (root / "state").mkdir()
    settings = conf / "settings.json"
    settings.write_text('{\n  "writer_a": "old",\n  "writer_b": "old"\n}\n')
    run_pair(
        root,
        [
            'json_set writer_a value_a str || exit 1',
            'json_set writer_b value_b str || exit 1',
        ],
        "writer_a",
        "writer_b",
    )
    data = json.loads(settings.read_text())
    if data != {"writer_a": "value_a", "writer_b": "value_b"}:
        raise AssertionError(f"parallel JSON updates were lost: {data}")

    original = '{\n  "writer_a": "old",\n  "writer_b": "old"\n}\n'
    settings.write_text(original)
    run_reverse_pair(
        root,
        settings,
        settings,
        original,
        original,
        'json_set writer_a value_a str || exit 1',
        'json_set writer_b value_b str || exit 1',
    )
    data = json.loads(settings.read_text())
    if data != {"writer_a": "value_a", "writer_b": "value_b"}:
        raise AssertionError(f"reverse-order updates from the same old snapshot were lost: {data}")
    assert_no_temps(root)


def test_cross_type_lock(root):
    conf = root / "config"
    conf.mkdir()
    (root / "state").mkdir()
    settings = conf / "settings.json"
    settings.write_text('{\n  "writer_json": "old"\n}\n')
    battery = root / "battery.conf"
    battery.write_text("power_limit=old\n")
    run_pair(
        root,
        [
            'json_set writer_json value_json str || exit 1',
            'cfg_set power_limit value_cfg || exit 1',
        ],
        "writer_json",
        "power_limit",
    )
    if json.loads(settings.read_text()) != {"writer_json": "value_json"}:
        raise AssertionError("JSON writer did not preserve its update")
    if battery.read_text() != "power_limit=value_cfg\n":
        raise AssertionError(f"KEY=value writer produced unexpected data: {battery.read_text()!r}")
    assert_no_temps(root)


def test_cfg_values_and_duplicates(root):
    conf = root / "config"
    conf.mkdir()
    (root / "state").mkdir()
    battery = root / "battery.conf"
    battery.write_bytes(b"power_limit=old\nkeep=left|right\npower_limit=duplicate")
    run_script(root, "cfg_set power_limit 'new|value @ literal\\ slash' || exit 1")
    expected = (
        "power_limit=new|value @ literal\\ slash\n"
        "keep=left|right\n"
        "power_limit=new|value @ literal\\ slash\n"
    )
    if battery.read_text() != expected:
        raise AssertionError(f"KEY=value content changed unexpectedly: {battery.read_text()!r}")
    assert_no_temps(root)


def test_failed_write_preserves_source(root, kind):
    conf = root / "config"
    conf.mkdir()
    (root / "state").mkdir()
    settings = conf / "settings.json"
    settings.write_text('{\n  "write_key": "old"\n}\n')
    battery = root / "battery.conf"
    battery.write_text("write_key=old\n")
    shim = root / "failing-bin"
    shim.mkdir()
    fake_awk = shim / "awk"
    fake_awk.write_text("#!/bin/sh\nprintf 'partial output\\n'\nexit 23\n")
    fake_awk.chmod(0o755)
    command = (
        'json_set write_key new str'
        if kind == "json"
        else 'cfg_set write_key new'
    )
    marker = root / "config_changed.called"
    setup = (
        f'PATH="{shim}:$PATH"\n'
        f'config_changed() {{ : > "{marker}"; return 0; }}'
    )
    run_script(root, f'{command}; exit $?', setup=setup, expected=1)
    source = settings if kind == "json" else battery
    original = '{\n  "write_key": "old"\n}\n' if kind == "json" else "write_key=old\n"
    if source.read_text() != original:
        raise AssertionError(f"failed {kind} temp write changed its source")
    if marker.exists():
        raise AssertionError("config_changed ran after a failed temp write")
    assert_no_temps(root)


def test_failed_rename_preserves_source(root, kind):
    conf = root / "config"
    conf.mkdir()
    (root / "state").mkdir()
    settings = conf / "settings.json"
    settings.write_text('{\n  "rename_key": "old"\n}\n')
    battery = root / "battery.conf"
    battery.write_text("rename_key=old\n")
    source_path = settings if kind == "json" else battery
    original = source_path.read_text()
    marker = root / "config_changed.called"
    command = (
        'json_set rename_key new str'
        if kind == "json"
        else 'cfg_set rename_key new'
    )
    setup = f'''config_changed() {{ : > "{marker}"; return 0; }}
mv() {{
  if [ "$3" = "{source_path}" ]; then return 23; fi
  command mv "$@"
}}'''
    run_script(root, f'{command}; exit $?', setup=setup, expected=1)
    if source_path.read_text() != original:
        raise AssertionError(f"failed {kind} rename changed its source")
    if marker.exists():
        raise AssertionError("config_changed ran after a failed rename")
    assert_no_temps(root)


def test_config_changed_failure_propagates(root):
    conf = root / "config"
    conf.mkdir()
    (root / "state").mkdir()
    settings = conf / "settings.json"
    settings.write_text('{\n  "change_key": "old"\n}\n')
    run_script(
        root,
        'json_set change_key new str; exit $?',
        setup="config_changed() { return 17; }",
        expected=1,
    )
    if json.loads(settings.read_text()) != {"change_key": "new"}:
        raise AssertionError("successful atomic replacement was not retained")
    assert_no_temps(root)


def main():
    with tempfile.TemporaryDirectory(prefix="xj-config-write-") as raw:
        root = Path(raw)
        test_sequential_json(root / "sequential")
    with tempfile.TemporaryDirectory(prefix="xj-config-write-") as raw:
        test_parallel_json(Path(raw))
    with tempfile.TemporaryDirectory(prefix="xj-config-write-") as raw:
        test_cross_type_lock(Path(raw))
    with tempfile.TemporaryDirectory(prefix="xj-config-write-") as raw:
        test_cfg_values_and_duplicates(Path(raw))
    for kind in ("json", "cfg"):
        with tempfile.TemporaryDirectory(prefix="xj-config-write-") as raw:
            test_failed_write_preserves_source(Path(raw), kind)
        with tempfile.TemporaryDirectory(prefix="xj-config-write-") as raw:
            test_failed_rename_preserves_source(Path(raw), kind)
    with tempfile.TemporaryDirectory(prefix="xj-config-write-") as raw:
        test_config_changed_failure_propagates(Path(raw))
    print(
        "config write regression: PASS (32 sequential JSON updates, concurrent JSON and cross-type writers, "
        "KEY=value preservation, injected write/rename failures, config_changed propagation)"
    )


if __name__ == "__main__":
    main()
