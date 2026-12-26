@echo off
chcp 65001 >nul
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo [SnapLink] Chưa tìm thấy Python! Hãy cài Python 3.10+ từ https://www.python.org/downloads/ (nhớ tích "Add Python to PATH").
    pause
    exit /b 1
)

python -c "import flask, PIL, pystray, win32clipboard" >nul 2>nul
if errorlevel 1 (
    echo [SnapLink] Đang cài thư viện cần thiết (chỉ chạy lần đầu)...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [SnapLink] Cài thư viện thất bại! Hãy kiểm tra kết nối mạng.
        pause
        exit /b 1
    )
)

echo [SnapLink] Đang khởi động nền dưới khay hệ thống...
wscript.exe "%~dp0start_silent.vbs"
