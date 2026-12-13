#!/bin/bash
# ดับเบิลคลิกไฟล์นี้บน Mac: ติดตั้ง Webull Swing Bot + รัน backtest + เปิดรายงาน
cd "$(dirname "$0")" || exit 1
echo "== ติดตั้ง Webull Swing Bot =="
if ! command -v python3 >/dev/null 2>&1; then
  echo "ไม่พบ python3 -> ติดตั้งจาก https://www.python.org/downloads/ แล้วดับเบิลคลิกไฟล์นี้ใหม่"
  read -r -p "กด Enter เพื่อปิด"; exit 1
fi
[ -d .venv ] || python3 -m venv .venv
./.venv/bin/python -m pip install -q --upgrade pip
./.venv/bin/python -m pip install -q -r requirements.txt || { echo "ติดตั้งไลบรารีไม่สำเร็จ"; read -r -p "กด Enter เพื่อปิด"; exit 1; }
[ -f .env ] || cp .env.example .env
echo "== รัน backtest (ดึงข้อมูลย้อนหลังจาก Yahoo ครั้งแรกใช้เวลาสักครู่) =="
./.venv/bin/python wb.py backtest --since-benchmark && open reports/backtest.html
echo
echo "ติดตั้งเสร็จ! ขั้นต่อไป: ใส่ WEBULL_APP_KEY / WEBULL_APP_SECRET ในไฟล์ .env แล้วรัน:"
echo "  cd \"$(pwd)\" && ./.venv/bin/python wb.py check"
read -r -p "กด Enter เพื่อปิด"
