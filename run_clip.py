import argparse
import json
import os
import subprocess
import sys
import time
import requests
from faster_whisper import WhisperModel
from google import genai
from google.genai import types


def run_cmd(cmd: list[str], desc: str):
    print(f"[*] {desc}...")
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(f"[!] Gagal: {desc}\nSTDERR:\n{res.stderr}", file=sys.stderr)
        sys.exit(res.returncode)
    return res


def download_and_trim(url: str, start: str, end: str, out_mp4: str):
    raw_mp4 = "temp_raw.mp4"
    dl_cmd = [
        "yt-dlp",
        "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/b",
        "--merge-output-format", "mp4",
        "--no-playlist",
        "-o", raw_mp4,
        url,
    ]
    run_cmd(dl_cmd, "Download video sumber via yt-dlp")

    trim_cmd = ["ffmpeg", "-y", "-i", raw_mp4]
    if start:
        trim_cmd += ["-ss", start]
    if end:
        trim_cmd += ["-to", end]
    trim_cmd += [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-c:a", "aac", "-b:a", "192k",
        out_mp4,
    ]
    run_cmd(trim_cmd, "Memotong durasi klip & normalisasi format")
    if os.path.exists(raw_mp4):
        os.remove(raw_mp4)


def transcribe_audio(video_path: str, model_size: str = "small", source_lang: str = ""):
    print(f"[*] Transkripsi audio dengan Faster-Whisper ({model_size})...")
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    kwargs = {
        "beam_size": 5,
        "vad_filter": False,  # False agar vokal panjang/bernyanyi tidak terpotong
    }
    if source_lang:
        kwargs["language"] = source_lang

    segments, info = model.transcribe(video_path, **kwargs)
    print(f"[*] Bahasa terdeteksi: {info.language} (prob={info.language_probability:.2f})")

    items = []
    for seg in segments:
        text = seg.text.strip()
        if text:
            items.append({
                "start": round(seg.start, 2),
                "end": round(seg.end, 2),
                "orig": text,
            })
    return items, info.language


def translate_to_id(items: list[dict], detected_lang: str) -> list[dict]:
    if not items:
        return items
    if detected_lang == "id":
        for it in items:
            it["id"] = ""
        return items

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("[!] GEMINI_API_KEY tidak ditemukan. Melewati terjemahan Indonesia.")
        for it in items:
            it["id"] = ""
        return items

    client = genai.Client(api_key=api_key)
    orig_lines = [it["orig"] for it in items]

    prompt = (
        "Terjemahkan setiap baris lirik atau kutipan lagu berikut ke Bahasa Indonesia "
        "yang alami, puitis, dan menyentuh (bukan terjemahan kaku kata per kata). "
        "Kembalikan HANYA JSON array berisi string dengan jumlah elemen yang SAMA PERSIS "
        f"({len(orig_lines)} elemen).\n\n"
        f"Input:\n{json.dumps(orig_lines, ensure_ascii=False)}"
    )

    for attempt in range(1, 4):
        try:
            print(f"[*] Menerjemahkan {len(orig_lines)} baris ke Indonesia (percobaan {attempt})...")
            resp = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.3,
                ),
            )
            translated = json.loads(resp.text)
            if isinstance(translated, list) and len(translated) == len(items):
                for it, tr in zip(items, translated):
                    it["id"] = str(tr).strip()
                return items
            else:
                print("[!] Jumlah baris terjemahan tidak sesuai, mengulang...")
        except Exception as e:
            err = str(e)
            print(f"[!] Error Gemini API: {err}")
            if "429" in err or "503" in err or "UNAVAILABLE" in err:
                time.sleep(4 * attempt)
            else:
                break

    for it in items:
        it["id"] = ""
    return items


