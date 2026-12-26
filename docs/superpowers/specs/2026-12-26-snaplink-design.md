# Thiết kế: SnapLink — Gửi ảnh chụp màn hình Android → Laptop (tự Ctrl+V & tự cập nhật APK)

Ngày: 2026-12-26
Thư mục dự án: `d:\SS`

## 1. Mục tiêu & Lý do (Intent & Why)
Người dùng đang phải tự nhắn ảnh chụp màn hình từ điện thoại Samsung (One UI) cho chính mình qua Facebook Messenger để lấy ảnh lên laptop Windows — chậm, phiền, bị nén ảnh, không muốn cắm cáp USB, và cũng không muốn mỗi lần gửi lại phải tự mở trình duyệt web.

Mục tiêu là tạo một **cặp ứng dụng siêu nhẹ, tự chạy nền**:
- **Android APK (`SnapLink`)**: tự phát hiện ảnh chụp màn hình mới và bắn thẳng sang laptop qua Wi-Fi nội bộ (kèm gửi tay qua menu Chia sẻ / chọn ảnh).
- **Windows Receiver (`SnapLink Receiver`)**: chạy gọn trong khay hệ thống (System Tray), nhận ảnh gốc và **tự copy vào Clipboard** để bấm `Ctrl+V` dán ngay lập tức.
- **Tự động cập nhật APK qua LAN**: khi có bản APK mới trên laptop, app Android tự phát hiện, tải về qua Wi-Fi, kiểm tra mã hash SHA-256 và mở hộp thoại cài đè — không cần cắm dây hay gửi file qua Messenger.

## 2. Phạm vi (Goals, Non-goals, Anti-goals)

### Goals (Làm ngay trong v1)
- Kết nối trực tiếp qua Wi-Fi nội bộ (tự dò laptop bằng UDP broadcast; có ô nhập `host:port` thủ công để dùng được khi Wi-Fi chặn broadcast hoặc khi dùng Tailscale sau này).
- Xác thực nhẹ bằng **mã ghép đôi (pairing token)** để máy lạ cùng Wi-Fi không bắn ảnh đè vào clipboard laptop.
- Chiều **Điện thoại → Laptop**:
  - Công tắc **Tự bắn ảnh chụp màn hình** (chạy Foreground Service nhẹ với `ContentObserver` theo dõi thư mục `Screenshots` trên Android, lọc chỉ ảnh mới tạo, debounce để tránh gửi khi file chưa ghi xong).
  - Hỗ trợ **Share (Chia sẻ)** 1 hoặc nhiều ảnh từ Gallery / app khác vào SnapLink.
  - Màn hình chính đơn giản, tiếng Việt: trạng thái kết nối, tên/IP laptop, công tắc tự gửi, nút chọn ảnh gửi nhanh, nút kiểm tra cập nhật, nút mở cài đặt pin/quyền.
