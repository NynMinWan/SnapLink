from __future__ import annotations

import io
import json
import secrets
import socket
import threading
import time
from collections import OrderedDict
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any, Callable

from flask import Flask, jsonify, request, send_file
from PIL import Image

from config import ConfigStore

DISCOVERY_REQUEST = b"SNAPLINK_DISCOVER_V1"
SERVER_VERSION = "1.0.5"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
ALLOWED_FORMAT_EXT = {
    "PNG": ".png",
    "JPEG": ".jpg",
    "WEBP": ".webp",
    "GIF": ".gif",
    "BMP": ".bmp",
}


def read_latest_release(releases_dir: Path) -> tuple[dict[str, Any] | None, Path | None, str | None]:
    """Read releases/latest.json safely and resolve APK path within releases_dir."""
    manifest_path = releases_dir / "latest.json"
    if not manifest_path.exists():
        return None, None, "missing"
    try:
        meta = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(meta, dict):
            return None, None, "invalid"
    except (OSError, json.JSONDecodeError):
        return None, None, "invalid"

    file_name = str(meta.get("fileName", "")).strip()
    if not file_name:
        return None, None, "invalid"

    base = releases_dir.resolve()
    apk_path = (base / file_name).resolve()
    try:
        apk_path.relative_to(base)
    except ValueError:
        return None, None, "traversal"

    if not apk_path.is_file():
        return None, None, "missing"

    result = {
        "versionCode": int(meta.get("versionCode", 0)),
        "versionName": str(meta.get("versionName", "0.0.0")),
        "fileName": apk_path.name,
        "sha256": str(meta.get("sha256", "")).lower(),
        "sizeBytes": int(meta.get("sizeBytes", apk_path.stat().st_size)),
        "changelog": str(meta.get("changelog", "")),
        "downloadPath": "/api/apk/latest",
    }
    return result, apk_path, None


def detect_local_ips() -> list[str]:
    ips: list[str] = []
    try:
        # Pick primary outbound IP without actually transmitting
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            primary = s.getsockname()[0]
            if primary and not primary.startswith("127."):
                ips.append(primary)
    except OSError:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


