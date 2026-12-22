import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class GradleSigningTests(unittest.TestCase):
    def run_gradle(self, task):
        env = {key: value for key, value in os.environ.items()
               if not key.startswith("REZHALE_")}
        return subprocess.run(
            ["./gradlew", task, "--offline"],
            cwd=ROOT / "ToolboxApp", env=env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180,
        )

    def test_release_entrypoints_require_key(self):
        for task in (":androidApp:assembleRelease", ":androidApp:bundleRelease",
                     ":androidApp:signReleaseBundle", ":androidApp:validateSigningRelease"):
            with self.subTest(task=task):
                result = self.run_gradle(task)
                self.assertNotEqual(result.returncode, 0, result.stdout[-4000:])
                self.assertIn("必须配置原签名 keystore", result.stdout)

    def test_help_remains_available(self):
        result = self.run_gradle("help")
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])

    def test_debug_build_remains_available(self):
        result = self.run_gradle(":androidApp:assembleDebug")
        self.assertEqual(result.returncode, 0, result.stdout[-4000:])


if __name__ == "__main__":
    unittest.main()