def fmt_ass_time(sec: float) -> str:
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_ass(items: list[dict], ass_path: str, title: str = ""):
    header = """[Script Info]
Title: Dual Subtitle Music Quote
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Orig,DejaVu Sans,54,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,60,60,650,1
Style: Indo,DejaVu Sans,44,&H0080E5FF,&H000000FF,&H00000000,&H80000000,0,-1,0,0,100,100,0,0,1,3,2,2,60,60,570,1
Style: Header,DejaVu Sans,36,&H00E0E0E0,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,2,1,8,40,40,220,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]

    if title and items:
        end_all = fmt_ass_time(max(it["end"] for it in items) + 1.0)
        safe_title = title.replace("{", "").replace("}", "")
        lines.append(f"Dialogue: 0,0:00:00.00,{end_all},Header,,0,0,0,,{safe_title}")

    for it in items:
        s = fmt_ass_time(it["start"])
        e = fmt_ass_time(it["end"])
        orig_txt = it["orig"].replace("\n", " ").replace("{", "").replace("}", "")
        lines.append(f"Dialogue: 1,{s},{e},Orig,,0,0,0,,{orig_txt}")
        if it.get("id"):
            id_txt = it["id"].replace("\n", " ").replace("{", "").replace("}", "")
            lines.append(f"Dialogue: 1,{s},{e},Indo,,0,0,0,,{id_txt}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"[*] File dual subtitle dibuat: {ass_path}")


def render_anti_copyright(input_mp4: str, ass_path: str, output_mp4: str, flip: bool = False):
    flip_filter = "hflip," if flip else ""
    filter_complex = (
        f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920,boxblur=25:5,eq=brightness=-0.28:saturation=0.8[bg];"
        f"[0:v]{flip_filter}scale=940:-2,"
        f"eq=contrast=1.08:saturation=0.92:brightness=-0.02,"
        f"noise=alls=5:allf=t+u[fg];"
        f"[0:a]showwaves=s=940x110:mode=cline:colors=white@0.85:rate=30[wave];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2-140[v1];"
        f"[v1][wave]overlay=(W-w)/2:1420[v2];"
        f"[v2]ass={ass_path}[outv]"
    )

    cmd = [
        "ffmpeg", "-y",
        "-i", input_mp4,
        "-filter_complex", filter_complex,
        "-map", "[outv]",
        "-map", "0:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        output_mp4,
    ]
    run_cmd(cmd, "Render video 9:16 + visual anti-copyright + dual subtitle")


def send_telegram(video_path: str, caption: str):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[*] Token/Chat ID Telegram tidak diset, lewati kirim Telegram.")
        return

    print("[*] Mengirim video hasil ke Telegram...")
    url = f"https://api.telegram.org/bot{token}/sendVideo"
    with open(video_path, "rb") as vf:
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True, help="Link video sumber")
    parser.add_argument("--start", default="", help="Waktu mulai (misal 00:15)")
    parser.add_argument("--end", default="", help="Waktu selesai (misal 00:45)")
    parser.add_argument("--title", default="", help="Judul kecil di atas video")
    parser.add_argument("--lang", default="", help="Kode bahasa asli (misal en, ja, ko)")
    parser.add_argument("--model", default="small", help="Ukuran model Whisper (base/small)")
    parser.add_argument("--flip", action="store_true", help="Balik video horizontal (hflip)")
    args = parser.parse_args()

    trimmed_mp4 = "temp_trimmed.mp4"
    ass_path = "dual_sub.ass"
    output_mp4 = "final_music_quote.mp4"

    download_and_trim(args.url, args.start, args.end, trimmed_mp4)
    items, detected_lang = transcribe_audio(trimmed_mp4, args.model, args.lang)
    items = translate_to_id(items, detected_lang)
    build_ass(items, ass_path, args.title)
    render_anti_copyright(trimmed_mp4, ass_path, output_mp4, flip=args.flip)

    caption = f"✅ Selesai!\n{args.title or args.url}"
    send_telegram(output_mp4, caption)


if __name__ == "__main__":
    main()
