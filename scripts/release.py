from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANDROID_DIR = ROOT / "android"
APP_GRADLE = ANDROID_DIR / "app" / "build.gradle.kts"
RELEASES_DIR = ROOT / "releases"
APK_OUTPUT = ANDROID_DIR / "app" / "build" / "outputs" / "apk" / "release" / "app-release.apk"


def find_gradle() -> str:
    gradlew = ANDROID_DIR / "gradlew.bat"
    if gradlew.exists():
        return str(gradlew)
    on_path = shutil.which("gradle")
    if on_path:
        return on_path
    dists = Path.home() / ".gradle" / "wrapper" / "dists"
    if dists.exists():
        matches = sorted(dists.rglob("gradle.bat"), reverse=True)
        if matches:
            return str(matches[0])
    raise RuntimeError("Không tìm thấy gradle.bat hoặc gradlew.bat")


def find_apksigner() -> str | None:
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if not sdk:
        candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk"
        if candidate.exists():
            sdk = str(candidate)
    if not sdk:
        return None
    bt = Path(sdk) / "build-tools"
    if not bt.exists():
        return None
    signers = sorted(bt.rglob("apksigner.bat"), reverse=True)
    return str(signers[0]) if signers else None


def read_version() -> tuple[int, str]:
    text = APP_GRADLE.read_text(encoding="utf-8")
    m_code = re.search(r"versionCode\s*=\s*(\d+)", text)
    m_name = re.search(r'versionName\s*=\s*"([^"]+)"', text)
    if not m_code or not m_name:
        raise RuntimeError(f"Không đọc được versionCode/versionName từ {APP_GRADLE}")
    return int(m_code.group(1)), m_name.group(1)


def write_version(code: int, name: str) -> None:
    text = APP_GRADLE.read_text(encoding="utf-8")
    text = re.sub(r"versionCode\s*=\s*\d+", f"versionCode = {code}", text, count=1)
    text = re.sub(r'versionName\s*=\s*"[^"]+"', f'versionName = "{name}"', text, count=1)
    APP_GRADLE.write_text(text, encoding="utf-8")


def bump_patch(version_name: str) -> str:
    parts = version_name.split(".")
    if len(parts) == 3 and all(p.isdigit() for p in parts):
        return f"{parts[0]}.{parts[1]}.{int(parts[2]) + 1}"
    return f"{version_name}.1"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description="Build & publish SnapLink APK for LAN OTA updates")
    parser.add_argument("--bump", action="store_true", help="Tự tăng versionCode và patch versionName")
    parser.add_argument("--version-name", help="Ghi đè versionName (vd: 1.1.0)")
    parser.add_argument("--changelog", default="", help="Ghi chú thay đổi cho bản cập nhật")
    parser.add_argument("--github", action="store_true", help="Đăng APK + latest.json lên GitHub Releases (NynMinWan/SnapLink)")
    parser.add_argument("--repo", default="NynMinWan/SnapLink", help="GitHub repo (mặc định: NynMinWan/SnapLink)")
    args = parser.parse_args()

    code, name = read_version()
    if args.bump or args.version_name:
        code += 1
        name = args.version_name or bump_patch(name)
        write_version(code, name)
        print(f"Updated version -> code={code}, name={name}")
    else:
        print(f"Building version -> code={code}, name={name}")

    gradle = find_gradle()
    print(f"Using Gradle: {gradle}")
    cmd = [gradle, "-p", str(ANDROID_DIR), "assembleRelease", "--no-daemon"]
    subprocess.run(cmd, check=True)

    if not APK_OUTPUT.exists():
        raise RuntimeError(f"Không tìm thấy APK đầu ra: {APK_OUTPUT}")

    apksigner = find_apksigner()
    if apksigner:
        subprocess.run([apksigner, "verify", str(APK_OUTPUT)], check=True)
        print("APK signature verified.")

    RELEASES_DIR.mkdir(parents=True, exist_ok=True)
    target_name = f"snaplink-v{name}.apk"
    target_apk = RELEASES_DIR / target_name
    shutil.copy2(APK_OUTPUT, target_apk)

    digest = sha256_file(target_apk)
    size_bytes = target_apk.stat().st_size
    manifest = {
        "versionCode": code,
        "versionName": name,
        "fileName": target_name,
        "sha256": digest,
        "sizeBytes": size_bytes,
        "changelog": args.changelog or f"Bản phát hành SnapLink v{name}",
    }
    manifest_path = RELEASES_DIR / "latest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\nDONE! Published locally:\n  APK:      {target_apk} ({size_bytes / 1024:.1f} KB)\n  SHA-256:  {digest}\n  Manifest: {manifest_path}")

    if args.github:
        tag = f"v{name}"
        notes = manifest["changelog"]
        # Create or update release via gh CLI
        check = subprocess.run(
            ["gh", "release", "view", tag, "--repo", args.repo],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if check.returncode == 0:
            subprocess.run(
                [
                    "gh", "release", "upload", tag,
                    str(target_apk), str(manifest_path),
                    "--repo", args.repo, "--clobber",
                ],
                check=True,
            )
            print(f"Updated existing GitHub Release: {tag}")
        else:
            subprocess.run(
                [
                    "gh", "release", "create", tag,
                    str(target_apk), str(manifest_path),
                    "--repo", args.repo,
                    "--title", f"SnapLink {tag}",
                    "--notes", notes,
                ],
                check=True,
            )
            print(f"Created GitHub Release: {tag}")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
