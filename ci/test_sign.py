"""Exercise the offline signing checks using temporary fixtures and mocked tools only."""
import hashlib
import os
from pathlib import Path
import ssl
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sign

SOURCE = "a" * 40
TAG = "v1.2.3-rc.4"
FAKE_CERT = b"unit test certificate"
FINGERPRINT = hashlib.sha256(FAKE_CERT).hexdigest()
IDENTITY = b"package: name='org.mywinc.android' versionCode='13' versionName='1.2.3-rc.4' platformBuildVersionCode='35'\n"


class SigningTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        tools = root / "35.0.0"
        tools.mkdir()
        (root / "bin").mkdir()
        for tool in (tools / "apksigner", tools / "aapt", tools / "zipalign", root / "bin/keytool"):
            tool.touch(mode=0o700)
        env = {"JAVA_HOME": str(root), "MYWINC_ANDROID_TOOLS": str(tools),
               "GH_TOKEN": "fake-token", "JAVA_TOOL_OPTIONS": "fake-option"}
        for name in ("KEYSTORE", "STORE_PASS_FILE", "KEY_PASS_FILE"):
            path = root / name
            path.write_bytes(b"fake-password")
            path.chmod(0o600)
            env["MYWINC_ANDROID_" + name] = str(path)
        for patch in (mock.patch.dict(os.environ, env, clear=True), mock.patch.object(sign, "CERT", FINGERPRINT),
                      mock.patch.object(subprocess, "run", side_effect=self.tool)):
            patch.start()
            self.addCleanup(patch.stop)
        self.dist = root / "dist"
        self.dist.mkdir()
        self.unsigned = self.dist / "unsigned.apk"
        with zipfile.ZipFile(self.unsigned, "w") as archive:
            archive.writestr("AndroidManifest.xml", "fixture")
            archive.writestr("classes.dex", "fixture")
        for name in sign.ANDROID - {"SHA256SUMS", "commit.txt"}:
            (self.dist / name).write_text("fixture")
        (self.dist / "commit.txt").write_text(SOURCE + "\n")
        self.checksums()
        self.gradle = b"    versionCode 13\n    versionName '1.2.3-rc.4'\n"
        self.identities = {}
        self.listing = b"Entry type: PrivateKeyEntry\n" + ssl.DER_cert_to_PEM_cert(FAKE_CERT).encode()
        self.report = f"Signer #1 certificate SHA-256 digest: {FINGERPRINT}\n".encode()
        self.calls = []
        self.fail_sign = False

    def checksums(self):
        rows = [f"{sign.sha256(p)}  {p.name}\n" for p in self.dist.iterdir() if p.name != "SHA256SUMS"]
        (self.dist / "SHA256SUMS").write_text("".join(rows))

    def tool(self, command, **kwargs):
        program = Path(command[0]).name
        args = [str(arg) for arg in command[1:]]
        self.calls.append((program, args))
        self.assertFalse({"GH_TOKEN", "JAVA_TOOL_OPTIONS", "MYWINC_ANDROID_KEYSTORE"} & kwargs["env"].keys())
        self.assertNotIn("fake-password", " ".join(args))
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertTrue(kwargs["capture_output"] and kwargs["check"])
        output = b""
        if program == "git":
            self.assertIn("--no-replace-objects", args)
            self.assertEqual(args[-3:], ["cat-file", "blob", SOURCE + ":app/build.gradle"])
            self.assertEqual(kwargs["env"]["GIT_ALLOW_PROTOCOL"], "")
            output = self.gradle
        elif program == "aapt":
            output = self.identities.get(Path(args[-1]).name, IDENTITY)
        elif program == "keytool":
            self.assertIn("-storepass:file", args)
            output = self.listing
        elif program == "zipalign":
            if args[0] == "-f":
                Path(args[-1]).write_bytes(Path(args[-2]).read_bytes())
            else:
                self.assertEqual(args[:2], ["-c", "4"])
        elif program == "apksigner" and args[0] == "sign":
            if self.fail_sign:
                raise subprocess.CalledProcessError(1, ["private-path"], stderr=b"private details")
            self.assertTrue(args[args.index("--ks-pass") + 1].startswith("file:"))
            self.assertTrue(args[args.index("--key-pass") + 1].startswith("file:"))
            Path(args[args.index("--out") + 1]).write_bytes(b"signed fixture")
        elif program == "apksigner" and args[0] == "verify":
            output = self.report
        else:
            self.fail("Unexpected tool invocation")
        return subprocess.CompletedProcess(command, 0, stdout=output)

    def rejected(self, stage, signed=False):
        with self.assertRaises(SystemExit) as failure:
            sign.sign(self.dist, TAG, SOURCE)
        self.assertEqual(failure.exception.code, "SIGN_FAILED:" + stage)
        self.assertEqual(any(p == "apksigner" and args[0] == "sign" for p, args in self.calls), signed)
        self.assertTrue(self.unsigned.is_file())
        self.assertFalse((self.dist / "my_winc_android.apk").exists())

    def test_sign_and_recheck_manifest(self):
        sign.sign(self.dist, TAG, SOURCE)
        expected = sign.ANDROID | {"my_winc_android.apk", "signature.txt"}
        sign.validate(self.dist, expected, SOURCE)
        programs = [p for p, _ in self.calls]
        self.assertLess(programs.index("keytool"), programs.index("apksigner"))
        self.assertEqual(programs.count("aapt"), 3)
        self.assertEqual(programs.count("zipalign"), 3)

    def test_alias_selects_the_same_entry_before_and_during_signing(self):
        os.environ["MYWINC_ANDROID_ALIAS"] = "fixture-key"
        sign.sign(self.dist, TAG, SOURCE)
        for program, flag in (("keytool", "-alias"), ("apksigner", "--ks-key-alias")):
            args = next(args for p, args in self.calls if p == program)
            self.assertEqual(args[args.index(flag) + 1], "fixture-key")

    def test_refuses_actions_or_a_changed_bundle(self):
        os.environ["GITHUB_ACTIONS"] = "true"
        self.rejected("input")
        del os.environ["GITHUB_ACTIONS"]
        (self.dist / "LICENSE").write_text("changed")
        self.rejected("input")
        self.assertFalse(self.calls)

    def test_refuses_existing_signature(self):
        with zipfile.ZipFile(self.unsigned, "a") as archive:
            archive.writestr("META-INF/DEBUG.RSA", "existing signature")
        self.checksums()
        self.rejected("input")
        self.assertFalse(self.calls)

    def test_ambiguous_private_version(self):
        self.gradle += b"versionCode 14\n"
        self.rejected("source")

    def test_private_code_differs_from_unsigned_apk(self):
        self.gradle = self.gradle.replace(b"13", b"14")
        self.rejected("identity")
        self.assertFalse(any(p == "keytool" for p, _ in self.calls))

    def test_insecure_password_permissions(self):
        Path(os.environ["MYWINC_ANDROID_KEY_PASS_FILE"]).chmod(0o644)
        self.rejected("credentials")
        self.assertFalse(any(p == "keytool" for p, _ in self.calls))

    def test_ambiguous_key_store(self):
        self.listing *= 2
        self.rejected("certificate")

    def test_wrong_key_before_signing(self):
        self.listing = b"Entry type: PrivateKeyEntry\n" + ssl.DER_cert_to_PEM_cert(b"wrong").encode()
        self.rejected("certificate")

    def test_aligned_apk_version_changed(self):
        self.identities["aligned.apk"] = IDENTITY.replace(b"13", b"14")
        self.rejected("alignment")

    def test_tool_failure_reports_only_stage(self):
        self.fail_sign = True
        self.rejected("sign", signed=True)

    def test_signed_apk_version_changed(self):
        self.identities["my_winc_android.apk"] = IDENTITY.replace(b"13", b"14")
        self.rejected("verify", signed=True)

    def test_unexpected_additional_signer(self):
        self.report += self.report.replace(b"#1", b"#2")
        self.rejected("verify", signed=True)


class CertificateReaderTest(unittest.TestCase):
    def test_official_keytool_listing_with_and_without_alias(self):
        # Use a throwaway entry on the runner. No app or production store is involved.
        keytool = shutil.which("keytool")
        self.assertTrue(keytool)
        with tempfile.TemporaryDirectory() as folder:
            store = Path(folder) / "fixture.jks"
            password = Path(folder) / "fixture.pass"
            password.write_text(secrets.token_hex(20) + "\n", encoding="ascii")
            env = {"PATH": os.environ["PATH"], "HOME": folder, "LC_ALL": "C"}
            flags = ["-keystore", store, "-storepass:file", password]
            sign.run(env, keytool, "-genkeypair", *flags, "-storetype", "JKS", "-keypass:file",
                     password, "-alias", "fixture", "-keyalg", "RSA", "-keysize", "2048",
                     "-dname", "CN=Temporary fixture", "-validity", "1")
            der = sign.run(env, keytool, "-exportcert", *flags, "-alias", "fixture")
            with mock.patch.object(sign, "CERT", hashlib.sha256(der).hexdigest()):
                for alias in (None, "fixture"):
                    sign.check_certificate(env, keytool, str(store), str(password), alias)


if __name__ == "__main__":
    unittest.main()
