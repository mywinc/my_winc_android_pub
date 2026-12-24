"""Opt-in, offline APK signing on a trusted Linux release host only."""
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from publish import ANDROID, require, sha256

CERT = "51ed3e7c6eedf3c44ee2f20939c3dcd10f860d82a67be831d822d8af0472a53a"


def protected_file(variable):
    path = Path(os.environ[variable])
    info = path.lstat()
    require(path.is_absolute() and stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and info.st_mode & 0o077 == 0 and info.st_size > 0, "签名输入权限不符合要求。")
    return str(path)


def sign(dist, tag):
    require(not os.environ.get("GITHUB_ACTIONS") and sys.platform == "linux"
            and dist.is_absolute() and not dist.is_symlink()
            and re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[0-9]+)?", tag),
            "请从已验证构建的发布流程调用签名。")
    tools = Path(os.environ["MYWINC_ANDROID_TOOLS"])
    require(tools.is_absolute() and tools.name == "35.0.0", "需要 Android SDK Build Tools 35.0.0。")
    unsigned = dist / "unsigned.apk"
    apk = dist / "my_winc_android.apk"
    require({f.name for f in dist.iterdir()} == ANDROID | {unsigned.name}
            and all(f.is_file() and not f.is_symlink() for f in dist.iterdir()), "套件清单无效。")
    # Do not forward GitHub credentials, Java injection options or a password in argv.
    env = {k: os.environ[k] for k in ("PATH", "HOME", "JAVA_HOME") if k in os.environ}
    env["LC_ALL"] = "C"

    def run(program, *args):
        return subprocess.run([tools / program, *args], stdin=subprocess.DEVNULL, capture_output=True,
                              env=env, timeout=90, check=True).stdout

    def identity(path):
        line = run("aapt", "dump", "badging", path).decode("utf-8").splitlines()[0]
        match = re.match(r"package: name='org\.mywinc\.android' versionCode='([1-9][0-9]*)' "
                         r"versionName='([^']+)'", line)
        require(match and match[2] == tag[1:], "APK 身份或版本不匹配。")
        return match.groups()

    original = identity(unsigned)
    store = protected_file("MYWINC_ANDROID_KEYSTORE")
    store_password = protected_file("MYWINC_ANDROID_STORE_PASS_FILE")
    key_password = protected_file("MYWINC_ANDROID_KEY_PASS_FILE")
    alias = os.environ.get("MYWINC_ANDROID_ALIAS")
    with tempfile.TemporaryDirectory(dir=dist.parent) as temp:
        aligned = Path(temp) / "aligned.apk"
        run("zipalign", "-f", "4", unsigned, aligned)
        run("apksigner", "sign", "--ks", store, *(["--ks-key-alias", alias] if alias else []),
            "--ks-pass", "file:" + store_password, "--key-pass", "file:" + key_password,
            "--v4-signing-enabled", "false", "--out", apk, aligned)
    report = run("apksigner", "verify", "--verbose", "--print-certs", apk)
    certificates = re.findall(rb"(?m)^Signer #[0-9]+ certificate SHA-256 digest: ([0-9a-f]+)$", report)
    require(certificates == [CERT.encode("ascii")] and identity(apk) == original, "签名证书或 APK 版本不符。")
    run("zipalign", "-c", "4", apk)
    unsigned.unlink()
    (dist / "signature.txt").write_bytes(report)
    sums = "".join(f"{sha256(path)}  {path.name}\n" for path in sorted(dist.iterdir())
                   if path.name != "SHA256SUMS")
    (dist / "SHA256SUMS").write_text(sums, encoding="ascii")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sign(Path(sys.argv[1]), sys.argv[2])
    except Exception:
        raise SystemExit("签名未完成，请检查本地工具和签名配置。") from None
