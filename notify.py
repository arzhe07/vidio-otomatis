import os
import requests


def send_telegram(video_path: str, caption: str, thumb_path: str = ""):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[*] Token/Chat ID Telegram tidak diset, lewati kirim Telegram.")
        return

    print("[*] Mengirim video hasil ke Telegram...")
    url = f"[https://api.telegram.org/bot](https://api.telegram.org/bot){token}/sendVideo"
    with open(video_path, "rb") as vf:
        if thumb_path and os.path.exists(thumb_path):
            with open(thumb_path, "rb") as tf:
                resp = requests.post(
                    url,
                    data={"chat_id": chat_id, "caption": caption[:1024]},
                    files={"video": vf, "thumbnail": tf},
                    timeout=180,
                )
        else:
            resp = requests.post(
                url,
                data={"chat_id": chat_id, "caption": caption[:1024]},
                files={"video": vf},
                timeout=180,
            )

    if resp.ok:
        print("[*] Berhasil terkirim ke Telegram!")
    else:
        print(f"[!] Gagal kirim Telegram: {resp.status_code} {resp.text}")
