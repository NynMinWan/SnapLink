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
from tkinter import filedialog, messagebox
from typing import Any

import pystray
from PIL import Image, ImageTk
from werkzeug.serving import make_server

from autostart import is_autostart_enabled, set_autostart
from clipboard_win import (
    copy_image_to_clipboard,
    copy_text_to_clipboard,
    get_clipboard_sequence_number,
    image_bytes_to_dib_and_png,
    read_image_from_clipboard,
)
from config import ConfigStore, DEFAULT_RELEASES_DIR
from icon_gen import (
    create_circular_avatar,
    create_halo_ring_image,
    create_pill_image,
    create_tray_image,
    save_ico,
)
from server import (
    SERVER_VERSION,
    OutboxStore,
    UdpDiscoveryServer,
    create_app,
    detect_local_ips,
    read_latest_release,
)

RECEIVER_DIR = Path(__file__).resolve().parent
CONFIG_PATH = RECEIVER_DIR / "config.json"
SCRIPT_PATH = Path(__file__).resolve()
ICON_PATH = RECEIVER_DIR / "snaplink.ico"
LOG_PATH = RECEIVER_DIR / "receiver.log"
MUTEX_NAME = "Local\\SnapLinkReceiverSingleInstanceMutex"
APP_USER_MODEL_ID = "com.snaplink.receiver"