def create_app(
    config: ConfigStore,
    releases_dir: Path,
    clipboard_fn: Callable[[bytes], bool],
    notify_fn: Callable[[str, str], None] | None = None,
    on_received_fn: Callable[[dict[str, Any]], None] | None = None,
    on_shutdown_fn: Callable[[], None] | None = None,
) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    releases_dir = Path(releases_dir)

    seen_ids: OrderedDict[str, dict[str, Any]] = OrderedDict()
    seen_lock = threading.Lock()
    hostname = socket.gethostname()

    def require_token(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            token = request.headers.get("X-SnapLink-Token", "").strip()
            if not config.is_valid_token(token):
                return jsonify({"ok": False, "error": "unauthorized"}), 401
            return fn(*args, **kwargs)

        return wrapper

    @app.get("/api/health")
    def health():
        release, _, _ = read_latest_release(releases_dir)
        return jsonify(
            {
                "service": "snaplink",
                "serverId": config.server_id,
                "name": hostname,
                "serverVersion": SERVER_VERSION,
                "port": config.port,
                "latestApkVersionCode": release["versionCode"] if release else 0,
                "latestApkVersionName": release["versionName"] if release else None,
            }
        )

    @app.post("/api/pair")
    def pair():
        payload = request.get_json(silent=True) or {}
        code = str(payload.get("pairCode", "")).strip()
        device_name = str(payload.get("deviceName", "Android")).strip()
        if not code or not secrets.compare_digest(code, config.pair_code):
            return jsonify({"ok": False, "error": "invalid_pair_code"}), 403
        token = config.issue_token(device_name)
        if notify_fn:
            notify_fn("SnapLink", f"Đã ghép đôi với {device_name or 'Android'}")
        return jsonify(
            {
                "ok": True,
                "token": token,
                "serverId": config.server_id,
                "serverName": hostname,
                "port": config.port,
            }
        )

    @app.get("/api/ping")
    @require_token
    def ping():
        release, _, _ = read_latest_release(releases_dir)
        return jsonify(
            {
                "ok": True,
                "serverId": config.server_id,
                "name": hostname,
                "serverVersion": SERVER_VERSION,
                "autoCopy": config.auto_copy,
                "autoSave": config.auto_save,
                "latestApkVersionCode": release["versionCode"] if release else 0,
                "latestApkVersionName": release["versionName"] if release else None,
            }
        )

    @app.post("/api/upload")
    @require_token
    def upload():
        file_id = request.headers.get("X-File-Id", "").strip()
        if file_id:
            with seen_lock:
                if file_id in seen_ids:
                    cached = dict(seen_ids[file_id])
                    cached["duplicate"] = True
                    return jsonify(cached)

        upload_file = request.files.get("file")
        if upload_file is None:
            return jsonify({"ok": False, "error": "missing_file"}), 400

        raw = upload_file.read()
        if not raw:
            return jsonify({"ok": False, "error": "empty_file"}), 400

        try:
            with Image.open(io.BytesIO(raw)) as img:
                fmt = (img.format or "").upper()
                img.verify()
        except Exception:
            return jsonify({"ok": False, "error": "invalid_image"}), 400

        ext = ALLOWED_FORMAT_EXT.get(fmt, ".png")
        saved_path_str: str | None = None
        if config.auto_save:
            save_dir = config.save_dir
            save_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
            safe_name = f"shot_{stamp}_{secrets.token_hex(2)}{ext}"
            target = (save_dir / safe_name).resolve()
            if target.parent != save_dir.resolve():
                return jsonify({"ok": False, "error": "invalid_path"}), 400
            target.write_bytes(raw)
            saved_path_str = str(target)

        copied = False
        if config.auto_copy:
            copied = bool(clipboard_fn(raw))

        result = {
            "ok": True,
            "duplicate": False,
            "copied": copied,
            "savedPath": saved_path_str,
            "sizeBytes": len(raw),
            "format": fmt or "PNG",
        }

        if file_id:
            with seen_lock:
                seen_ids[file_id] = result
                while len(seen_ids) > 500:
                    seen_ids.popitem(last=False)

        if notify_fn:
            action = "Đã copy Ctrl+V" if copied else "Đã nhận ảnh"
            notify_fn("SnapLink", f"{action} ({len(raw) // 1024} KB)")

        if on_received_fn:
            on_received_fn(
                {
                    "time": time.time(),
                    "sizeBytes": len(raw),
                    "copied": copied,
                    "savedPath": saved_path_str,
                }
            )
        return jsonify(result)

    @app.get("/api/version")
    @require_token
    def version():
        release, _, err = read_latest_release(releases_dir)
        if err == "traversal":
            return jsonify({"ok": False, "error": "invalid_manifest"}), 400
        if release is None:
            return jsonify({"ok": False, "error": "no_release"}), 404
        return jsonify({"ok": True, **release})

    @app.get("/api/apk/latest")
    @require_token
    def apk_latest():
        release, apk_path, err = read_latest_release(releases_dir)
        if err == "traversal":
            return jsonify({"ok": False, "error": "invalid_manifest"}), 400
        if release is None or apk_path is None:
            return jsonify({"ok": False, "error": "no_release"}), 404
        return send_file(
            apk_path,
            mimetype="application/vnd.android.package-archive",
            as_attachment=True,
            download_name=apk_path.name,
        )

    @app.post("/api/shutdown")
    @require_token
    def shutdown():
        if notify_fn:
            notify_fn("SnapLink", "Đã nhận lệnh tắt từ điện thoại")
        if on_shutdown_fn:
            threading.Timer(0.3, on_shutdown_fn).start()
        return jsonify({"ok": True, "shuttingDown": on_shutdown_fn is not None})

    return app


class UdpDiscoveryServer:
    """Responds to LAN UDP discovery broadcasts from the SnapLink Android app."""

    def __init__(self, config: ConfigStore, releases_dir: Path):
        self.config = config
        self.releases_dir = Path(releases_dir)
        self._stop_event = threading.Event()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._serve, daemon=True, name="SnapLinkDiscovery"
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass

    def _serve(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(1.0)
        self._sock = sock
        try:
            sock.bind(("0.0.0.0", self.config.udp_port))
        except OSError:
            return

        hostname = socket.gethostname()
        while not self._stop_event.is_set():
            try:
                data, addr = sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break
            if data.strip() != DISCOVERY_REQUEST:
                continue
            release, _, _ = read_latest_release(self.releases_dir)
            reply = json.dumps(
                {
                    "service": "snaplink",
                    "serverId": self.config.server_id,
                    "name": hostname,
                    "port": self.config.port,
                    "versionCode": release["versionCode"] if release else 0,
                    "versionName": release["versionName"] if release else None,
                }
            ).encode("utf-8")
            try:
                sock.sendto(reply, addr)
            except OSError:
                pass
