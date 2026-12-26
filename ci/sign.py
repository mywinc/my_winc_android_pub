"""Opt-in, offline APK signing on a trusted Linux release host only."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import zipfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from publish import ANDROID, require, sha256, validate

CERT = "51ed3e7c6eedf3c44ee2f20939c3dcd10f860d82a67be831d822d8af0472a53a"
PRIVATE = Path(__file__).resolve().parents[2] / "my_winc_android"


@contextmanager
def stage(name):
    # Tool diagnostics may include private paths, an alias or the full command.
    try:
        yield
    except (Exception, SystemExit):
        raise SystemExit("SIGN_FAILED:" + name) from None


def run(env, program, *args):
    return subprocess.run([program, *args], stdin=subprocess.DEVNULL, capture_output=True,
                          env=env, timeout=90, check=True).stdout


def source_code(env, source, tag):
    # Read the approved Git object, never the current checkout or a replacement ref.
    git_env = dict(env, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0",
                   GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    text = run(git_env, "git", "--no-replace-objects", "-C", PRIVATE, "cat-file", "blob",
               source + ":app/build.gradle").decode("utf-8")
    names = re.findall(r"""(?m)^[ \t]*versionName[ \t]+['"]([^'"]+)['"][ \t]*$""", text)
    codes = re.findall(r"(?m)^[ \t]*versionCode[ \t]+([1-9][0-9]*)[ \t]*$", text)
    require(names == [tag[1:]] and len(codes) == 1, "source")
    return codes[0]


def check_unsigned(path):
    with path.open("rb") as stream, zipfile.ZipFile(stream) as apk:
        names = apk.namelist()
        require(len(names) == len(set(names)) and {"AndroidManifest.xml", "classes.dex"} <= set(names),
                "input")
        require(not any(re.fullmatch(r"META-INF/(?:SIG-.*|.*\.(?:SF|RSA|DSA|EC))", name, re.I)
                        for name in names), "input")
        # v2/v3 signatures are outside the ZIP entries, just before the central directory.
        stream.seek(apk.start_dir - 16)
        require(stream.read(16) != b"APK Sig Block 42", "input")


def check_identity(env, tools, path, tag, code):
    line = run(env, tools / "aapt", "dump", "badging", path).decode("utf-8").splitlines()[0]
    prefix = f"package: name='org.mywinc.android' versionCode='{code}' versionName='{tag[1:]}'"
    require(line == prefix or line.startswith(prefix + " "), "identity")


def protected_file(variable, dist):
    path = Path(os.environ[variable])
    info = path.lstat()
    require(path.is_absolute() and stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and info.st_mode & 0o077 == 0 and info.st_size > 0 and os.access(path, os.R_OK)
            and dist.resolve() not in path.resolve().parents, "credentials")
    return str(path)


def check_certificate(env, keytool, store, store_password, alias):
    # Require a single selected key entry. The first certificate is its leaf.
    listing = run(env, keytool, "-J-Duser.language=en", "-J-Duser.country=US", "-list", "-rfc",
                  "-keystore", store, "-storepass:file", store_password,
                  *(["-alias", alias] if alias else []))
    entries = re.findall(rb"(?m)^Entry type: ([^\r\n]+)", listing)
    pem = re.search(rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", listing, re.S)
    require(entries == [b"PrivateKeyEntry"] and pem, "certificate")
    der = ssl.PEM_cert_to_DER_cert(pem[0].decode("ascii"))
    require(hashlib.sha256(der).hexdigest() == CERT, "certificate")


def sign(dist, tag, source):
    with stage("input"):
        require(not os.environ.get("GITHUB_ACTIONS") and sys.platform == "linux"
                and dist.is_absolute() and re.fullmatch("[0-9a-f]{40}", source)
                and re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[0-9]+)?", tag), "input")
        unsigned = dist / "unsigned.apk"
        digests = validate(dist, ANDROID | {unsigned.name}, source)
        check_unsigned(unsigned)
        # Do not forward GitHub credentials, Java injection options or password contents.
        env = {k: os.environ[k] for k in ("PATH", "HOME", "JAVA_HOME") if k in os.environ}
        env["LC_ALL"] = "C"
    with stage("source"):
        code = source_code(env, source, tag)
    with stage("tools"):
        tools = Path(os.environ["MYWINC_ANDROID_TOOLS"])
        keytool = (Path(env["JAVA_HOME"]) / "bin/keytool" if env.get("JAVA_HOME")
                   else Path(shutil.which("keytool")))
        programs = [keytool, *(tools / name for name in ("aapt", "zipalign", "apksigner"))]
        require(tools.name == "35.0.0" and all(path.is_absolute() and path.is_file()
                and os.access(path, os.X_OK) for path in programs), "tools")
    with stage("identity"):
        check_identity(env, tools, unsigned, tag, code)
    with stage("credentials"):
        store = protected_file("MYWINC_ANDROID_KEYSTORE", dist)
        store_password = protected_file("MYWINC_ANDROID_STORE_PASS_FILE", dist)
        key_password = protected_file("MYWINC_ANDROID_KEY_PASS_FILE", dist)
        alias = os.environ.get("MYWINC_ANDROID_ALIAS")
        require(alias is None or (alias.strip() and alias.isprintable()), "credentials")
    with stage("certificate"):
        check_certificate(env, keytool, store, store_password, alias)
    with tempfile.TemporaryDirectory(dir=dist.parent) as temp:
        aligned = Path(temp) / "aligned.apk"
        apk = Path(temp) / "my_winc_android.apk"
        with stage("alignment"):
            require(sha256(unsigned) == digests[unsigned.name], "alignment")
            run(env, tools / "zipalign", "-f", "4", unsigned, aligned)
            run(env, tools / "zipalign", "-c", "4", aligned)
            check_identity(env, tools, aligned, tag, code)
        with stage("sign"):
            run(env, tools / "apksigner", "sign", "--ks", store, *(["--ks-key-alias", alias] if alias else []),
                "--ks-pass", "file:" + store_password, "--key-pass", "file:" + key_password,
                "--v4-signing-enabled", "false", "--out", apk, aligned)
        with stage("verify"):
            report = run(env, tools / "apksigner", "verify", "--verbose", "--print-certs", apk)
            certificates = re.findall(rb"(?m)^Signer #[0-9]+ certificate SHA-256 digest: ([0-9a-f]+)$", report)
            require(certificates == [CERT.encode("ascii")], "verify")
            check_identity(env, tools, apk, tag, code)
            run(env, tools / "zipalign", "-c", "4", apk)
        with stage("manifest"):
            require(validate(dist, ANDROID | {unsigned.name}, source) == digests, "manifest")
            apk.replace(dist / apk.name)
            (dist / "signature.txt").write_bytes(report)
            unsigned.unlink()
            sums = "".join(f"{sha256(path)}  {path.name}\n" for path in sorted(dist.iterdir())
                           if path.name != "SHA256SUMS")
            (dist / "SHA256SUMS").write_text(sums, encoding="ascii")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        dist, tag, source = sys.argv[1:]
        sign(Path(dist), tag, source)
    except Exception:
        raise SystemExit("SIGN_FAILED:input") from None