def acquire_single_instance_mutex() -> int | None:
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_bool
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
        self.sent_to_phone_count = 0
        self.last_received: str = "Chưa có ảnh nào"
        self.text_history: list[dict[str, Any]] = []
        self._state_lock = threading.Lock()
        self._window_open = threading.Event()
        self._stop_event = threading.Event()
        self._show_on_start = show_on_start
        self._icon: pystray.Icon | None = None
        self._http_server = None
        self._discovery = UdpDiscoveryServer(self.config, self.releases_dir)
        self.outbox = OutboxStore()
        self._last_sent_clip_sha: str = ""
        self._last_clip_seq: int = get_clipboard_sequence_number()

        self.flask_app = create_app(
            config=self.config,
            releases_dir=self.releases_dir,
            clipboard_fn=self._copy_clipboard,
            notify_fn=self.notify,
            on_received_fn=self._on_received,
            on_shutdown_fn=self.stop,
            outbox=self.outbox,
            clipboard_text_fn=self._copy_text_clipboard,
        )

    def _copy_text_clipboard(self, text: str) -> bool:
        cleaned = text.strip()
        if cleaned:
            with self._state_lock:
                self.text_history = [x for x in self.text_history if x["text"] != cleaned]
                self.text_history.insert(
                    0, {"text": cleaned, "time": datetime.now().strftime("%H:%M:%S")}
                )
                self.text_history = self.text_history[:25]
        ok = copy_text_to_clipboard(text)
        if ok:
            self._last_clip_seq = get_clipboard_sequence_number()
        else:
            logging.warning("Failed to copy text to Windows clipboard")
        return ok

    def _open_text_history_window(self, parent: tk.Tk) -> None:
        win = tk.Toplevel(parent)
        win.title("Lịch sử chữ đã nhận")
        win.configure(bg="#0b1220")
        win.geometry("460x420")
        win.transient(parent)
        self._apply_dark_titlebar(win)

        tk.Label(
            win,
            text="Chọn chữ để copy lại (Ctrl+V)",
            font=("Segoe UI", 12, "bold"),
            bg="#0b1220",
            fg="#f8fafc",
        ).pack(anchor="w", padx=16, pady=(14, 8))

        listbox = tk.Listbox(
            win,
            bg="#162033",
            fg="#f8fafc",
            selectbackground="#0284c7",
            selectforeground="white",
            font=("Segoe UI", 9),
            relief="flat",
            highlightthickness=1,
            highlightbackground="#26354d",
            activestyle="none",
        )
        listbox.pack(fill="both", expand=True, padx=16, pady=(0, 10))

        with self._state_lock:
            snapshot = list(self.text_history)

        if not snapshot:
            listbox.insert(tk.END, "(Chưa có tin nhắn nào được gửi từ điện thoại)")
        else:
            for item in snapshot:
                preview = item["text"].replace("\r", " ").replace("\n", " ")
                if len(preview) > 70:
                    preview = preview[:70] + "…"
                listbox.insert(tk.END, f"[{item['time']}]  {preview}")

        status_var = tk.StringVar(value="")
        tk.Label(win, textvariable=status_var, bg="#0b1220", fg="#4ade80", font=("Segoe UI", 9)).pack(
            anchor="w", padx=16
        )

        def copy_selected(_evt=None):
            if not snapshot:
                return
            sel = listbox.curselection()
            if not sel:
                return
            chosen = snapshot[sel[0]]["text"]
            if copy_text_to_clipboard(chosen):
                self._last_clip_seq = get_clipboard_sequence_number()
                status_var.set("Đã copy vào Clipboard — bấm Ctrl+V dán luôn!")
            else:
                status_var.set("Copy thất bại, thử lại nhé.")

        listbox.bind("<Double-Button-1>", copy_selected)

        row = tk.Frame(win, bg="#0b1220")
        row.pack(fill="x", padx=16, pady=(6, 14))
        tk.Button(
            row,
            text="Copy dòng đã chọn",
            command=copy_selected,
            bg="#0284c7",
            fg="white",
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=5,
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left")

        def clear_hist():
            with self._state_lock:
                self.text_history.clear()
            snapshot.clear()
            listbox.delete(0, tk.END)
            listbox.insert(tk.END, "(Đã xóa lịch sử)")
            status_var.set("Đã xóa lịch sử chữ")

        tk.Button(
            row,
            text="Xóa lịch sử",
            command=clear_hist,
            bg="#3f1518",
            fg="#fca5a5",
            relief="flat",
            cursor="hand2",
            padx=10,
            pady=5,
            font=("Segoe UI", 9),
        ).pack(side="left", padx=8)
        tk.Button(
            row,
            text="Đóng",
            command=win.destroy,
            bg="#22314a",
            fg="#f8fafc",
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=5,
            font=("Segoe UI", 9),
        ).pack(side="right")

    def _copy_clipboard(self, data: bytes) -> bool:
        try:
            _, png_bytes = image_bytes_to_dib_and_png(data)
            self.outbox.mark_ignored_hash(png_bytes)
        except Exception:
            pass
        ok = copy_image_to_clipboard(data)
        if ok:
            self._last_clip_seq = get_clipboard_sequence_number()
        else:
            logging.warning("Failed to copy image to Windows clipboard")
        return ok

    def send_current_clipboard(self, manual: bool = False) -> bool:
        import hashlib

        img_bytes = read_image_from_clipboard()
        if not img_bytes:
            if manual:
                self.notify("SnapLink", "Clipboard laptop chưa có ảnh để gửi")
            return False
        sha = hashlib.sha256(img_bytes).hexdigest()
        if not manual:
            if self.outbox.is_ignored_hash(img_bytes) or sha == self._last_sent_clip_sha:
                return False
        self._last_sent_clip_sha = sha
        self.outbox.enqueue(img_bytes)
        with self._state_lock:
            self.sent_to_phone_count += 1
        self.notify("SnapLink", f"Đã đẩy ảnh laptop → điện thoại ({len(img_bytes) // 1024} KB)")
        return True

    def _watch_clipboard(self) -> None:
        while not self._stop_event.is_set():
            time.sleep(0.5)
            seq = get_clipboard_sequence_number()
            if seq == self._last_clip_seq:
                continue
            self._last_clip_seq = seq
            if not self.config.auto_send_clipboard:
                continue
            # Tiny delay so Snipping Tool finishes writing all clipboard formats
            time.sleep(0.15)
            try:
                self.send_current_clipboard(manual=False)
            except Exception:
                logging.exception("Clipboard watch error")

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

    def _toggle_auto_send_clip(self, icon, item) -> None:
        self.config.set_flag("auto_send_clipboard", not self.config.auto_send_clipboard)
        icon.update_menu()

    def _choose_save_dir_dialog(self, parent: tk.Misc | None = None) -> Path | None:
        chosen = filedialog.askdirectory(
            parent=parent,
            initialdir=str(self.config.save_dir),
            title="Chọn thư mục lưu ảnh SnapLink",
            mustexist=False,
        )
        if not chosen:
            return None
        try:
            new_dir = self.config.set_save_dir(chosen)
            self.notify("SnapLink", f"Đã đổi thư mục lưu: {new_dir}")
            return new_dir
        except OSError as exc:
            messagebox.showerror("SnapLink", f"Không dùng được thư mục này:\n{exc}", parent=parent)
            return None

    def _choose_save_dir_from_tray(self, icon, item) -> None:
        def _worker():
            tmp = tk.Tk()
            tmp.withdraw()
            tmp.attributes("-topmost", True)
            try:
                self._choose_save_dir_dialog(parent=tmp)
            finally:
                tmp.destroy()

        threading.Thread(target=_worker, daemon=True, name="SnapLinkPickDir").start()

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
                "Tự bắn ảnh chụp laptop → ĐT",
                self._toggle_auto_send_clip,
                checked=lambda item: self.config.auto_send_clipboard,
            ),
            pystray.MenuItem(
                "Gửi ảnh Clipboard sang ĐT ngay",
                lambda icon, item: threading.Thread(
                    target=self.send_current_clipboard, kwargs={"manual": True}, daemon=True
                ).start(),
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
                "Đổi thư mục lưu ảnh...",
                self._choose_save_dir_from_tray,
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

    def _apply_taskbar_icon(self, root: tk.Tk, icon_path: Path) -> None:
        try:
            root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x0010
            WM_SETICON = 0x0080
            ICON_SMALL = 0
            ICON_BIG = 1
            h_big = ctypes.windll.user32.LoadImageW(
                0, str(icon_path), IMAGE_ICON, 256, 256, LR_LOADFROMFILE
            )
            h_small = ctypes.windll.user32.LoadImageW(
                0, str(icon_path), IMAGE_ICON, 32, 32, LR_LOADFROMFILE
            )
            if h_big:
                ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, h_big)
            if h_small:
                ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, h_small)
        except Exception:
            pass

    def _apply_dark_titlebar(self, root: tk.Tk) -> None:
        try:
            root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
            if not hwnd:
                hwnd = root.winfo_id()
            dark = ctypes.c_int(1)
            for attr in (20, 19):  # Windows 11/10 DWMWA_USE_IMMERSIVE_DARK_MODE
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(dark), ctypes.sizeof(dark)
                )
            # Match exact app background #0B1220 (COLORREF = 0x00BBGGRR) on Windows 11
            def _colorref(hex_rgb: str) -> ctypes.c_uint32:
                h = hex_rgb.lstrip("#")
                r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
                return ctypes.c_uint32((b << 16) | (g << 8) | r)

            caption_col = _colorref("#0B1220")
            border_col = _colorref("#26354D")
            text_col = _colorref("#F8FAFC")
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 35, ctypes.byref(caption_col), ctypes.sizeof(caption_col)  # DWMWA_CAPTION_COLOR
            )
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 34, ctypes.byref(border_col), ctypes.sizeof(border_col)    # DWMWA_BORDER_COLOR
            )
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 36, ctypes.byref(text_col), ctypes.sizeof(text_col)        # DWMWA_TEXT_COLOR
            )
        except Exception:
            pass

    def _run_status_tk(self) -> None:
        try:
            root = tk.Tk()
            root.title("SnapLink Receiver")
            root.configure(bg="#0b1220")
            root.resizable(False, False)

            icon_path = ICON_PATH if ICON_PATH.exists() else save_ico(ICON_PATH)
            try:
                root.iconbitmap(default=str(icon_path))
            except Exception:
                pass
            icon_photo = ImageTk.PhotoImage(create_tray_image(64))
            root.iconphoto(True, icon_photo)
            root._icon_ref = icon_photo  # type: ignore[attr-defined]

            bg = "#0b1220"
            fg = "#f8fafc"
            muted = "#94a3b8"
            card = "#162033"
            border = "#26354d"
            accent = "#38bdf8"

            container = tk.Frame(root, bg=bg, padx=20, pady=18)
            container.pack(fill="both", expand=True)

            # Header matching Android SnapLink identically (blended SweepGradient halo + pill stack)
            header = tk.Frame(container, bg=bg)
            header.pack(fill="x", pady=(0, 14))

            halo_size = 64
            avatar_size = 46
            halo_canvas = tk.Canvas(
                header,
                width=halo_size,
                height=halo_size,
                bg=bg,
                highlightthickness=0,
                bd=0,
                cursor="hand2",
            )
            halo_canvas.pack(side="left")

            base_ring = create_halo_ring_image(halo_size, bg_rgb=(11, 18, 32))
            ring_frames = [
                ImageTk.PhotoImage(base_ring.rotate(-i * 3, resample=Image.Resampling.BICUBIC))
                for i in range(120)
            ]
            avatar_img = ImageTk.PhotoImage(create_circular_avatar(avatar_size))
            root._ring_frames = ring_frames  # type: ignore[attr-defined]
            root._avatar_ref = avatar_img  # type: ignore[attr-defined]

            ring_item = halo_canvas.create_image(halo_size // 2, halo_size // 2, image=ring_frames[0])
            halo_canvas.create_oval(
                8, 8, halo_size - 8, halo_size - 8,
                fill=bg,
                outline=bg,
                width=2,
            )
            halo_canvas.create_image(halo_size // 2, halo_size // 2, image=avatar_img)

            anim_state = {"idx": 0.0, "alive": True, "speed": 0.65}

            def _boost_halo(_evt=None):
                anim_state["speed"] = 4.5

            halo_canvas.bind("<Button-1>", _boost_halo)

            def _animate_halo():
                if not anim_state["alive"]:
                    return
                anim_state["idx"] = (anim_state["idx"] + anim_state["speed"]) % len(ring_frames)
                if anim_state["speed"] > 0.65:
                    anim_state["speed"] = max(0.65, anim_state["speed"] * 0.92)
                halo_canvas.itemconfig(ring_item, image=ring_frames[int(anim_state["idx"])])
                root.after(28, _animate_halo)

            def _on_destroy(_evt=None):
                if _evt is None or _evt.widget is root:
                    anim_state["alive"] = False

            root.bind("<Destroy>", _on_destroy)
            root.after(28, _animate_halo)

            title_col = tk.Frame(header, bg=bg)
            title_col.pack(side="left", padx=(12, 0), fill="x", expand=True)
            tk.Label(
                title_col,
                text="SnapLink",
                font=("Segoe UI", 18, "bold"),
                bg=bg,
                fg=fg,
            ).pack(anchor="w")
            tk.Label(
                title_col,
                text="Laptop ⇄ Android · Đồng bộ 2 chiều",
                font=("Segoe UI", 9),
                bg=bg,
                fg=muted,
            ).pack(anchor="w")

            pills_col = tk.Frame(header, bg=bg)
            pills_col.pack(side="right", anchor="center")

            state_pill_img = ImageTk.PhotoImage(
                create_pill_image("● Đang chạy", "#0F2922", "#1B5E4A", "#4ADE80", font_size=9, pad_x=9, pad_y=3)
            )
            ver_pill_img = ImageTk.PhotoImage(
                create_pill_image(f"v{SERVER_VERSION}", "#10253B", "#1D4E78", "#7DD3FC", font_size=9, pad_x=9, pad_y=3)
            )
            root._state_pill_ref = state_pill_img  # type: ignore[attr-defined]
            root._ver_pill_ref = ver_pill_img  # type: ignore[attr-defined]
            tk.Label(pills_col, image=state_pill_img, bg=bg, bd=0).pack(anchor="e")
            tk.Label(pills_col, image=ver_pill_img, bg=bg, bd=0).pack(anchor="e", pady=(4, 0))

            def make_card(pady=(0, 10)):
                frame = tk.Frame(
                    container,
                    bg=card,
                    padx=16,
                    pady=12,
                    highlightthickness=1,
                    highlightbackground=border,
                )
                frame.pack(fill="x", pady=pady)
                return frame

            # Address + Pair Code Card
            info_card = make_card()
            ips = detect_local_ips() or ["127.0.0.1"]
            ip_text = "\n".join(f"http://{ip}:{self.config.port}" for ip in ips)

            addr_row = tk.Frame(info_card, bg=card)
            addr_row.pack(fill="x")
            tk.Label(addr_row, text="Địa chỉ laptop", font=("Segoe UI", 9), bg=card, fg=muted).pack(
                side="left"
            )

            def copy_ip():
                primary = f"{ips[0]}:{self.config.port}"
                root.clipboard_clear()
                root.clipboard_append(primary)
                btn_copy.config(text="Đã copy ✓")
                root.after(1500, lambda: btn_copy.config(text="Copy IP:Port"))

            btn_copy = tk.Button(
                addr_row,
                text="Copy IP:Port",
                command=copy_ip,
                font=("Segoe UI", 8, "bold"),
                bg="#0284c7",
                fg="white",
                activebackground="#0369a1",
                activeforeground="white",
                relief="flat",
                cursor="hand2",
                padx=10,
                pady=3,
            )
            btn_copy.pack(side="right")

            tk.Label(
                info_card,
                text=ip_text,
                font=("Consolas", 11, "bold"),
                bg=card,
                fg=accent,
                justify="left",
            ).pack(anchor="w", pady=(3, 10))

            tk.Frame(info_card, bg=border, height=1).pack(fill="x", pady=(0, 10))

            code_row = tk.Frame(info_card, bg=card)
            code_row.pack(fill="x")
            code_left = tk.Frame(code_row, bg=card)
            code_left.pack(side="left")
            tk.Label(code_left, text="Mã ghép đôi 6 số", font=("Segoe UI", 9), bg=card, fg=muted).pack(
                anchor="w"
            )
            code_var = tk.StringVar(value=self.config.pair_code)
            tk.Label(
                code_left,
                textvariable=code_var,
                font=("Consolas", 22, "bold"),
                bg=card,
                fg="#fbbf24",
            ).pack(anchor="w")

            def regen():
                new_code = self.config.regenerate_pair_code()
                code_var.set(new_code)

            tk.Button(
                code_row,
                text="Đổi mã",
                command=regen,
                font=("Segoe UI", 9),
                bg="#22314a",
                fg=fg,
                activebackground="#334155",
                activeforeground=fg,
                relief="flat",
                cursor="hand2",
                padx=12,
                pady=5,
            ).pack(side="right", anchor="center")

            # Toggles Card
            toggle_card = make_card()
            tk.Label(
                toggle_card,
                text="Tùy chọn tự động",
                font=("Segoe UI", 9, "bold"),
                bg=card,
                fg=muted,
            ).pack(anchor="w", pady=(0, 6))

            auto_copy_var = tk.BooleanVar(value=self.config.auto_copy)
            auto_save_var = tk.BooleanVar(value=self.config.auto_save)
            auto_send_var = tk.BooleanVar(value=self.config.auto_send_clipboard)
            autostart_var = tk.BooleanVar(value=is_autostart_enabled())

            def on_toggle_copy():
                self.config.set_flag("auto_copy", auto_copy_var.get())
                if self._icon:
                    self._icon.update_menu()

            def on_toggle_save():
                self.config.set_flag("auto_save", auto_save_var.get())
                if self._icon:
                    self._icon.update_menu()

            def on_toggle_send():
                self.config.set_flag("auto_send_clipboard", auto_send_var.get())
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

            save_label_var = tk.StringVar(value=f"Tự lưu bản sao ({self.config.save_dir})")

            def pick_save_dir():
                new_dir = self._choose_save_dir_dialog(parent=root)
                if new_dir is not None:
                    save_label_var.set(f"Tự lưu bản sao ({new_dir})")

            tk.Checkbutton(
                toggle_card,
                text="Tự copy ảnh từ ĐT vào Clipboard (Ctrl+V)",
                variable=auto_copy_var,
                command=on_toggle_copy,
                bg=card,
                fg=fg,
                selectcolor="#0f172a",
                activebackground=card,
                activeforeground=fg,
                cursor="hand2",
                font=("Segoe UI", 9),
            ).pack(anchor="w", pady=2)

            tk.Checkbutton(
                toggle_card,
                text="Tự bắn ảnh chụp laptop → ĐT (Win+Shift+S)",
                variable=auto_send_var,
                command=on_toggle_send,
                bg=card,
                fg=fg,
                selectcolor="#0f172a",
                activebackground=card,
                activeforeground=fg,
                cursor="hand2",
                font=("Segoe UI", 9),
            ).pack(anchor="w", pady=2)

            save_row = tk.Frame(toggle_card, bg=card)
            save_row.pack(fill="x", pady=2)
            tk.Checkbutton(
                save_row,
                textvariable=save_label_var,
                variable=auto_save_var,
                command=on_toggle_save,
                bg=card,
                fg=fg,
                selectcolor="#0f172a",
                activebackground=card,
                activeforeground=fg,
                cursor="hand2",
                font=("Segoe UI", 9),
            ).pack(side="left", anchor="w")
            tk.Button(
                save_row,
                text="Đổi thư mục",
                command=pick_save_dir,
                font=("Segoe UI", 8, "bold"),
                bg="#22314a",
                fg="#7dd3fc",
                activebackground="#0284c7",
                activeforeground="white",
                relief="flat",
                cursor="hand2",
                padx=8,
                pady=2,
            ).pack(side="right")

            tk.Checkbutton(
                toggle_card,
                text="Khởi động cùng Windows (chạy ẩn)",
                variable=autostart_var,
                command=on_toggle_boot,
                bg=card,
                fg=fg,
                selectcolor="#0f172a",
                activebackground=card,
                activeforeground=fg,
                cursor="hand2",
                font=("Segoe UI", 9),
            ).pack(anchor="w", pady=2)

            # Status Card
            status_card = make_card()
            stats_var = tk.StringVar()
            devices_var = tk.StringVar()
            apk_var = tk.StringVar()

            tk.Label(status_card, textvariable=stats_var, font=("Segoe UI", 9, "bold"), bg=card, fg=fg, justify="left").pack(
                anchor="w"
            )
            tk.Label(status_card, textvariable=devices_var, font=("Segoe UI", 9), bg=card, fg=muted, justify="left").pack(
                anchor="w", pady=(3, 0)
            )
            tk.Label(status_card, textvariable=apk_var, font=("Segoe UI", 9), bg=card, fg="#34d399", justify="left").pack(
                anchor="w", pady=(3, 0)
            )

            text_hist_btn = tk.Button(
                status_card,
                text="Lịch sử chữ đã nhận (0)",
                command=lambda: self._open_text_history_window(root),
                font=("Segoe UI", 8, "bold"),
                bg="#22314a",
                fg="#7dd3fc",
                activebackground="#0284c7",
                activeforeground="white",
                relief="flat",
                cursor="hand2",
                padx=10,
                pady=3,
            )
            text_hist_btn.pack(anchor="w", pady=(8, 0))

            def refresh():
                with self._state_lock:
                    cnt = self.received_count
                    last = self.last_received
                    t_cnt = len(self.text_history)
                text_hist_btn.config(text=f"Lịch sử chữ đã nhận ({t_cnt})")
                if cnt > refresh._last_cnt:  # type: ignore[attr-defined]
                    refresh._last_cnt = cnt  # type: ignore[attr-defined]
                    anim_state["speed"] = 5.0
                stats_var.set(f"Ảnh đã nhận phiên này: {cnt}  •  Gần nhất: {last}")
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

            refresh._last_cnt = self.received_count  # type: ignore[attr-defined]
            refresh()

            # Actions Row
            btn_row = tk.Frame(container, bg=bg)
            btn_row.pack(fill="x", pady=(6, 0))

            tk.Button(
                btn_row,
                text="Mở ảnh",
                command=lambda: open_folder(self.config.save_dir),
                bg="#22314a",
                fg=fg,
                activebackground="#334155",
                activeforeground=fg,
                relief="flat",
                cursor="hand2",
                padx=10,
                pady=7,
                font=("Segoe UI", 9),
            ).pack(side="left")

            tk.Button(
                btn_row,
                text="Gửi Clip → ĐT",
                command=lambda: threading.Thread(
                    target=self.send_current_clipboard, kwargs={"manual": True}, daemon=True
                ).start(),
                bg="#0c4a6e",
                fg="#7dd3fc",
                activebackground="#0284c7",
                activeforeground="white",
                relief="flat",
                cursor="hand2",
                padx=10,
                pady=7,
                font=("Segoe UI", 9, "bold"),
            ).pack(side="left", padx=6)

            def revoke_devices():
                if messagebox.askyesno("Thu hồi thiết bị", "Xóa tất cả thiết bị đã ghép đôi?"):
                    self.config.revoke_all_tokens()

            tk.Button(
                btn_row,
                text="Xóa ĐT cũ",
                command=revoke_devices,
                bg="#22314a",
                fg="#fca5a5",
                activebackground="#7f1d1d",
                activeforeground="#ffffff",
                relief="flat",
                cursor="hand2",
                padx=9,
                pady=7,
                font=("Segoe UI", 9),
            ).pack(side="left")

            tk.Button(
                btn_row,
                text="Thoát hẳn",
                command=lambda: (root.destroy(), self.stop()),
                bg="#3f1518",
                fg="#fca5a5",
                activebackground="#7f1d1d",
                activeforeground="#ffffff",
                relief="flat",
                cursor="hand2",
                padx=11,
                pady=7,
                font=("Segoe UI", 9, "bold"),
            ).pack(side="right", padx=(8, 0))

            tk.Button(
                btn_row,
                text="Ẩn xuống khay",
                command=root.destroy,
                bg="#0284c7",
                fg="white",
                activebackground="#0369a1",
                activeforeground="white",
                relief="flat",
                cursor="hand2",
                padx=14,
                pady=7,
                font=("Segoe UI", 9, "bold"),
            ).pack(side="right")

            # Auto-fit window size to content so nothing gets clipped at any DPI
            root.update_idletasks()
            req_w = max(500, root.winfo_reqwidth())
            req_h = root.winfo_reqheight()
            screen_w = root.winfo_screenwidth()
            screen_h = root.winfo_screenheight()
            pos_x = max(0, (screen_w - req_w) // 2)
            pos_y = max(0, (screen_h - req_h) // 2 - 20)
            root.geometry(f"{req_w}x{req_h}+{pos_x}+{pos_y}")
            self._apply_dark_titlebar(root)
            self._apply_taskbar_icon(root, icon_path)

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
        cw = threading.Thread(
            target=self._watch_clipboard, daemon=True, name="SnapLinkClipWatch"
        )
        cw.start()

    def run(self) -> None:
        self._start_servers()
        self._icon = pystray.Icon(
            "SnapLinkReceiver",
            create_tray_image(64),
            f"SnapLink Receiver (:{self.config.port})",
            menu=self._build_menu(),
        )

        def _on_setup(icon: pystray.Icon) -> None:
            icon.visible = True
            logging.info("Tray icon visible on port %s", self.config.port)
            if self._show_on_start:
                threading.Timer(0.3, self.show_status_window).start()
            else:
                try:
                    icon.notify(
                        f"Cổng {self.config.port} — Bấm đúp icon để xem mã ghép đôi",
                        "SnapLink đang chạy nền",
                    )
                except Exception:
                    pass

        self._icon.run(setup=_on_setup)

    def stop(self) -> None:
        self._stop_event.set()
        self._discovery.stop()
        if self._http_server is not None:
            try:
                self._http_server.shutdown()
            except Exception:
                pass
        if self._icon is not None:
            self._icon.stop()


def main() -> None:
    # Under pythonw.exe stdout/stderr are None, which can break logging/werkzeug silently.
    if sys.stdout is None or sys.stderr is None:
        try:
            log_stream = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
            if sys.stdout is None:
                sys.stdout = log_stream
            if sys.stderr is None:
                sys.stderr = log_stream
        except OSError:
            pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass
    logging.basicConfig(
        filename=str(LOG_PATH),
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    mutex = acquire_single_instance_mutex()
    if mutex is None:
        logging.info("SnapLinkReceiver already running; exiting duplicate instance.")
        return

    logging.info("Starting SnapLinkReceiver (pid=%s, show=%s)", os.getpid(), "--show" in sys.argv)
    show_ui = "--show" in sys.argv
    app = SnapLinkTrayApp(show_on_start=show_ui)
    try:
        app.run()
    except Exception:
        logging.exception("Fatal error in SnapLinkReceiver")
    finally:
        kernel32 = ctypes.windll.kernel32
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    main()
