# SnapLink — Chụp màn hình Android → Ctrl+V trên Laptop (Wi-Fi)

Ứng dụng nhỏ gọn giúp bắn ảnh chụp màn hình gốc từ điện thoại Android (đặc biệt Samsung One UI) sang laptop Windows qua Wi-Fi và **tự copy vào Clipboard để bấm `Ctrl+V` ngay lập tức** — không dây cáp, không qua Messenger nén ảnh.

---

## 1. Cài trên Windows (lần đầu / sau khi reset Win / máy bạn bè)
1. Cài **Python 3.10+** (khi cài nhớ tích **Add Python to PATH**).
2. Tải repo này về (Code → Download ZIP rồi giải nén).
3. Bấm đúp **`receiver\setup_and_run.bat`** — lần đầu script tự cài đúng 4 thư viện (`flask`, `Pillow`, `pystray`, `pywin32`), những lần sau mở chạy ẩn ngay dưới khay hệ thống.
4. Nếu Windows Firewall hỏi quyền cho **Python**, bấm **Allow access** (mạng **Private**).
5. Chuột phải icon SnapLink góc đồng hồ Windows để bật/tắt bất cứ lúc nào:
   - **Tự copy Clipboard (Ctrl+V)**
   - **Tự lưu bản sao** (`received\`)
   - **Khởi động cùng Windows** (chạy ẩn khi mở máy)
6. Bấm đúp icon để xem **IP:Port** và **Mã ghép đôi 6 số**.

---

## 2. Cài APK trên điện thoại Android (cho anh & bạn bè)
1. Tải file APK mới nhất tại mục **Releases** của repo này (`snaplink-vX.Y.Z.apk`) rồi cài đặt.
2. Mở **SnapLink** → bấm **Tìm laptop** (hoặc nhập `IP:Port`, dùng được cả IP Tailscale).
3. Nhập **Mã ghép đôi 6 số** trên laptop → bấm **Ghép đôi**.
4. Bật công tắc **Tự bắn ảnh chụp màn hình** → cấp quyền đọc ảnh & thông báo.
5. Bấm **Mở cài đặt pin** → chọn **Không hạn chế** (Unrestricted) 1 lần để Samsung One UI không tự ngủ app nền.
6. Bấm **Quyền cài APK** để bật quyền cài đặt cho tính năng tự động cập nhật.

Từ giờ: **chụp màn hình xong ~1 giây sau qua laptop bấm `Ctrl+V` dán luôn**. Vẫn hỗ trợ chọn ảnh gửi tay và nút **Chia sẻ (Share) → SnapLink** từ bất kỳ app nào.

---

## 3. Tự động cập nhật APK (GitHub Releases + Wi-Fi LAN)
App tự kiểm tra cả **GitHub Releases (`NynMinWan/SnapLink`)** lẫn **laptop qua Wi-Fi**, chọn bản mới nhất, tải về, kiểm tra **SHA-256** và nhắc chạm 1 lần **Cập nhật** (dùng được cả khi không bật laptop hoặc cho bạn bè xài ở xa).

Khi chủ repo muốn phát hành bản mới:
```powershell
python scripts\release.py --bump --github --changelog "Mô tả thay đổi"
```

> **Quan trọng khi reset Windows:** Hãy sao lưu riêng 2 file cục bộ sau lên Google Drive / USB (chúng bị chặn bởi `.gitignore`, **không bao giờ** đẩy lên GitHub):
> - `android\snaplink.keystore`
> - `android\keystore.properties`
>
> Mất keystore này thì Android sẽ không cho cập nhật đè bản APK cũ.
