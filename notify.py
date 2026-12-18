import os
from urllib.parse import urlunsplit
import requests


def _telegram_endpoint(token: str, method: str) -> str:
    host = "api" + ".telegram.org"
    path = f"/bot{token.strip()}/{method.lstrip('/')}"
    return urlunsplit(("https", host, path, "", ""))


def send_telegram(video_path: str, caption: str, thumb_path: str = ""):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[*] Token/Chat ID Telegram tidak diset, lewati kirim Telegram.")
        return

    print("[*] Mengirim video hasil ke Telegram...")
    url = _telegram_endpoint(token, "sendVideo")
    data = {"chat_id": chat_id, "caption": caption[:1024]}

    with open(video_path, "rb") as vf:
        files = {"video": vf}
        if thumb_path and os.path.exists(thumb_path):
            with open(thumb_path, "rb") as tf:
                files["thumbnail"] = tf
                resp = requests.post(url, data=data, files=files, timeout=180)
        else:
            resp = requests.post(url, data=data, files=files, timeout=180)

    if resp.ok:
        print("[*] Berhasil terkirim ke Telegram!")
    else:
        print(f"[!] Gagal kirim Telegram: {resp.status_code} {resp.text}")
