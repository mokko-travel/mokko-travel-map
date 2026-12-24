#!/bin/bash
cd "$(dirname "$0")" || exit 1
echo "mokkoの旅マップ 管理画面を開きます。"
echo "終わる時はこの画面で control + C を押してください。"
python3 admin/admin.py
