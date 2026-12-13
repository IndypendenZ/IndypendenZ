@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo == ติดตั้ง Webull Swing Bot ==
where python >nul 2>nul || (echo ไม่พบ Python - ติดตั้งจาก https://www.python.org/downloads/ ^(ติ๊ก Add to PATH^) & pause & exit /b 1)
if not exist .venv python -m venv .venv
.venv\Scripts\python -m pip install -q --upgrade pip
.venv\Scripts\python -m pip install -q -r requirements.txt || (echo ติดตั้งไลบรารีไม่สำเร็จ & pause & exit /b 1)
if not exist .env copy .env.example .env >nul
echo == รัน backtest ==
.venv\Scripts\python wb.py backtest --since-benchmark && start "" reports\backtest.html
echo ติดตั้งเสร็จ! ใส่ WEBULL_APP_KEY / WEBULL_APP_SECRET ในไฟล์ .env แล้วรัน: .venv\Scripts\python wb.py check
pause