- Trên **Windows Laptop**:
  - App Python chạy ngầm ở **System Tray** (dùng sẵn `flask`, `Pillow`, `pystray`, `pywin32/win32clipboard`, `tkinter` — không cài thêm package).
  - Khi nhận ảnh: **tự chuyển về bitmap/DIB (`CF_DIB`) + `PNG` an toàn và copy vào Windows Clipboard** để dán `Ctrl+V` được vào mọi app (chat, Antigravity, Word, Paint, v.v.).
  - Tùy chọn **Tự lưu bản sao** vào `d:\SS\received\` (mặc định bật, bật/tắt được ở menu tray).
  - Hiện thông báo góc màn hình (Windows notification/balloon) khi nhận ảnh thành công.
  - Menu tray gồm: trạng thái & địa chỉ IP:port + mã ghép đôi (hiển thị bằng cửa sổ `tkinter` nhỏ), Mở thư mục `received`, Bật/tắt "Tự copy Clipboard", Bật/tắt "Tự lưu file", Bật/tắt **"Khởi động cùng Windows"** (tạo entry HKCU `Run`, không cần quyền Admin), Thông tin bản APK hiện tại, Thoát.
- **Tự động cập nhật APK (LAN OTA)**:
  - Laptop đọc thư mục `d:\SS\releases\` (`latest.json` + file `.apk`), cung cấp API:
    - `GET /api/version` — trả về `versionCode`, `versionName`, `sha256`, `sizeBytes`, `changelog`, `downloadPath`.
    - `GET /api/apk/latest` — stream file APK mới nhất (có xác thực token).
  - Android: kiểm tra khi mở app, khi kết nối lại laptop, định kỳ khi service tự gửi đang bật (mỗi 30 phút), và qua nút "Kiểm tra cập nhật". Nếu `remote.versionCode > BuildConfig.VERSION_CODE`:
    - Tự tải APK về bộ nhớ đệm của app (`cacheDir/updates/`), kiểm tra khớp `sha256`.
    - Hiện thông báo / nút **Cài đặt bản mới** và tự mở trình cài đặt hệ thống Android qua `FileProvider` + quyền `REQUEST_INSTALL_PACKAGES`. (Do giới hạn bảo mật của Android chưa root, người dùng chỉ cần bấm 1 lần "Cập nhật" trên hộp thoại hệ thống.)
  - Ký mọi bản APK bằng **cùng một keystore cố định** (`d:\SS\android\snaplink.keystore`, giữ cục bộ, không public) để Android cho phép cập nhật đè không mất dữ liệu hay mã ghép đôi.

### Non-goals (Chưa làm ở v1)
- Chiều ngược Laptop → Điện thoại (gửi file/text từ máy tính xuống điện thoại).
- Cloud relay / đăng nhập tài khoản / chạy qua Internet công cộng (nếu muốn khác mạng chỉ cần cài Tailscale và nhập IP Tailscale vào ô thủ công).
- Đồng bộ clipboard văn bản liên tục hai chiều.
- Hỗ trợ iOS.

### Anti-goals (Tránh tuyệt đối)
- Không nén lại ảnh gốc (gửi nguyên file PNG/JPEG).
- Không gửi trùng 1 ảnh chụp nhiều lần (lưu danh sách ID/hash ảnh vừa gửi và timestamp bắt đầu bật tự gửi để tránh bắn lại ảnh cũ trong máy).
- Không gửi ảnh riêng tư khi người dùng đã tắt công tắc Tự bắn ảnh chụp màn hình.
- Không đòi quyền Admin Windows khi chạy hay bật khởi động cùng Windows.

## 3. Ràng buộc kỹ thuật & Môi trường thực tế
Đã kiểm tra trực tiếp trên máy người dùng (`DESKTOP-GPKPLHD`, `192.168.100.181`):
- JDK 17 (Eclipse Adoptium), Android SDK 36 (`build-tools 36.0.0`, `platforms/android-36`, `platform-tools/adb.exe`), Gradle 9.1.0 đã có cache (`~/.gradle/wrapper/dists`).
- Python 3.12 đã có sẵn: `flask`, `PIL` (Pillow), `pystray`, `win32clipboard`, `tkinter`.
- Điện thoại mục tiêu: Samsung Galaxy chạy One UI (cần hướng dẫn người dùng bật Pin → **Không hạn chế** 1 lần để One UI không tự tắt Foreground Service).
- Android 13+ yêu cầu quyền `READ_MEDIA_IMAGES` (hoặc `READ_EXTERNAL_STORAGE` cho Android ≤ 12), `POST_NOTIFICATIONS`, và `REQUEST_INSTALL_PACKAGES` cho tự cập nhật.
- Windows Firewall: lần chạy đầu tiên trên mạng Wi-Fi Private, Windows có thể hỏi Allow Python — cung cấp script hướng dẫn/khởi chạy gọn `run_receiver.bat` (hoặc `.pyw` không hiện cửa sổ đen console).

## 4. Các hướng đã cân nhắc (Approaches)
1. **APK Android nhỏ (Kotlin) + Python System Tray Receiver qua Wi-Fi nội bộ** *(Người dùng đã chốt)*: Siêu nhanh (~0.5–1s/ảnh), ảnh gốc 100%, không cần mở trình duyệt, tận dụng toàn bộ môi trường sẵn có trên máy, hỗ trợ tự cập nhật APK ngay từ laptop. Để mở rộng dùng khác mạng sau này, vẫn có ô nhập IP thủ công (tương thích Tailscale).
2. **APK + Cloud/Tailscale relay**: Dùng được qua 4G/5G nhưng phải cài thêm VPN hoặc dựng server ngoài; thừa cho nhu cầu ngồi cạnh laptop.
3. **Web nội bộ trên laptop (không APK)**: Loại vì mỗi lần gửi lại phải mở trình duyệt và không tự động bắt ảnh chụp màn hình được.

## 5. Thiết kế chi tiết (Các phần tự quyết để triển khai gọn)

### 5.1 Giao thức LAN & Bảo mật nhẹ
- **Cổng mặc định**: HTTP `48731` (TCP), dò tìm tự động qua UDP `48732`. *(Đề xuất của em — dễ đổi trong config.)*
- **Khám phá laptop (UDP discovery)**: Điện thoại gửi gói `SNAPLINK_DISCOVER_V1` đến broadcast `255.255.255.255:48732`; laptop trả JSON `{ "service": "snaplink", "name": "<hostname>", "port": 48731, "versionCode": N, "versionName": "x.y.z" }` (chỉ lộ thông tin cơ bản, không lộ token).
- **Ghép đôi**: Lần đầu chạy, laptop sinh ngẫu nhiên mã 6 chữ số (lưu trong `d:\SS\receiver\config.json` làm `pair_code`, có nút "Đổi mã" ở tray) và hiển thị trên cửa sổ trạng thái. Trên điện thoại nhập đúng mã 6 chữ số (gọi `POST /api/pair` với `{ "pairCode": "...", "deviceName": "..." }`) → laptop cấp `token` ngẫu nhiên dài 32 byte (lưu cả hai bên). Mọi endpoint nhạy cảm đều kiểm tra header `X-SnapLink-Token`.
- **Upload ảnh**: `POST /api/upload` (`multipart/form-data`, trường `file`, kèm `X-File-Id` để chống gửi trùng phía server nếu retry). Trả JSON `{ "ok": true, "savedPath": "...", "copied": true }`.
- **Tự cập nhật**:
  - Laptop quét `d:\SS\releases\latest.json` mỗi khi có request `/api/version` (không cần restart server khi phát hành bản mới).
  - `GET /api/version` trả metadata bản mới nhất (yêu cầu `X-SnapLink-Token`).
  - `GET /api/apk/latest` stream file `.apk` với `Content-Type: application/vnd.android.package-archive` (yêu cầu `X-SnapLink-Token`).
- **Xử lý Clipboard Windows**:
  - Chạy qua 1 queue tuần tự + thread riêng để tránh race condition khi Windows clipboard đang bị khóa tạm thời (retry 5 lần, mỗi lần cách 100ms).
  - Chuyển ảnh sang `RGB` (nếu RGBA có alpha thì compositing lên nền trắng/giữ nguyên PNG nếu cần), ghi định dạng `CF_DIB` (BMP bỏ 14 byte header) — định dạng tương thích rộng nhất cho `Ctrl+V` trên Windows. Đồng thời đăng ký thêm format `PNG` nếu khả dụng để giữ sắc nét.

### 5.2 Kiến trúc Android App (`d:\SS\android`)
- Ngôn ngữ: **Kotlin** + Android Views/Material 3 nhẹ (không kéo Compose compiler nặng để build siêu nhanh và APK nhỏ gọn ~2–4 MB). *(Đề xuất của em — phù hợp app tiện ích nhỏ, ít màn hình.)*
- `minSdk = 26` (Android 8.0+), `targetSdk = 35` (tương thích tốt Android 14–16 / Samsung One UI 6–8).
- Thành phần chính:
  - `MainActivity`: giao diện 1 màn hình tiếng Việt gọn sạch — trạng thái kết nối laptop, công tắc **Tự bắn ảnh chụp màn hình**, nút **Chọn ảnh gửi**, nút **Ghép đôi / Đổi laptop**, khối **Cập nhật APK** (hiện version hiện tại + trạng thái + nút kiểm tra/cài đặt), shortcut mở cài đặt pin/quyền thông báo/quyền cài APK.
  - `ShareReceiveActivity`: nhận `ACTION_SEND` và `ACTION_SEND_MULTIPLE` (`image/*`), gửi ngay ở nền và hiện Toast kết quả rồi tự đóng (không nhảy màn hình gây phiền).
  - `ScreenshotSyncService`: Foreground Service kiểu `specialUse` (kèm `android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE`) chạy khi người dùng bật công tắc tự gửi — **tránh giới hạn 6 giờ/ngày** của kiểu `dataSync` trên Android 15+ (`targetSdk >= 35`) và không bị chặn khởi động lại sau reboot (app sideload cá nhân, không phát hành Play Store):
    - Đăng ký `ContentObserver` trên `MediaStore.Images.Media.EXTERNAL_CONTENT_URI`.
    - Chỉ xử lý ảnh mới có `RELATIVE_PATH` chứa `Screenshots` (hoặc `DATA` chứa `/Screenshots/` cho Android cũ) và `DATE_ADDED` sau thời điểm bật công tắc (hoặc lớn hơn `lastSentDate`).
    - Debounce ~800ms và kiểm tra file khác 0 byte + mở đọc được trước khi upload (tránh ảnh Samsung chưa lưu xong).
    - Kiểm tra định kỳ `/api/version` mỗi 30 phút (và khi mở app / khi vừa kết nối laptop). Khi thấy bản mới, tự tải sẵn về cache và hiện notification "Đã tải xong bản cập nhật SnapLink vX.Y — Chạm để cài".
    - Theo dõi trạng thái mạng & tự retry khi vừa về lại Wi-Fi (tối đa vài lần với ảnh vừa chụp trong 10 phút).
  - `BootReceiver`: lắng nghe `BOOT_COMPLETED` để tự bật lại `ScreenshotSyncService` sau khi khởi động lại điện thoại (chỉ khi công tắc tự gửi đang BẬT).
  - `UpdateManager`: tải APK qua `HttpURLConnection`, tính & đối chiếu `sha256`, lưu vào `cacheDir/updates/snaplink-latest.apk`, mở intent `ACTION_VIEW` với `FileProvider` URI để người dùng bấm "Cập nhật".
  - `PrefsStore`: dùng `SharedPreferences` lưu host, port, token, tên laptop, công tắc auto-sync, danh sách ID ảnh đã gửi gần nhất (giới hạn 100 mục).
  - `LanClient`: wrapper `HttpURLConnection` (zero external dependency như Retrofit/OkHttp để APK siêu nhỏ và build nhanh offline/ít lỗi).
  - `DiscoveryClient`: gửi UDP broadcast tới `255.255.255.255:48732` (và tính broadcast của subnet Wi-Fi hiện tại phòng trường hợp router/hotspot chặn `255.255.255.255`).

### 5.3 Kiến trúc Windows Receiver (`d:\SS\receiver`)
- `receiver.py`: Flask server (chạy thread daemon) + UDP responder thread + clipboard worker thread + pystray icon + tkinter status/settings window (chạy đúng main loop/queue an toàn).
- `clipboard_win.py`: hàm ghi ảnh vào Windows Clipboard (có retry chống `OpenClipboard` busy).
- `autostart.py`: bật/tắt registry `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\SnapLinkReceiver` trỏ tới `pythonw.exe d:\SS\receiver\receiver.py` (không hiện cửa sổ console đen khi khởi động).
- `config.json`: lưu `port`, `udp_port`, `pair_code`, `tokens` (list theo device), `auto_copy`, `auto_save`, `save_dir` (mặc định `d:\SS\received`).
- `run_receiver.vbs` / `start_snaplink.bat`: bấm đúp là chạy nền ngay không hiện terminal.
- `scripts/release.ps1` (hoặc `release.py`): 1 lệnh build APK mới (tăng `versionCode` + `versionName`), ký cùng keystore, copy sang `d:\SS\releases\snaplink-vX.Y.Z.apk`, tính SHA-256 và cập nhật `d:\SS\releases\latest.json` → điện thoại tự thấy bản mới và tự tải ngay!

## 6. Cấu trúc thư mục dự án
```text
d:\SS\
├── docs\superpowers\specs\2026-12-26-snaplink-design.md
├── receiver\
│   ├── receiver.py
│   ├── clipboard_win.py
│   ├── autostart.py
│   ├── config.json          (tự tạo khi chạy lần đầu)
│   ├── start_snaplink.bat
│   └── start_silent.vbs
├── android\
│   ├── app\
│   │   ├── build.gradle.kts
│   │   └── src\main\...
│   ├── build.gradle.kts
│   ├── settings.gradle.kts
│   ├── gradle.properties
│   └── snaplink.keystore    (tạo cục bộ, giữ cố định cho OTA update)
├── releases\                (chứa APK mới nhất + latest.json để phục vụ OTA)
├── received\                (nơi lưu bản sao ảnh nhận được)
└── scripts\
    └── release.py           (build + ký + xuất latest.json)
```

## 7. Phần để lại cho quá trình code (Left to the builder)
- Thiết kế icon PNG đơn giản cho Windows tray và launcher icon Android (adaptive icon sạch, gọn).
- Định dạng layout XML cụ thể (Card, Switch, Button, màu sắc gọn đẹp kiểu Material 3 sáng/tối theo hệ thống).
- Chi tiết xử lý `FileProvider` XML, `usesCleartextTraffic="true"` trên app Android (vì `network_security_config.xml` không hỗ trợ dải CIDR động như `192.168.0.0/16` hay Tailscale `100.64.0.0/10`; app chỉ gửi request tới đúng IP laptop đã ghép đôi và kèm `X-SnapLink-Token`, còn nếu dùng qua Tailscale thì bản thân WireGuard đã mã hóa). *(Quyết định thiết kế do em chọn để giữ Python receiver zero-dependency; nếu anh hay dùng Wi-Fi công cộng không tin cậy thì có thể bổ sung TLS sau.)*
- Viết unit test nhẹ cho phần Python receiver (API auth, upload deduplication, version/OTA endpoint, clipboard conversion).
- Kiểm tra thực tế: build APK thành công, kiểm tra HTTP/UDP server hoạt động trên localhost/LAN.

## 8. Ghi chú minh bạch về giới hạn hệ điều hành
- **Android chưa root** không cho phép app tự cài đè im lặng (silent install): app sẽ **tự phát hiện → tự tải → tự kiểm tra hash → bật sẵn hộp thoại** để anh chỉ cần bấm **1 chạm "Cập nhật"**.
- **Samsung One UI** có thể tạm ngủ app chạy nền nếu không chỉnh Pin: app sẽ có sẵn nút mở thẳng trang cài đặt pin để anh chọn **Không hạn chế** 1 lần duy nhất.
- **Lần đầu chạy trên Windows**: có thể cần bấm **Allow access** khi Windows Firewall hỏi cho Python trên mạng Private.
