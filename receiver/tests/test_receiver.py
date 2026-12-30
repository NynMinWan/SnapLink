import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from clipboard_win import image_bytes_to_dib_and_png
from config import ConfigStore
from server import OutboxStore, create_app


def make_png_bytes(color=(30, 144, 255), size=(32, 32), mode="RGB") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, format="PNG")
    return buf.getvalue()


class TestReceiverServer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config_path = self.root / "config.json"
        self.save_dir = self.root / "received"
        self.releases_dir = self.root / "releases"
        self.releases_dir.mkdir()
        self.config = ConfigStore(self.config_path, default_save_dir=self.save_dir)
        self.copied = []
        self.copied_texts = []
        self.notifications = []
        self.shutdown_called = False
        self.outbox = OutboxStore()
        self.app = create_app(
            config=self.config,
            releases_dir=self.releases_dir,
            clipboard_fn=lambda data: (self.copied.append(data), True)[1],
            notify_fn=lambda title, msg: self.notifications.append((title, msg)),
            on_shutdown_fn=lambda: setattr(self, "shutdown_called", True),
            outbox=self.outbox,
            clipboard_text_fn=lambda txt: (self.copied_texts.append(txt), True)[1],
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def _pair(self, device_name="Samsung S24") -> str:
        res = self.client.post(
            "/api/pair",
            json={"pairCode": self.config.pair_code, "deviceName": device_name},
        )
        self.assertEqual(res.status_code, 200)
        token = res.get_json()["token"]
        self.assertTrue(len(token) >= 32)
        return token

    def test_health_is_public_and_hides_secrets(self):
        res = self.client.get("/api/health")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["service"], "snaplink")
        self.assertNotIn("pair_code", data)
        self.assertNotIn("tokens", data)

    def test_protected_endpoints_require_valid_token(self):
        for method, path in [
            ("GET", "/api/ping"),
            ("POST", "/api/upload"),
            ("GET", "/api/version"),
            ("GET", "/api/apk/latest"),
        ]:
            res = self.client.open(path, method=method)
            self.assertEqual(res.status_code, 401, f"{method} {path} should be 401")

            res2 = self.client.open(
                path, method=method, headers={"X-SnapLink-Token": "bad-token"}
            )
            self.assertEqual(res2.status_code, 401, f"{method} {path} bad token should be 401")

    def test_pair_rejects_wrong_code(self):
        res = self.client.post(
            "/api/pair", json={"pairCode": "000000" if self.config.pair_code != "000000" else "111111"}
        )
        self.assertEqual(res.status_code, 403)

    def test_upload_preserves_bytes_copies_and_saves(self):
        token = self._pair()
        self.notifications.clear()
        png = make_png_bytes((255, 80, 120))
        res = self.client.post(
            "/api/upload",
            data={"file": (io.BytesIO(png), "../../evil.png")},
            headers={"X-SnapLink-Token": token, "X-File-Id": "media-101"},
            content_type="multipart/form-data",
        )
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["copied"])
        self.assertEqual(len(self.copied), 1)
        self.assertEqual(self.copied[0], png)

        saved_path = Path(body["savedPath"])
        self.assertEqual(saved_path.parent.resolve(), self.save_dir.resolve())
        self.assertEqual(saved_path.read_bytes(), png)
        self.assertNotIn("..", saved_path.name)
        self.assertEqual(len(self.notifications), 1)

    def test_upload_deduplicates_same_file_id(self):
        token = self._pair()
        png = make_png_bytes()
        for _ in range(2):
            res = self.client.post(
                "/api/upload",
                data={"file": (io.BytesIO(png), "shot.png")},
                headers={"X-SnapLink-Token": token, "X-File-Id": "dup-1"},
                content_type="multipart/form-data",
            )
            self.assertEqual(res.status_code, 200)
        self.assertEqual(len(self.copied), 1)
        self.assertEqual(len(list(self.save_dir.iterdir())), 1)

    def test_upload_rejects_non_image(self):
        token = self._pair()
        res = self.client.post(
            "/api/upload",
            data={"file": (io.BytesIO(b"not an image"), "fake.png")},
            headers={"X-SnapLink-Token": token},
            content_type="multipart/form-data",
        )
        self.assertEqual(res.status_code, 400)
        self.assertEqual(len(self.copied), 0)

    def test_upload_respects_auto_copy_and_auto_save_flags(self):
        token = self._pair()
        self.config.set_flag("auto_copy", False)
        self.config.set_flag("auto_save", False)
        png = make_png_bytes()
        res = self.client.post(
            "/api/upload",
            data={"file": (io.BytesIO(png), "shot.png")},
            headers={"X-SnapLink-Token": token, "X-File-Id": "flags-1"},
            content_type="multipart/form-data",
        )
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertFalse(body["copied"])
        self.assertIsNone(body["savedPath"])
        self.assertEqual(len(self.copied), 0)
        self.assertFalse(self.save_dir.exists() and any(self.save_dir.iterdir()))

    def test_version_and_apk_download_missing(self):
        token = self._pair()
        res = self.client.get("/api/version", headers={"X-SnapLink-Token": token})
        self.assertEqual(res.status_code, 404)
        res_apk = self.client.get("/api/apk/latest", headers={"X-SnapLink-Token": token})
        self.assertEqual(res_apk.status_code, 404)

    def test_version_and_apk_download_and_traversal_guard(self):
        token = self._pair()
        apk_bytes = b"PK\x03\x04fake-apk-payload"
        apk_file = self.releases_dir / "snaplink-v1.2.0.apk"
        apk_file.write_bytes(apk_bytes)
        sha = hashlib.sha256(apk_bytes).hexdigest()
        (self.releases_dir / "latest.json").write_text(
            json.dumps(
                {
                    "versionCode": 2,
                    "versionName": "1.2.0",
                    "fileName": "snaplink-v1.2.0.apk",
                    "sha256": sha,
                    "sizeBytes": len(apk_bytes),
                    "changelog": "Fix bugs",
                }
            ),
            encoding="utf-8",
        )
        res = self.client.get("/api/version", headers={"X-SnapLink-Token": token})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["versionCode"], 2)
        self.assertEqual(res.get_json()["sha256"], sha)

        res_apk = self.client.get("/api/apk/latest", headers={"X-SnapLink-Token": token})
        self.assertEqual(res_apk.status_code, 200)
        self.assertEqual(res_apk.data, apk_bytes)

        # Path traversal attempt in latest.json must be rejected
        (self.releases_dir / "latest.json").write_text(
            json.dumps({"versionCode": 3, "versionName": "1.3.0", "fileName": "../secret.txt"}),
            encoding="utf-8",
        )
        res_bad = self.client.get("/api/apk/latest", headers={"X-SnapLink-Token": token})
        self.assertEqual(res_bad.status_code, 400)

    def test_dib_and_png_conversion_handles_rgba(self):
        rgba = make_png_bytes((10, 20, 30, 128), size=(16, 16), mode="RGBA")
        dib, png_out = image_bytes_to_dib_and_png(rgba)
        self.assertGreater(len(dib), 40)
        self.assertTrue(png_out.startswith(b"\x89PNG"))

    def test_shutdown_requires_auth_and_triggers_callback(self):
        import time

        unauth = self.client.post("/api/shutdown")
        self.assertEqual(unauth.status_code, 401)
        self.assertFalse(self.shutdown_called)

        token = self._pair()
        res = self.client.post("/api/shutdown", headers={"X-SnapLink-Token": token})
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.get_json()["shuttingDown"])
        time.sleep(0.45)
        self.assertTrue(self.shutdown_called)

    def test_server_id_is_stable_and_exposed_for_silent_reconnect(self):
        pair_res = self.client.post(
            "/api/pair",
            json={"pairCode": self.config.pair_code, "deviceName": "Galaxy A35"},
        ).get_json()
        sid = pair_res["serverId"]
        self.assertTrue(len(sid) >= 16)
        health = self.client.get("/api/health").get_json()
        ping = self.client.get(
            "/api/ping", headers={"X-SnapLink-Token": pair_res["token"]}
        ).get_json()
        self.assertEqual(health["serverId"], sid)
        self.assertEqual(ping["serverId"], sid)
        # Reloading config preserves both server_id and saved token
        reloaded = ConfigStore(self.config_path, default_save_dir=self.save_dir)
        self.assertEqual(reloaded.server_id, sid)
        self.assertTrue(reloaded.is_valid_token(pair_res["token"]))

    def test_outbox_reverse_direction_and_ping_pong_guard(self):
        self.assertEqual(self.client.get("/api/outbox").status_code, 401)
        token_a = self._pair("Phone A")
        token_b = self._pair("Phone B")

        png = make_png_bytes((255, 200, 50))
        meta = self.outbox.enqueue(png, "laptop_shot.png")

        # Both paired devices see pending item independently
        list_a = self.client.get("/api/outbox", headers={"X-SnapLink-Token": token_a}).get_json()
        self.assertEqual(len(list_a["items"]), 1)
        self.assertEqual(list_a["items"][0]["id"], meta["id"])

        dl = self.client.get(
            f"/api/outbox/{meta['id']}", headers={"X-SnapLink-Token": token_a}
        )
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(dl.data, png)
        dl.close()

        self.assertEqual(
            self.client.post(
                f"/api/outbox/{meta['id']}/ack", headers={"X-SnapLink-Token": token_a}
            ).status_code,
            200,
        )
        # Acked for Phone A, still pending for Phone B
        self.assertEqual(
            len(self.client.get("/api/outbox", headers={"X-SnapLink-Token": token_a}).get_json()["items"]),
            0,
        )
        self.assertEqual(
            len(self.client.get("/api/outbox", headers={"X-SnapLink-Token": token_b}).get_json()["items"]),
            1,
        )

        # Phone upload marks hash ignored so laptop watcher won't bounce it back
        phone_png = make_png_bytes((10, 90, 200))
        self.client.post(
            "/api/upload",
            data={"file": (io.BytesIO(phone_png), "from_phone.png")},
            headers={"X-SnapLink-Token": token_a, "X-File-Id": "echo-1"},
            content_type="multipart/form-data",
        )
        self.assertTrue(self.outbox.is_ignored_hash(phone_png))

    def test_change_save_dir_persists_and_routes_uploads(self):
        custom_dir = self.root / "my_custom_shots"
        saved = self.config.set_save_dir(custom_dir)
        self.assertEqual(saved, custom_dir.resolve())
        self.assertTrue(custom_dir.is_dir())

        reloaded = ConfigStore(self.config_path, default_save_dir=self.save_dir)
        self.assertEqual(reloaded.save_dir.resolve(), custom_dir.resolve())

        token = self._pair()
        png = make_png_bytes((40, 200, 120))
        res = self.client.post(
            "/api/upload",
            data={"file": (io.BytesIO(png), "custom.png")},
            headers={"X-SnapLink-Token": token, "X-File-Id": "dir-1"},
            content_type="multipart/form-data",
        )
        self.assertEqual(res.status_code, 200)
        saved_path = Path(res.get_json()["savedPath"])
        self.assertEqual(saved_path.parent.resolve(), custom_dir.resolve())

    def test_upload_text_copies_unicode_and_validates(self):
        self.assertEqual(
            self.client.post("/api/upload-text", json={"text": "hi"}).status_code, 401
        )
        token = self._pair()
        self.assertEqual(
            self.client.post(
                "/api/upload-text", json={"text": "   "}, headers={"X-SnapLink-Token": token}
            ).status_code,
            400,
        )
        msg = "Chào anh, đây là tin nhắn thử nghiệm tiếng Việt! 🎉"
        res = self.client.post(
            "/api/upload-text",
            json={"text": msg},
            headers={"X-SnapLink-Token": token},
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.get_json()["copied"])
        self.assertEqual(self.copied_texts, [msg])


if __name__ == "__main__":
    unittest.main()
