import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "package_rezhale_v4", ROOT / "tools/package_rezhale_v4.py"
)
PACKAGE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PACKAGE)

RELEASE_CERT = "a0123c41084f84318d995d13db17abbd1c8ad77f795edf76a5679257623b90c6"
DEBUG_CERT = "67ad9eb6abecaca135ef1b26845fc554b50b9534dc60a3e58eced4b0bff720c1"
LEGACY_CERT = "b241a595f7eea495aa13ea2ed31abec68c6cb7df8a1a53a5b2e6eaf7a9d3c07e"


class PackageSigningTests(unittest.TestCase):
    def run_verification(self, certificate):
        def command(argv, **kwargs):
            if "aapt2" in str(argv[0]):
                return SimpleNamespace(stdout=(
                    "package: name='com.rezhale.toolbox' versionCode='5230' "
                    "versionName='4.0.0 r3'\n"
                ))
            return SimpleNamespace(stdout=(
                "Verifies\n"
                "Verified using v2 scheme (APK Signature Scheme v2): true\n"
                "Number of signers: 1\n"
                f"Signer #1 certificate SHA-256 digest: {certificate}\n"
            ))

        with patch.object(PACKAGE, "android_tool", side_effect=lambda name: Path(name)), \
                patch.object(PACKAGE, "command", side_effect=command):
            PACKAGE.verify_apk_identity(Path("fixture.apk"), PACKAGE.release_certificate())

    def test_release_certificate_matches_current_release_record(self):
        self.assertEqual(PACKAGE.release_certificate(), RELEASE_CERT)

    def test_rejects_workspace_debug_certificate(self):
        with self.assertRaisesRegex(PACKAGE.PackageError, "当前发布基线"):
            self.run_verification(DEBUG_CERT)

    def test_rejects_previous_official_certificate(self):
        with self.assertRaisesRegex(PACKAGE.PackageError, "当前发布基线"):
            self.run_verification(LEGACY_CERT)

    def test_accepts_current_release_certificate(self):
        self.run_verification(RELEASE_CERT)


if __name__ == "__main__":
    unittest.main()
