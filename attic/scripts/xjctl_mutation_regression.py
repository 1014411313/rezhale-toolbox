#!/usr/bin/env python3
"""隔离验证 xjctl 电池变更失败传播、配置写入边界与锁路由。"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
XJCTL = ROOT / "engine/xjctl.sh"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def extract(source: str, start: str, end: str) -> str:
    try:
        return source.split(start, 1)[1].split(end, 1)[0]
    except IndexError as exc:
        raise AssertionError(f"xjctl source marker changed: {start!r} / {end!r}") from exc


def run_shell(script: str, expected: int) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["sh", "-c", script], text=True, capture_output=True, timeout=10
    )
    require(result.returncode == expected,
            f"expected rc={expected}, got rc={result.returncode}; stdout={result.stdout!r}; stderr={result.stderr!r}")
    return result


def test_battery_failure_propagation(source: str) -> None:
    battery_case = extract(source, '  battery)\n', '\n  setting)')
    dispatch = 'case "$1" in\n  battery)\n' + battery_case + '\n  *) exit 99 ;;\nesac\n'
    prefix = r'''update_module_desc() { echo updated >> "$EVENTS"; }

battery_unlock_on() { return 0; }
battery_unlock_off() { return "${FAIL_RC:-0}"; }
battery_cycle_clear() { return "${FAIL_RC:-0}"; }
battery_cycle_set() { return "${FAIL_RC:-0}"; }
'''
    for args, label in (("battery unlock off", "unlock off"),
                        ("battery cycle clear", "cycle clear"),
                        ("battery cycle 123", "cycle set")):
        with tempfile.TemporaryDirectory(prefix="xjctl-mutation-") as tmp:
            events = Path(tmp) / "events"
            result = run_shell(
                f"EVENTS={events!s}\nFAIL_RC=7\n{prefix}set -- {args}\n{dispatch}\n",
                expected=7,
            )
            require("updated" not in events.read_text() if events.exists() else True,
                    f"{label} failure was hidden by update_module_desc")
            require(result.returncode == 7, f"{label} did not preserve the mutator's failure status")


def test_setting_config_boundary(source: str) -> None:
    mutates = "xjctl_mutates() {" + extract(source, "xjctl_mutates() {", "\n}\n\ncase \"${XJCTL_LOCK_MODE:-}\"") + "\n}"
    route_body = extract(source, 'if [ -z "${XJCTL_LOCK_MODE:-}" ] && xjctl_mutates "$@"; then', '\nfi')
    router = 'if [ -z "${XJCTL_LOCK_MODE:-}" ] && xjctl_mutates "$@"; then' + route_body + '\nfi'
    require("exec sh \"$DIR/xjdaemon.sh\" --xjctl \"$@\"" in router,
            "mutating command does not enter the lock-wrapped xjdaemon dispatch")
    setting = extract(source, '  setting)\n', '\n  bypass)')
    require('json_set "$_k" "$_v"' in setting,
            "setting set no longer writes through the JSON configuration helper")
    safe_router = router.replace(
        'exec sh "$DIR/xjdaemon.sh" --xjctl "$@"',
        'route_xjctl "$@"',
    )
    require(safe_router != router, "could not replace product dispatch with isolated fixture stub")
    cases = ("power set 1200", "thermal set game", "rear on")
    for setting_args, expected_json_call in (
        ("setting set default_mode game", "default_mode|game|str"),
        ("setting set charge_gov false", "charge_gov|false|bool"),
        ("setting set time_start 08", "time_start|8|num"),
    ):
        with tempfile.TemporaryDirectory(prefix="xjctl-setting-") as raw:
            root = Path(raw)
            os.chmod(root, 0o700)
            route_log = root / "route.events"
            config_log = root / "config.events"
            fixture = (
                mutates + "\n"
                + "route_xjctl() { printf '%s\\n' \"$*\" >> \"$ROUTE_LOG\"; }\n"
                + "json_set() { printf '%s|%s|%s\\n' \"$1\" \"$2\" \"$3\" >> \"$CONFIG_LOG\"; }\n"
                + "set -- " + setting_args + "\n"
                + safe_router + "\n"
                + "case \"$1\" in\n  setting)\n" + setting + "\n  *) exit 99 ;;\nesac\n"
            )
            script = (
                f"DIR={root!s}\nROUTE_LOG={route_log!s}\nCONFIG_LOG={config_log!s}\n"
                + fixture + "exit $?\n"
            )
            run_shell(script, expected=0)
            require(not route_log.exists(),
                    f"setting command was sent to daemon node-lock path: {setting_args}")
            config_calls = config_log.read_text().splitlines() if config_log.exists() else []
            require(config_calls == [expected_json_call],
                    f"setting did not invoke JSON config helper exactly once: {config_calls!r}")

    for args in cases:
        with tempfile.TemporaryDirectory(prefix="xjctl-hardware-route-") as raw:
            root = Path(raw)
            os.chmod(root, 0o700)
            route_log = root / "route.events"
            config_log = root / "config.events"
            script = (
                f"DIR={root!s}\nROUTE_LOG={route_log!s}\nCONFIG_LOG={config_log!s}\n"
                + mutates + "\n"
                + "route_xjctl() { printf '%s\\n' \"$*\" >> \"$ROUTE_LOG\"; }\n"
                + "set -- " + args + "\n"
                + safe_router + "\n"
            )
            run_shell(script, expected=0)
            routed = route_log.read_text().splitlines() if route_log.exists() else []
            require(routed == [args], f"hardware mutator bypassed locked daemon route: {args!r} -> {routed!r}")


def main() -> None:
    source = XJCTL.read_text()
    test_battery_failure_propagation(source)
    test_setting_config_boundary(source)
    print("xjctl mutation regression: PASS (battery failures propagate; setting uses JSON config helper outside daemon lock route; hardware mutators remain daemon-routed)")


if __name__ == "__main__":
    main()
