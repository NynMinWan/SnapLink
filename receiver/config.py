from __future__ import annotations

import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

DEFAULT_PORT = 48731
DEFAULT_UDP_PORT = 48732
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SAVE_DIR = PROJECT_ROOT / "received"
DEFAULT_RELEASES_DIR = PROJECT_ROOT / "releases"


def generate_pair_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


class ConfigStore:
    def __init__(self, path: Path, default_save_dir: Path | None = None):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._default_save_dir = Path(default_save_dir) if default_save_dir else DEFAULT_SAVE_DIR
        self._data: dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        self._data = raw
                except (OSError, json.JSONDecodeError):
                    self._data = {}

            changed = False
            defaults: dict[str, Any] = {
                "server_id": secrets.token_hex(12),
                "port": DEFAULT_PORT,
                "udp_port": DEFAULT_UDP_PORT,
                "pair_code": generate_pair_code(),
                "tokens": [],
                "auto_copy": True,
                "auto_save": True,
                "auto_send_clipboard": True,
                "save_dir": str(self._default_save_dir),
            }
            for key, value in defaults.items():
                if key not in self._data:
                    self._data[key] = value
                    changed = True

            if not isinstance(self._data.get("tokens"), list):
                self._data["tokens"] = []
                changed = True

            if changed or not self.path.exists():
                self.save()

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self._data, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp, self.path)

    @property
    def server_id(self) -> str:
        with self._lock:
            return str(self._data["server_id"])

    @property
    def port(self) -> int:
        with self._lock:
            return int(self._data.get("port", DEFAULT_PORT))

    @property
    def udp_port(self) -> int:
        with self._lock:
            return int(self._data.get("udp_port", DEFAULT_UDP_PORT))

    @property
    def pair_code(self) -> str:
        with self._lock:
            return str(self._data["pair_code"])

    @property
    def auto_copy(self) -> bool:
        with self._lock:
            return bool(self._data.get("auto_copy", True))

    @property
    def auto_save(self) -> bool:
        with self._lock:
            return bool(self._data.get("auto_save", True))

    @property
    def auto_send_clipboard(self) -> bool:
        with self._lock:
            return bool(self._data.get("auto_send_clipboard", True))

    @property
    def save_dir(self) -> Path:
        with self._lock:
            return Path(self._data.get("save_dir", str(self._default_save_dir)))

    @property
    def devices(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {"deviceName": t.get("deviceName", "Android"), "pairedAt": t.get("pairedAt", 0)}
                for t in self._data.get("tokens", [])
            ]

    def set_flag(self, key: str, value: bool) -> None:
        if key not in ("auto_copy", "auto_save", "auto_send_clipboard"):
            raise ValueError(f"Unsupported flag: {key}")
        with self._lock:
            self._data[key] = bool(value)
            self.save()

    def set_save_dir(self, path: str | Path) -> Path:
        target = Path(path).expanduser().resolve()
        target.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._data["save_dir"] = str(target)
            self.save()
        return target

    def regenerate_pair_code(self) -> str:
        with self._lock:
            code = generate_pair_code()
            self._data["pair_code"] = code
            self.save()
            return code

    def revoke_all_tokens(self) -> None:
        with self._lock:
            self._data["tokens"] = []
            self.save()

    def issue_token(self, device_name: str) -> str:
        clean_name = (device_name or "Android").strip()[:64] or "Android"
        token = secrets.token_hex(32)
        with self._lock:
            tokens = self._data.setdefault("tokens", [])
            tokens.append(
                {
                    "token": token,
                    "deviceName": clean_name,
                    "pairedAt": int(time.time()),
                }
            )
            # Keep last 20 paired devices to avoid unbounded growth
            if len(tokens) > 20:
                self._data["tokens"] = tokens[-20:]
            self.save()
        return token

    def is_valid_token(self, token: str | None) -> bool:
        if not token:
            return False
        with self._lock:
            for item in self._data.get("tokens", []):
                stored = item.get("token", "")
                if stored and secrets.compare_digest(stored, token):
                    return True
        return False
