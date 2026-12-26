from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox
from typing import Any

import pystray
from werkzeug.serving import make_server

from autostart import is_autostart_enabled, set_autostart
from clipboard_win import copy_image_to_clipboard
from config import ConfigStore, DEFAULT_RELEASES_DIR
from icon_gen import create_tray_image
from server import UdpDiscoveryServer, create_app, detect_local_ips, read_latest_release

RECEIVER_DIR = Path(__file__).resolve().parent
CONFIG_PATH = RECEIVER_DIR / "config.json"
SCRIPT_PATH = Path(__file__).resolve()
LOG_PATH = RECEIVER_DIR / "receiver.log"
MUTEX_NAME = "Global\\SnapLinkReceiverSingleInstanceMutex"


def acquire_single_instance_mutex() -> int | None:
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return None
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return None
    return int(handle)


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.startfile(str(path))


class SnapLinkTrayApp:
    def __init__(self, show_on_start: bool = False):
        self.config = ConfigStore(CONFIG_PATH)
        self.releases_dir = DEFAULT_RELEASES_DIR
        self.releases_dir.mkdir(parents=True, exist_ok=True)
        self.config.save_dir.mkdir(parents=True, exist_ok=True)

        self.received_count = 0
        self.last_received: str = "Chưa có ảnh nào"
        self._state_lock = threading.Lock()
        self._window_open = threading.Event()
        self._show_on_start = show_on_start
        self._icon: pystray.Icon | None = None
        self._http_server = None
        self._discovery = UdpDiscoveryServer(self.config, self.releases_dir)

        self.flask_app = create_app(
            config=self.config,
            releases_dir=self.releases_dir,
            clipboard_fn=self._copy_clipboard,
            notify_fn=self.notify,
            on_received_fn=self._on_received,
        )

    def _copy_clipboard(self, data: bytes) -> bool:
        ok = copy_image_to_clipboard(data)
        if not ok:
            logging.warning("Failed to copy image to Windows clipboard")
        return ok

    def _on_received(self, info: dict[str, Any]) -> None:
        with self._state_lock:
            self.received_count += 1
            stamp = datetime.fromtimestamp(info["time"]).strftime("%H:%M:%S")
            kb = info["sizeBytes"] // 1024
            copied_txt = "Ctrl+V sẵn sàng" if info["copied"] else "không copy"
            self.last_received = f"{stamp} — {kb} KB ({copied_txt})"

    def notify(self, title: str, message: str) -> None:
        icon = self._icon
        if icon is not None:
            try:
                icon.notify(message, title)
            except Exception:
                pass

    def _toggle_auto_copy(self, icon, item) -> None:
        self.config.set_flag("auto_copy", not self.config.auto_copy)
        icon.update_menu()

    def _toggle_auto_save(self, icon, item) -> None:
        self.config.set_flag("auto_save", not self.config.auto_save)
        icon.update_menu()

    def _toggle_autostart(self, icon, item) -> None:
        target = not is_autostart_enabled()
        try:
            set_autostart(target, SCRIPT_PATH)
        except OSError as exc:
            logging.exception("Cannot toggle autostart: %s", exc)
            self.notify("SnapLink", f"Không đổi được tự khởi động: {exc}")
        icon.update_menu()

    def _build_menu(self) -> pystray.Menu:
        return pystray.Menu(
            pystray.MenuItem(
                "Trạng thái & Mã ghép đôi",
                lambda icon, item: self.show_status_window(),
                default=True,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Tự copy Clipboard (Ctrl+V)",
                self._toggle_auto_copy,
                checked=lambda item: self.config.auto_copy,
            ),
            pystray.MenuItem(
                "Tự lưu bản sao",
                self._toggle_auto_save,
                checked=lambda item: self.config.auto_save,
            ),
            pystray.MenuItem(
                "Khởi động cùng Windows",
                self._toggle_autostart,
                checked=lambda item: is_autostart_enabled(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Mở thư mục ảnh đã nhận",
                lambda icon, item: open_folder(self.config.save_dir),
            ),
            pystray.MenuItem(
                "Mở thư mục APK (releases)",
                lambda icon, item: open_folder(self.releases_dir),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Thoát", lambda icon, item: self.stop()),
        )

    def show_status_window(self) -> None:
        if self._window_open.is_set():
            return
        self._window_open.set()
        t = threading.Thread(target=self._run_status_tk, daemon=True, name="SnapLinkStatusUI")
        t.start()

    def _run_status_tk(self) -> None:
        try:
            root = tk.Tk()
            root.title("SnapLink Receiver")
            root.geometry("460x470")
            root.resizable(False, False)
            root.configure(bg="#0f172a")

            fg = "#f8fafc"
            muted = "#94a3b8"
            card = "#1e293b"
            accent = "#38bdf8"

            tk.Label(
                root,
                text="SnapLink Receiver",
                font=("Segoe UI", 16, "bold"),
                bg="#0f172a",
                fg=fg,
            ).pack(anchor="w", padx=20, pady=(16, 2))
            tk.Label(
                root,
                text="Đang lắng nghe ảnh chụp màn hình từ điện thoại qua Wi-Fi",
                font=("Segoe UI", 9),
                bg="#0f172a",
                fg=muted,
            ).pack(anchor="w", padx=20, pady=(0, 12))

            # Address + Pair Code Card
            info_card = tk.Frame(root, bg=card, padx=16, pady=12)
            info_card.pack(fill="x", padx=20, pady=6)

            ips = detect_local_ips() or ["127.0.0.1"]
            ip_text = "\n".join(f"http://{ip}:{self.config.port}" for ip in ips)
            tk.Label(info_card, text="Địa chỉ laptop:", font=("Segoe UI", 9), bg=card, fg=muted).pack(
                anchor="w"
            )
            tk.Label(
                info_card, text=ip_text, font=("Consolas", 11, "bold"), bg=card, fg=accent, justify="left"
            ).pack(anchor="w", pady=(2, 8))

            code_row = tk.Frame(info_card, bg=card)
            code_row.pack(fill="x")
            tk.Label(code_row, text="Mã ghép đôi 6 số:", font=("Segoe UI", 9), bg=card, fg=muted).pack(
                side="left"
            )
            code_var = tk.StringVar(value=self.config.pair_code)

            def regen():
                new_code = self.config.regenerate_pair_code()
                code_var.set(new_code)

            tk.Button(
                code_row,
                text="Đổi mã",
                command=regen,
                font=("Segoe UI", 8),
                bg="#334155",
                fg=fg,
                relief="flat",
                padx=8,
                pady=2,
            ).pack(side="right")

            tk.Label(
                info_card,
                textvariable=code_var,
                font=("Consolas", 22, "bold"),
                bg=card,
                fg="#fbbf24",
            ).pack(anchor="w", pady=(2, 4))

            # Copy primary IP button
            def copy_ip():
                primary = f"{ips[0]}:{self.config.port}"
                root.clipboard_clear()
                root.clipboard_append(primary)
                btn_copy.config(text="Đã copy địa chỉ!")
                root.after(1500, lambda: btn_copy.config(text="Copy IP:Port"))

            btn_copy = tk.Button(
                info_card,
                text="Copy IP:Port",
                command=copy_ip,
                font=("Segoe UI", 9),
                bg="#0284c7",
                fg="white",
                relief="flat",
                padx=10,
                pady=4,
            )
            btn_copy.pack(anchor="w", pady=(4, 0))

            # Toggles Card
            toggle_card = tk.Frame(root, bg=card, padx=16, pady=10)
            toggle_card.pack(fill="x", padx=20, pady=6)

            auto_copy_var = tk.BooleanVar(value=self.config.auto_copy)
            auto_save_var = tk.BooleanVar(value=self.config.auto_save)
            autostart_var = tk.BooleanVar(value=is_autostart_enabled())

            def on_toggle_copy():
                self.config.set_flag("auto_copy", auto_copy_var.get())
                if self._icon:
                    self._icon.update_menu()

            def on_toggle_save():
                self.config.set_flag("auto_save", auto_save_var.get())
                if self._icon:
                    self._icon.update_menu()

            def on_toggle_boot():
                try:
                    set_autostart(autostart_var.get(), SCRIPT_PATH)
                except OSError as exc:
                    autostart_var.set(is_autostart_enabled())
                    messagebox.showerror("SnapLink", str(exc))
                if self._icon:
                    self._icon.update_menu()

            for text, var, cmd in [
                ("Tự copy ảnh vào Clipboard (Ctrl+V)", auto_copy_var, on_toggle_copy),
                (f"Tự lưu bản sao ({self.config.save_dir})", auto_save_var, on_toggle_save),
                ("Khởi động cùng Windows (chạy ẩn)", autostart_var, on_toggle_boot),
            ]:
                tk.Checkbutton(
                    toggle_card,
                    text=text,
                    variable=var,
                    command=cmd,
                    bg=card,
                    fg=fg,
                    selectcolor="#0f172a",
                    activebackground=card,
                    activeforeground=fg,
                    font=("Segoe UI", 9),
                ).pack(anchor="w", pady=2)

            # Status Card
            status_card = tk.Frame(root, bg=card, padx=16, pady=10)
            status_card.pack(fill="x", padx=20, pady=6)

            stats_var = tk.StringVar()
            apk_var = tk.StringVar()
            devices_var = tk.StringVar()

            tk.Label(status_card, textvariable=stats_var, font=("Segoe UI", 9), bg=card, fg=fg, justify="left").pack(
                anchor="w"
            )
            tk.Label(status_card, textvariable=devices_var, font=("Segoe UI", 9), bg=card, fg=muted, justify="left").pack(
                anchor="w", pady=(2, 0)
            )
            tk.Label(status_card, textvariable=apk_var, font=("Segoe UI", 9), bg=card, fg="#34d399", justify="left").pack(
                anchor="w", pady=(2, 0)
            )

            def refresh():
                with self._state_lock:
                    cnt = self.received_count
                    last = self.last_received
                stats_var.set(f"Ảnh đã nhận phiên này: {cnt}  |  Gần nhất: {last}")
                devs = self.config.devices
                devices_var.set(
                    f"Thiết bị đã ghép: {len(devs)}"
                    + (f" ({', '.join(d['deviceName'] for d in devs[-2:])})" if devs else "")
                )
                release, _, _ = read_latest_release(self.releases_dir)
                if release:
                    apk_var.set(f"Bản APK phát hành (OTA): v{release['versionName']} (code {release['versionCode']})")
                else:
                    apk_var.set("Bản APK phát hành (OTA): chưa có file trong releases\\")
                root.after(1500, refresh)

            refresh()

            # Actions Row
            btn_row = tk.Frame(root, bg="#0f172a")
            btn_row.pack(fill="x", padx=20, pady=12)

            tk.Button(
                btn_row,
                text="Mở thư mục ảnh",
                command=lambda: open_folder(self.config.save_dir),
                bg="#334155",
                fg=fg,
                relief="flat",
                padx=12,
                pady=6,
                font=("Segoe UI", 9),
            ).pack(side="left")

            def revoke_devices():
                if messagebox.askyesno("Thu hồi thiết bị", "Xóa tất cả thiết bị đã ghép đôi?"):
                    self.config.revoke_all_tokens()

            tk.Button(
                btn_row,
                text="Xóa thiết bị cũ",
                command=revoke_devices,
                bg="#7f1d1d",
                fg=fg,
                relief="flat",
                padx=10,
                pady=6,
                font=("Segoe UI", 9),
            ).pack(side="left", padx=8)

            tk.Button(
                btn_row,
                text="Ẩn xuống khay",
                command=root.destroy,
                bg="#0284c7",
                fg="white",
                relief="flat",
                padx=12,
                pady=6,
                font=("Segoe UI", 9),
            ).pack(side="right")

            root.mainloop()
        except Exception as exc:
            logging.exception("Status window error: %s", exc)
        finally:
            self._window_open.clear()

    def _start_servers(self) -> None:
        self._discovery.start()
        self._http_server = make_server("0.0.0.0", self.config.port, self.flask_app, threaded=True)
        t = threading.Thread(
            target=self._http_server.serve_forever, daemon=True, name="SnapLinkHTTP"
        )
        t.start()

    def run(self) -> None:
        self._start_servers()
        self._icon = pystray.Icon(
            "SnapLinkReceiver",
            create_tray_image(64),
            f"SnapLink Receiver (:{self.config.port})",
            menu=self._build_menu(),
        )
        if self._show_on_start:
            threading.Timer(0.6, self.show_status_window).start()
        else:
            threading.Timer(
                0.8,
                lambda: self.notify(
                    "SnapLink đang chạy nền",
                    f"Cổng {self.config.port} — Bấm đúp icon để xem mã ghép đôi",
                ),
            ).start()
        self._icon.run()

    def stop(self) -> None:
        self._discovery.stop()
        if self._http_server is not None:
            try:
                self._http_server.shutdown()
            except Exception:
                pass
        if self._icon is not None:
            self._icon.stop()


def main() -> None:
    logging.basicConfig(
        filename=str(LOG_PATH),
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    mutex = acquire_single_instance_mutex()
    if mutex is None:
        logging.info("SnapLinkReceiver already running; exiting duplicate instance.")
        return

    show_ui = "--show" in sys.argv
    app = SnapLinkTrayApp(show_on_start=show_ui)
    try:
        app.run()
    finally:
        ctypes.windll.kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    main()
