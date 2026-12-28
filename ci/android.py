"""Run Android checks without sending source excerpts or raw tool logs to public CI."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile


GRADLE_SHA256 = "20f1b1176237254a6fc204d8434196fa11a4cfb387567519c61556e8710aed78"
ROOT = Path(__file__).resolve().parents[1]
PHASE = "runner setup"


def stage(label):
    global PHASE
    PHASE = label
    print(f"Checking {label}", flush=True)


def emulator_diagnostics(report):
    # Report a bounded set of categories and test line numbers, never raw
    # exceptions, paths, screenshots, user data or emulator output.
    screens = ("editor", "files", "settings", "iris", "phone-themes", "phone-theme-light",
               "phone-theme-dark", "assistant-chat", "pad-landscape", "pad-assistant", "pad-themes",
               "pad-theme-light", "pad-theme-dark", "pad-portrait", "pad-narrow", "pad-restored")
    completed = [str(i + 1) for i, name in enumerate(screens) if Path(f"screenshots/{name}.png").is_file()]
    print("Emulator check: captured stages", ",".join(completed) or "none", flush=True)
    for field, code in re.findall(rb"(?m)^(reason=|status=|AVD process exited: )([0-9]{1,3})\r?$", report)[:8]:
        print("Emulator check: app exit", field.decode("ascii"), int(code), flush=True)
    for name in re.findall(rb"MYWINC_STEP (phone|tablet|activity|workspace|preview|save-light|save-dark|restore)\b", report)[:16]:
        print("Emulator check: reached", name.decode("ascii"), flush=True)
    for label, marker in (
        ("phone themes passed", b"Theme checks passed on phone"),
        ("tablet themes passed", b"Theme checks passed on pad"),
        ("phone complete", b"MYWINC_SMOKE_OK"),
        ("tablet complete", b"MYWINC_TABLET_OK"),
        ("phone theme", b"Phone theme "), ("tablet theme", b"Tablet theme "),
        ("color format", b"Expected an opaque"), ("color contrast", b" contrast "),
        ("sample color", b"sample "), ("swatch", b"ANSI preview"),
        ("selection", b"active card"), ("viewport", b"outside scroll viewport"),
        ("navigation", b"jump to "), ("focus", b"lost focus"),
        ("horizontal overflow", b"horizontal overflow"), ("clipped", b"clipped theme"),
        ("keyboard", b"keyboard focus"), ("terminal", b"xterm "),
        ("timeout", b"Timed out waiting"), ("JavaScript type", b"TypeError:"),
        ("JavaScript reference", b"ReferenceError:"), ("screenshot", b"Missing screenshot:"),
        ("app exception", b"MYWINC_APP_FAILED"), ("test exception", b"MYWINC_SMOKE_FAILED"),
        ("test started", b"INSTRUMENTATION_STATUS:"), ("test result", b"INSTRUMENTATION_RESULT:"),
        ("test finished", b"INSTRUMENTATION_CODE:"), ("test runner", b"INSTRUMENTATION_FAILED"),
        ("process crash", b"Process crashed"), ("native crash", b"Fatal signal"),
        ("renderer crash", b"Renderer process"), ("Java crash", b"FATAL EXCEPTION"),
        ("unsupported operation", b"UnsupportedOperationException"),
        ("out of memory", b"OutOfMemoryError"), ("assertion", b"AssertionError"),
        ("storage", b"No space left"), ("security", b"SecurityException"),
        ("segfault", b"Segmentation fault"), ("host killed process", b"Killed "),
        ("emulator panic", b"PANIC:"), ("emulator fatal", b"FATAL:"),
        ("package setup", b"Unable to find instrumentation"), ("not responding", b"ANR in "),
        ("device offline", b"device offline"), ("transport", b"adb: error"),
        ("device exited", b"device not found"), ("tool error", b"Exception occurred while executing"),
        ("crash log", b"beginning of crash"), ("test timeout", b"TimeoutException"),
        ("renderer terminated", b"Render process"), ("syntax", b"SyntaxError:"),
        ("invalid CSS color", b"opaque sRGB"), ("clipboard or focus", b"focus"),
    ):
        if marker in report:
            print("Emulator check:", label, flush=True)
    for name, line in re.findall(rb"(SmokeRunner|TabletChecks)\.java:(\d{1,4})\)", report)[:6]:
        print("Location", "phone" if name == b"SmokeRunner" else "tablet", int(line), flush=True)
    for line, column in re.findall(rb"(?:<anonymous>|VM\d*|:):(\d{1,4}):(\d{1,4})", report)[:6]:
        print(f"Location JS {int(line)}:{int(column)}", flush=True)


def run(*args, extra=None, timeout=600, diagnose=None):
    # Child commands never write directly to the Actions log or workflow metadata.
    env = os.environ.copy()
    for key in ("GITHUB_ENV", "GITHUB_OUTPUT", "GITHUB_PATH", "GITHUB_STEP_SUMMARY",
                "GITHUB_STATE", "ACTIONS_RUNTIME_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
        env.pop(key, None)
    env.update(extra or {})
    with tempfile.TemporaryFile() as output:
        proc = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                              env=env, timeout=timeout)
        output.seek(0)
        report = output.read(1024 * 1024)
        if proc.returncode and diagnose:
            print("Emulator check: exit status", proc.returncode, flush=True)
            diagnose(report)
        proc.check_returncode()
        return report


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def inputs(*, themes=False):
    text = Path("app/build.gradle").read_text(encoding="utf-8")
    versions = re.findall(r"""(?m)^\s*versionName\s+['"]([^'"]+)['"]\s*$""", text)
    codes = re.findall(r"(?m)^\s*versionCode\s+([1-9][0-9]*)\s*$", text)
    commit = (ROOT / "source.sha").read_text(encoding="ascii").strip()
    if len(versions) != 1 or len(codes) != 1 or not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[0-9]+)?", versions[0]):
        raise ValueError()
    if themes:
        if (os.environ["GITHUB_EVENT_NAME"] != "workflow_dispatch" or
                os.environ["GITHUB_REPOSITORY"] != "mywinc/my_winc_android_pub" or
                os.environ["GITHUB_REF"] != "refs/heads/main"):
            raise ValueError()
    elif os.environ["GITHUB_REF_NAME"].split("+", 1)[0] != "v" + versions[0]:
        raise ValueError()
    return versions[0], codes[0], commit


def windows(temp, java):
    stage("Windows command dependencies")
    classes = temp / "command-tests"
    run(sys.executable, "-I", "tools/dependencies.py", "--test-jars", classes)
    src = Path("app/src/main/java/org/mywinc/android")
    tests = Path("app/src/test/java/org/mywinc/android")
    stage("Windows Java compilation")
    run(java / "javac.exe", "-encoding", "UTF-8", "-d", classes, "-cp", classes / "*",
        src / "Workspace.java", src / "Paths.java", src / "Commands.java",
        src / "ProxySettings.java", tests / "CommandsTest.java", tests / "ProxySettingsTest.java")
    stage("Windows command and proxy tests")
    result = run(java / "java.exe", "-Dfile.encoding=UTF-8", "-cp", f"{classes};{classes}/*",
                 "org.junit.runner.JUnitCore", "org.mywinc.android.CommandsTest",
                 "org.mywinc.android.ProxySettingsTest")
    if not re.search(rb"OK \([1-9][0-9]* tests?\)", result):
        raise ValueError()


def prepare(temp, sdk):
    stage("Gradle distribution")
    archive = temp / "gradle.zip"
    run("curl", "-fLsS", "--retry", "4", "https://services.gradle.org/distributions/gradle-8.13-bin.zip",
        "-o", archive)
    if digest(archive) != GRADLE_SHA256:
        raise ValueError()
    run("unzip", "-q", archive, "-d", temp)
    archive.unlink()
    stage("offline dependencies and JavaScript")
    for folder in ("main", "androidTest"):
        files = list(Path(f"app/src/{folder}/assets").glob("*.js"))
        if not files:
            raise ValueError()
        for path in files:
            run("node", "--check", path)
    run(sys.executable, "-I", "tools/dependencies.py")
    run(sys.executable, "-I", "tools/verify_maven.py")
    stage("Android SDK and test prerequisites")
    run(sdk, "platforms;android-35", "build-tools;35.0.0", "platform-tools")
    run("sudo", "-n", "apt-get", "update", "-qq")
    run("sudo", "-n", "apt-get", "install", "-y", "--no-install-recommends", "openssh-server", "clangd")
    run("clangd", "--version")


def check_reports():
    reports = [ET.parse(p).getroot() for p in Path("app/build/test-results/testDebugUnitTest").glob("TEST-*.xml")]
    counts = [sum(int(report.get(field, "0")) for report in reports)
              for field in ("tests", "skipped", "failures", "errors")]
    total, skipped, failed, errors = counts
    if total <= skipped or failed or errors:
        raise ValueError()
    print(f"Passed {total-skipped} unit tests, skipped {skipped}", flush=True)


def exercise(temp, home, sdk, *, themes=False):
    stage("loopback SSH fixture")
    # Do not export private test paths into the public runner's GITHUB_ENV.
    fixture = temp / "ssh-fixture.env"
    run("bash", "tools/ssh-fixture.sh", extra={"GITHUB_ENV": str(fixture)})
    keys = {"FIXTURE", "KEY", "ROOT", "USER", "PORT", "FINGERPRINT", "JUMP_PORT", "JUMP_FINGERPRINT"}
    env = dict(line.split("=", 1) for line in fixture.read_text(encoding="utf-8").splitlines())
    if set(env) != {"MYWINC_SSH_" + key for key in keys}:
        raise ValueError()
    try:
        stage("offline release build and unit tests")
        run(temp / "gradle-8.13/bin/gradle", "--offline", "--no-daemon", "--console=plain", "--continue",
            "--dependency-verification", "strict", ":app:testDebugUnitTest", ":app:assembleDebug",
            ":app:assembleDebugAndroidTest", ":app:assembleRelease", extra=env, timeout=1000)
        check_reports()
        stage("API 35 emulator")
        shutil.rmtree(temp / "gradle-8.13")
        shutil.rmtree(temp / "mywinc-gradle")
        # The emulator needs free space for its data partition. This Java job never uses the NDK.
        if home == Path("/usr/local/lib/android/sdk") and (home / "ndk").is_dir():
            run("sudo", "-n", "rm", "-rf", "--", home / "ndk")
        run("sudo", "-n", "chown", str(os.getuid()), "/dev/kvm")
        run(sdk, "emulator", "system-images;android-35;google_apis;x86_64")
        free = shutil.disk_usage(temp).free // (1024 ** 2)
        print(f"Emulator check: {free} MiB free", flush=True)
        stage("phone, tablet, rotation, SSH and assistant tests")
        lost_device = False

        def diagnose(report):
            nonlocal lost_device
            emulator_diagnostics(report)
            lost_device = (b"device offline" in report or b"AVD process exited:" in report) and not any(
                marker in report for marker in (b"MYWINC_SMOKE_FAILED", b"MYWINC_APP_FAILED", b"Process crashed",
                                                b"INSTRUMENTATION_CODE: 0"))

        try:
            report = run("bash", "tools/emulator.sh", extra=env, timeout=1080,
                         diagnose=diagnose if themes else None)
        except subprocess.CalledProcessError:
            if not lost_device:
                raise
            # Run both layouts from a fresh AVD after transport loss. Keep
            # incomplete screenshots out of the second run's verification.
            stage("fresh emulator with guest graphics after device loss")
            Path("screenshots").rename(temp / "incomplete-screens")
            report = run("bash", "tools/emulator.sh", extra={**env, "MYWINC_GUEST_GPU": "1"},
                         timeout=1080, diagnose=emulator_diagnostics)
        if themes:
            stage("theme coverage on both devices")
            # Limit public output to the two device labels and their preset counts.
            counts = re.findall(rb"Theme checks passed on (phone|pad) \(([1-9][0-9]{0,3}) presets saved, system\)", report)
            if {device for device, _ in counts} != {b"phone", b"pad"} or len({n for _, n in counts}) != 1:
                raise ValueError()
            print(f"Passed theme checks for {int(counts[0][1])} presets on phone and tablet", flush=True)
    finally:
        run("bash", "tools/ssh-fixture.sh", "stop", extra=env)
        fixture.unlink(missing_ok=True)


def bundle(home, version, code, commit):
    stage("unsigned APK identity and packaged assets")
    dist = Path("dist")
    dist.mkdir()
    apk = dist / "unsigned.apk"
    shutil.copyfile("app/build/outputs/apk/release/app-release-unsigned.apk", apk)
    run(sys.executable, "-I", "tools/inspect-apk.py", apk)
    info = run(home / "build-tools/35.0.0/aapt", "dump", "badging", apk).decode("utf-8", "replace")
    identity = f"package: name='org.mywinc.android' versionCode='{code}' versionName='{version}'"
    if not info.startswith(identity):
        raise ValueError()
    stage("notices, tablet previews and checksums")
    for source in ("dependencies.json", "generated/assets/NOTICES.txt", "LICENSE", "gradle/verification-metadata.xml"):
        shutil.copy(source, dist)
    screens = ("landscape", "assistant", "portrait", "narrow", "restored", "themes", "theme-light", "theme-dark")
    with zipfile.ZipFile(dist / "tablet-preview.zip", "x", zipfile.ZIP_DEFLATED) as previews:
        for screen in screens:
            path = Path(f"screenshots/pad-{screen}.png")
            with path.open("rb") as stream:
                if stream.read(8) != b"\x89PNG\r\n\x1a\n":
                    raise ValueError()
            previews.write(path, path.name)
    (dist / "commit.txt").write_text(commit + "\n", encoding="ascii")
    sums = "".join(f"{digest(path)}  {path.name}\n" for path in sorted(dist.iterdir()))
    (dist / "SHA256SUMS").write_text(sums, encoding="ascii")
    print("Verified unsigned package. Signing and publication are separate.", flush=True)


def main():
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" or any(
        os.environ.get(key) for key in ("KEY_JKS", "STORE_PASSWORD", "KEY_PASSWORD",
                                        "TRANSFER_KEY", "SOURCE_ARCHIVE", "SOURCE_TREE")
    ):
        raise ValueError()
    os.chdir(ROOT / "work")
    temp = Path(os.environ["RUNNER_TEMP"])
    java = Path(os.environ["JAVA_HOME_17_X64"]) / "bin"
    themes = sys.argv[1:] == ["themes"]
    stage("manual scope and application version" if themes else "tag and application version")
    metadata = inputs(themes=themes)
    if sys.argv[1:] == ["windows"] and os.name == "nt":
        windows(temp, java)
    elif (themes or sys.argv[1:] == ["build"]) and sys.platform == "linux":
        home = Path(os.environ["ANDROID_HOME"])
        sdk = home / "cmdline-tools/latest/bin/sdkmanager"
        os.environ["JAVA_HOME"] = str(java.parent)
        os.environ["PATH"] = str(java) + os.pathsep + os.environ["PATH"]
        os.environ["GRADLE_USER_HOME"] = str(temp / "mywinc-gradle")
        prepare(temp, sdk)
        exercise(temp, home, sdk, themes=themes)
        bundle(home, *metadata)
    else:
        raise ValueError()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit(f"Failed during {PHASE}") from None
