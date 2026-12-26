"""Builds the test app and slices with both engines on a phone, for evidence.py.

A phone test only counts while this file and comparing.py say the same (gate.maker), comments, docstrings and layout apart."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate  # noqa: E402
from comparing import ORCA_IMAGE, ROOT, build, docker, generator, must, run  # noqa: E402

TEST_PACKAGE = "io.github.gccammelli.pandy.slicer.testbed"
TEST_APK = ROOT / "app/build/outputs/apk/debug/app-debug.apk"


def build_test_app():
    os.umask(0o022)  # as in comparing.py: both use the same build folders
    for engine in gate.ENGINES:
        build(engine, "aarch64")
    must("engine/package-android.sh")
    must(sys.executable, "engine/orca/package.py")
    must("./gradlew", "-q", "-Ppandy.testbed", ":app:assembleDebug")


def still_ours(adb: tuple, sha256: str):
    """The phone can be shared: refuses unless the app on it is the one with this hash."""
    path = subprocess.run([*adb, "shell", "pm", "path", TEST_PACKAGE], capture_output=True, text=True).stdout.split("package:")[-1].strip()
    said = subprocess.run([*adb, "shell", "sha256sum", path], capture_output=True, text=True).stdout.split() if path else []
    if said[:1] != [sha256]:
        raise SystemExit("The phone doesn't have the app that was just built. The engine being tested gets no record.")


def results(serial: str, keep: Path):
    """Each engine with what the phone showed, as soon as its checks are done. [keep]: a folder for the app under test."""
    build_test_app()
    adb = ("adb", "-s", serial)
    # phone-smoke.py takes its plates, and Orca's expected G-code, from the official build's run of the same cases.
    cases = sorted({case for checks in gate.PHONE_CHECKS.values() for _, case in checks})
    must(sys.executable, "engine/orca/reference.py")
    must(*docker(ORCA_IMAGE, "python3", "engine/orca/smoke.py", "reference", *(a for case in cases for a in ("--case", case))))
    # Another build could replace the file in the meantime, so everything is about this copy.
    with tempfile.TemporaryDirectory(dir=keep) as tmp:
        apk = Path(shutil.copy2(TEST_APK, tmp))
        local, files, offered = hashlib.sha256(apk.read_bytes()).hexdigest(), gate.apk_files(apk), gate.apk_catalog(apk)
        must(*adb, "install", "-r", apk)
    still_ours(adb, local)
    system = subprocess.run([*adb, "shell", "getprop", "ro.build.version.release"], capture_output=True, text=True, check=True).stdout.strip()
    phones = ROOT / "build/orca/phones" / serial
    for engine in gate.ENGINES:
        runs, version = [], "unknown"
        for check, case in sorted(gate.PHONE_CHECKS[engine]):
            before = set(phones.glob("*")) if phones.exists() else set()
            code = run(sys.executable, "engine/orca/phone-smoke.py", "--serial", serial, "--engine", engine, "--case", case, "--check", check).returncode
            still_ours(adb, local)  # another session may use the phone too: then this check may have been of its app
            made = (set(phones.glob("*")) if phones.exists() else set()) - before
            result = {}
            if len(made) == 1 and (output := made.pop()).joinpath("result.json").exists():
                result = json.loads((output / "result.json").read_text())
                if check == "slice" and (output / "out.gcode.3mf").exists():
                    version = generator(output / "out.gcode.3mf")
            runs.append({"check": check, "case": case, "passed": code == 0 and bool(result), "md5_verified": result.get("md5_verified"),
                         "safety_problems": result.get("safety_problems"), "identical": result.get("gcode_identical_except_timestamp"),
                         "gcode_sha256": result.get("raw_gcode_sha256"), "seconds": result.get("seconds")})
        yield engine, dict(engine_version=version, android=system, apk_sha256=local, apk_files=files,
                           catalog_sha256=gate.catalog_digest(offered[engine]), runs=runs)
