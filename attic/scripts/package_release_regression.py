#!/usr/bin/env python3
"""Offline regression for release APK packaging and release asset ordering."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_SOURCE = ROOT / "scripts/package_module.sh"
RELEASE_SOURCE = ROOT / "scripts/release_module.sh"
REAL_GIT = shutil.which("git")
CERT = "67ad9eb6abecaca135ef1b26845fc554b50b9534dc60a3e58eced4b0bff720c1"
GITEE_REPO = "xiaomirezhale/HyperOS_XJ"
GITHUB_REPO = "1014411313/HyperOS_XJ"

GRADLE_STUB = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
log = Path(os.environ["STUB_LOG"])
with (log / "gradle.jsonl").open("a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\n")
variant = "debug" if any("assembleDebug" in a for a in args) else "release"
out = Path("androidApp/build/outputs/apk") / variant
out.mkdir(parents=True, exist_ok=True)
prop = Path("../dist/HyperOS_XJ_New/module.prop")
values = dict(line.split("=", 1) for line in prop.read_text(encoding="utf-8").splitlines() if "=" in line)
payload = {"package": os.environ.get("STUB_PACKAGE", "com.hyperos.xj"),
           "version": os.environ.get("STUB_VERSION", values["version"]),
           "code": os.environ.get("STUB_CODE", values["versionCode"]),
           "debuggable": os.environ.get("STUB_DEBUGGABLE") == "1" or variant == "debug",
           "cert": os.environ.get("STUB_CERT", ""), "signed": True}
apk = out / f"androidApp-{variant}.apk"
apk.write_text(json.dumps(payload), encoding="utf-8")
if os.environ.get("STUB_EXTRA_APK") == "1":
    (out / "extra.apk").write_text(json.dumps(payload), encoding="utf-8")
'''

AAPT_STUB = r'''#!/usr/bin/env python3
import json, sys
from pathlib import Path
try:
    data = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
except Exception as error:
    print(error, file=sys.stderr)
    raise SystemExit(1)
if sys.argv[1:3] != ["dump", "badging"]:
    raise SystemExit(2)
print("package: name='{}' versionCode='{}' versionName='{}'".format(
    data["package"], data["code"], data["version"]))
if data["debuggable"]:
    print("application-debuggable")
'''

APKSIGNER_STUB = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
data = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
expected = os.environ.get("STUB_INSTALLED_CERT") if Path(sys.argv[-1]).name == "rezhale_toolbox.apk" else None
if expected is not None:
    data["cert"] = expected
if not data.get("signed"):
    raise SystemExit(1)
print("V2 Signer: certificate SHA-256 digest: " + data["cert"])
'''

GIT_STUB = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
if "push" in args:
    index = args.index("push")
    ref = args[-1]
    with (Path(os.environ["STUB_LOG"]) / "events.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"kind": "git-push", "ref": ref}) + "\n")
    raise SystemExit(1 if os.environ.get("STUB_PUSH_FAIL") == ref else 0)
os.execv(os.environ["REAL_GIT"], [os.environ["REAL_GIT"], *args])
'''

CURL_STUB = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
args = sys.argv[1:]
out = url = upload = body = None
write_fmt = ""
i = 0
while i < len(args):
    item = args[i]
    if item == "-o": out = args[i + 1]; i += 2; continue
    if item == "-w": write_fmt = args[i + 1]; i += 2; continue
    if item == "-F":
        value = args[i + 1]
        upload = value.split("file=@", 1)[1] if "file=@" in value else None
        i += 2; continue
    if item == "--data-binary":
        value = args[i + 1]
        body = value[1:] if value.startswith("@") else None
        i += 2; continue
    if item in ("-X", "-H", "--connect-timeout", "--max-time"):
        i += 2; continue
    if item.startswith("-"): i += 1; continue
    url = item
    i += 1
parsed = urlsplit(url or "")
query = parse_qs(parsed.query)
event = None
payload = {}
if parsed.hostname == "gitee.com" and parsed.path.endswith("/releases"):
    event, payload = "gitee-create", {"id": 987654321}
elif parsed.hostname == "gitee.com" and parsed.path.endswith("/attach_files"):
    event = "gitee-asset"
    payload = {"name": Path(upload).name, "size": Path(upload).stat().st_size}
elif parsed.hostname == "api.github.com" and parsed.path.endswith("/releases"):
    event, payload = "github-create", {"id": 555000111}
elif parsed.hostname == "uploads.github.com":
    event = "github-asset"
    payload = {"name": (query.get("name") or [""])[0],
               "size": Path(body).stat().st_size, "state": "uploaded"}
else:
    print("unexpected mocked URL", url, file=sys.stderr)
    raise SystemExit(22)
if event in ("gitee-asset", "github-asset") and os.environ.get("STUB_BAD_ASSET") == "1":
    payload["size"] -= 1
with (Path(os.environ["STUB_LOG"]) / "events.jsonl").open("a", encoding="utf-8") as f:
    f.write(json.dumps({"kind": "curl", "event": event}) + "\n")
if out:
    Path(out).write_text(json.dumps(payload), encoding="utf-8")
if write_fmt:
    sys.stdout.write(write_fmt.replace("%{http_code}", "201").replace("\\n", "\n"))
'''

DOCTOR_STUB = r'''#!/usr/bin/env python3
print("OK isolated doctor stub")
'''


def write(path, content, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)


def run(command, env, cwd, timeout=180):
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout)


class Fixture:
    def __init__(self, temp):
        self.root = Path(temp)
        self.project = self.root / "project with spaces"
        self.stub = self.root / "mock tools"
        self.home = self.root / "home"
        self.logs = self.root / "logs"
        self.project.mkdir()
        self.stub.mkdir()
        self.home.mkdir()
        self.logs.mkdir()
        write(self.home / ".android/debug.keystore", "mock signer presence only")
        self._create_project()
        self._create_stubs()
        self._init_git()

    def _create_project(self):
        p = self.project
        for name in ("scripts", "state", "dist/HyperOS_XJ_New/app",
                     "ToolboxApp/androidApp", "engine"):
            (p / name).mkdir(parents=True, exist_ok=True)
        shutil.copy2(PACKAGE_SOURCE, p / "scripts/package_module.sh")
        shutil.copy2(RELEASE_SOURCE, p / "scripts/release_module.sh")
        (p / "scripts/package_module.sh").chmod(0o755)
        (p / "scripts/release_module.sh").chmod(0o755)
        write(p / "scripts/doctor.py", DOCTOR_STUB, 0o755)
        write(p / "ToolboxApp/gradlew", GRADLE_STUB, 0o755)
        sdk_root = self.root / "mock-sdk"
        write(p / "ToolboxApp/local.properties", f"sdk.dir={sdk_root}\n")
        sdk = sdk_root / "build-tools/37.0.0"
        write(sdk / "aapt", AAPT_STUB, 0o755)
        write(sdk / "apksigner", APKSIGNER_STUB, 0o755)
        write(p / "dist/HyperOS_XJ_New/module.prop",
              "id=rezhale_toolbox\nname=Test\nversion=3.1.66\nversionCode=376\n")
        write(p / "dist/HyperOS_XJ_New/META-INF/com/google/android/update-binary",
              "#!/bin/sh\nexit 0\n", 0o755)
        write(p / "dist/HyperOS_XJ_New/engine.sh", "#!/bin/sh\ntrue\n", 0o755)
        write(p / "engine/engine.sh", "#!/bin/sh\ntrue\n", 0o755)
        self.installed_apk = p / "dist/HyperOS_XJ_New/app/rezhale_toolbox.apk"
        self.installed_apk.write_text(json.dumps({
            "package": "com.hyperos.xj", "version": "3.1.66", "code": "376",
            "debuggable": True, "cert": CERT, "signed": True,
        }), encoding="utf-8")
        self.installed_hash = hashlib.sha256(self.installed_apk.read_bytes()).hexdigest()
        config = {
            "repositories": {"source": {"origin": f"https://gitee.com/{GITEE_REPO}.git",
                                               "mirror": f"https://github.com/{GITHUB_REPO}.git"}},
            "android_signing": {"variant": "debug", "keystore": "~/.android/debug.keystore",
                                 "certificate_sha256": CERT},
        }
        write(p / "state/workspace.json", json.dumps(config))
        write(p / "latest.json", json.dumps({"version": "3.1.66", "versionCode": 376,
                                               "notes": "prior release", "url": ""}))
        write(p / "state/release.json", json.dumps({"history": []}))
        write(p / ".gitignore", "ToolboxApp/androidApp/build/\n")

    def _create_stubs(self):
        for name, body in (("git", GIT_STUB), ("curl", CURL_STUB)):
            write(self.stub / name, body, 0o755)

    def _init_git(self):
        env = self.env()
        result = run([REAL_GIT, "init", "-q", "-b", "master", str(self.project)], env, self.root)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        for key, value in (("user.name", "isolated test"),
                           ("user.email", "regression@example.invalid")):
            result = run([REAL_GIT, "-C", str(self.project), "config", key, value], env, self.root)
            if result.returncode:
                raise AssertionError(result.stderr)
        result = run([REAL_GIT, "-C", str(self.project), "add", "-A"], env, self.root)
        if result.returncode:
            raise AssertionError(result.stderr)
        result = run([REAL_GIT, "-C", str(self.project), "commit", "-qm", "fixture"], env, self.root)
        if result.returncode:
            raise AssertionError(result.stderr)

    def env(self, extra=None):
        values = {
            "PATH": f"{self.stub}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            "HOME": str(self.home),
            "TMPDIR": str(self.root),
            "STUB_LOG": str(self.logs),
            "STUB_CERT": CERT,
            "REAL_GIT": REAL_GIT,
            "GITEE_TOKEN": "mock-gitee-token",
            "GITHUB_TOKEN": "mock-github-token",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "PYTHONUTF8": "1",
            "LANG": "C",
        }
        if extra:
            values.update(extra)
        return values

    def run_package(self, args, extra=None):
        return run(["bash", str(self.project / "scripts/package_module.sh"), *args],
                   self.env(extra), self.project, timeout=300)

    def run_release(self, args, extra=None):
        return run(["bash", str(self.project / "scripts/release_module.sh"), *args],
                   self.env(extra), self.project, timeout=300)

    def gradle_calls(self):
        path = self.logs / "gradle.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def events(self):
        path = self.logs / "events.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


class PackageReleaseRegression(unittest.TestCase):
    def setUp(self):
        if not REAL_GIT:
            self.skipTest("Git executable is unavailable")
        self.temp = tempfile.TemporaryDirectory(prefix="package-release-regression-")
        self.fx = Fixture(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def assert_installed_apk_unchanged(self):
        current = hashlib.sha256(self.fx.installed_apk.read_bytes()).hexdigest()
        self.assertEqual(current, self.fx.installed_hash)

    def test_production_package_uses_signed_release_and_preserves_dist_apk(self):
        result = self.fx.run_package(["3.1.66", "--asset", "release-test.zip"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.fx.gradle_calls()
        self.assertEqual(len(calls), 1)
        self.assertIn(":androidApp:assembleRelease", calls[0])
        self.assertIn("--offline", calls[0])
        self.assertIn("-Pandroid.enableResourceOptimizations=false", calls[0])
        archive = self.fx.project / "dist/release-test.zip"
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(z.testzip(), None)
            self.assertEqual([n for n in z.namelist() if n.endswith(".apk")],
                             ["app/rezhale_toolbox.apk"])
            built = json.loads(z.read("app/rezhale_toolbox.apk"))
            self.assertEqual((built["package"], built["version"], built["code"]),
                             ("com.hyperos.xj", "3.1.66", "376"))
            self.assertFalse(built["debuggable"])
            self.assertEqual(built["cert"], CERT)
        self.assert_installed_apk_unchanged()

    def test_local_release_wrapper_keeps_debug_build_semantics(self):
        result = self.fx.run_release(["--local"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.fx.gradle_calls()
        self.assertEqual(len(calls), 1)
        self.assertIn(":androidApp:assembleDebug", calls[0])
        self.assertIn("--offline", calls[0])
        self.assertNotIn("-Pandroid.enableResourceOptimizations=false", calls[0])
        asset = self.fx.project / "dist/热炸了工具箱_v3.1.66.zip"
        with zipfile.ZipFile(asset) as z:
            apk = json.loads(z.read("app/rezhale_toolbox.apk"))
            self.assertTrue(apk["debuggable"])
        self.assertFalse(self.fx.events())
        self.assert_installed_apk_unchanged()

    def test_missing_signer_stops_before_gradle(self):
        result = self.fx.run_package(["3.1.66", "--asset", "no-signer.zip"],
                                     {"HOME": str(self.fx.root / "empty-home")})
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("既有 Android 签名文件缺失", result.stdout + result.stderr)
        self.assertFalse(self.fx.gradle_calls())
        self.assertFalse((self.fx.project / "dist/no-signer.zip").exists())
        self.assert_installed_apk_unchanged()

    def test_bad_signature_blocks_archive_and_restores_release_version(self):
        prop = self.fx.project / "dist/HyperOS_XJ_New/module.prop"
        before = prop.read_bytes()
        result = self.fx.run_release(["3.1.67", "--notes", "mock"],
                                     {"STUB_CERT": "0" * 64})
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("签名证书", result.stdout + result.stderr)
        self.assertEqual(prop.read_bytes(), before)
        self.assertFalse((self.fx.project / "dist/rezhale_toolbox_v3.1.67.zip").exists())
        self.assertFalse(self.fx.events())
        self.assert_installed_apk_unchanged()

    def test_release_manifest_mismatch_is_rejected(self):
        for key, value, message in (
                ("STUB_PACKAGE", "com.wrong.package", "packageId 不符"),
                ("STUB_VERSION", "9.9.9", "APK 版本不符"),
                ("STUB_CODE", "999", "APK 版本不符"),
                ("STUB_DEBUGGABLE", "1", "debuggable=true")):
            with self.subTest(key=key):
                result = self.fx.run_package(["3.1.66", "--asset", "invalid.zip"], {key: value})
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(message, result.stdout + result.stderr)
                self.assertFalse((self.fx.project / "dist/invalid.zip").exists())
                self.assert_installed_apk_unchanged()

    def test_existing_module_apk_signature_must_match_registry(self):
        result = self.fx.run_package(["3.1.66", "--asset", "existing-signer.zip"],
                                     {"STUB_INSTALLED_CERT": "0" * 64})
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("既有 APK 的签名证书", result.stdout + result.stderr)
        self.assertFalse((self.fx.project / "dist/existing-signer.zip").exists())
        self.assert_installed_apk_unchanged()

    def test_existing_archive_is_preserved(self):
        archive = self.fx.project / "dist/existing.zip"
        original = b"existing user archive"
        archive.write_bytes(original)
        result = self.fx.run_package(["3.1.66", "--asset", "existing.zip"])
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("目标归档已存在", result.stdout + result.stderr)
        self.assertEqual(archive.read_bytes(), original)
        self.assert_installed_apk_unchanged()

    def test_non_unique_release_apk_path_is_rejected(self):
        result = self.fx.run_package(["3.1.66", "--asset", "duplicate.zip"],
                                     {"STUB_EXTRA_APK": "1"})
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("APK 数量或路径不符", result.stdout + result.stderr)
        self.assertFalse((self.fx.project / "dist/duplicate.zip").exists())
        self.assert_installed_apk_unchanged()

    def test_latest_master_push_follows_both_release_asset_checks(self):
        result = self.fx.run_release(["3.1.67", "--notes", "release regression"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        events = self.fx.events()
        kinds = [(event.get("event") or event.get("kind"), event.get("ref")) for event in events]
        gitee_asset = next(i for i, item in enumerate(kinds) if item[0] == "gitee-asset")
        github_asset = next(i for i, item in enumerate(kinds) if item[0] == "github-asset")
        master_pushes = [i for i, item in enumerate(kinds)
                         if item == ("git-push", "master")]
        self.assertEqual(len(master_pushes), 2)
        self.assertLess(gitee_asset, min(master_pushes))
        self.assertLess(github_asset, min(master_pushes))
        self.assertTrue((self.fx.project / "dist/rezhale_toolbox_v3.1.67.zip").is_file())
        self.assert_installed_apk_unchanged()

    def test_bad_release_asset_never_pushes_latest_master(self):
        latest = (self.fx.project / "latest.json").read_bytes()
        release_state = (self.fx.project / "state/release.json").read_bytes()
        result = self.fx.run_release(["3.1.67", "--notes", "bad asset"],
                                     {"STUB_BAD_ASSET": "1"})
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("资产校验失败", result.stdout + result.stderr)
        events = self.fx.events()
        self.assertFalse(any(event.get("kind") == "git-push" and event.get("ref") == "master"
                             for event in events))
        self.assertTrue(any(event.get("kind") == "git-push" and event.get("ref") == "v3.1.67"
                            for event in events))
        self.assertEqual((self.fx.project / "latest.json").read_bytes(), latest)
        self.assertEqual((self.fx.project / "state/release.json").read_bytes(), release_state)
        self.assert_installed_apk_unchanged()


if __name__ == "__main__":
    unittest.main(verbosity=2)
