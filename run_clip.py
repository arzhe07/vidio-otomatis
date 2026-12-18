import argparse
import json
import os
import re
import subprocess
import sys
import time
import requests
from faster_whisper import WhisperModel
from google import genai
from google.genai import types

try:
    import syncedlyrics
except ImportError:
    syncedlyrics = None


def run_cmd(cmd: list[str], desc: str, check: bool = True):
    print(f"[*] {desc}...")
    res = subprocess.run(cmd, capture_output=True, text=True)
    if check and res.returncode != 0:
        print(f"[!] Gagal: {desc}\nSTDERR:\n{res.stderr}", file=sys.stderr)
        sys.exit(res.returncode)
    return res


def download_video_and_info(url: str, raw_mp4: str, info_json: str):
    use_cookies = os.path.exists("cookies.txt") and os.path.getsize("cookies.txt") > 0
    dl_cmd = [
        "yt-dlp",
        "-f", "bv*[height<=1080]+ba/b[height<=1080]/best",
        "--merge-output-format", "mp4",
        "--no-playlist",
        "--write-info-json",
        "--js-runtimes", "node",
        "-o", "temp_raw.%(ext)s",
    ]
    if use_cookies:
        print("[*] Menggunakan cookies.txt untuk autentikasi YouTube...")
        dl_cmd += ["--cookies", "cookies.txt"]
    else:
        dl_cmd += ["--extractor-args", "youtube:player_client=android,web"]

    dl_cmd.append(url)
    res = run_cmd(dl_cmd, "Download video sumber & metadata YouTube via yt-dlp", check=False)
    if res.returncode == 0 and os.path.exists(raw_mp4):
        return

    print(f"[!] yt-dlp gagal:\n{res.stderr[:800]}", file=sys.stderr)
    sys.exit(1)


def get_video_title_from_info(info_json_path: str) -> str:
    if not os.path.exists(info_json_path):
        return ""
    try:
        with open(info_json_path, "r", encoding="utf-8") as f:
            info = json.load(f)
        return str(info.get("title") or "").strip()
    except Exception:
        return ""


def clean_song_query(video_title: str) -> str:
    """Bersihkan judul YouTube dari kata sampah agar pencarian lirik akurat."""
    q = re.sub(r"\[.*?\]|\(.*?\)", " ", video_title)
    junk = [
        r"\bofficial\s*(music)?\s*video\b",
        r"\blyrics?\b",
        r"\bhd\b|\b4k\b|\bmv\b|\blive\b|\bcover\b",
        r"\bshort[s]?\b|\bft\.?\b|\bfeat\.?\b",
    ]
    for pat in junk:
        q = re.sub(pat, " ", q, flags=re.IGNORECASE)
    q = re.sub(r"\s+", " ", q).strip(" -|")
    return q


def fetch_official_lrc(song_query: str) -> list[dict]:
    """Ambil lirik asli tersinkronisasi (.lrc) dari LRCLIB / syncedlyrics."""
    if not syncedlyrics or not song_query:
        return []
    print(f"[*] Mencari lirik asli tersinkronisasi untuk: '{song_query}'...")
    try:
        lrc_text = syncedlyrics.search(song_query, synced_only=True)
        if not lrc_text:
            return []
        pattern = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\](.*)")
        raw_entries = []
        for line in lrc_text.splitlines():
            m = pattern.match(line.strip())
            if m:
                sec = int(m.group(1)) * 60 + float(m.group(2))
                txt = m.group(3).strip()
                if txt:
                    raw_entries.append((sec, txt))
        if not raw_entries:
            return []
        items = []
        for i, (s, txt) in enumerate(raw_entries):
            e = raw_entries[i + 1][0] if i + 1 < len(raw_entries) else s + 4.0
            if e - s > 7.0:
                e = s + 6.0
            items.append({"start": round(s, 2), "end": round(e, 2), "orig": txt, "id": ""})
        print(f"[*] Lirik asli (.lrc) ditemukan! Total {len(items)} baris.")
        return items
    except Exception as e:
        print(f"[!] Gagal mencari lirik asli: {e}")
        return []


def slice_lrc_for_clip(lrc_items: list[dict], clip_start: float, clip_end: float) -> list[dict]:
    """Ambil baris lirik asli yang masuk ke dalam rentang klip yang dipotong."""
    sliced = []
    for it in lrc_items:
        if it["end"] > clip_start and it["start"] < clip_end:
            new_s = max(0.0, it["start"] - clip_start)
            new_e = min(clip_end - clip_start, it["end"] - clip_start)
            if new_e - new_s >= 0.4:
                sliced.append({
                    "start": round(new_s, 2),
                    "end": round(new_e, 2),
                    "orig": it["orig"],
                    "id": "",
                })
    return sliced


def get_video_duration(path: str) -> float:
    res = run_cmd(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            path,
        ],
        "Membaca durasi video",
        check=False,
    )
    try:
        return float(res.stdout.strip())
    except Exception:
        return 0.0


def find_most_replayed_segment(info_json_path: str, clip_len: float = 30.0):
    if not os.path.exists(info_json_path):
        return None, None
    try:
        with open(info_json_path, "r", encoding="utf-8") as f:
            info = json.load(f)
        heatmap = info.get("heatmap")
        duration = float(info.get("duration") or 0)
        if not heatmap or not isinstance(heatmap, list) or duration <= clip_len:
            return None, None

        peak = max(heatmap, key=lambda x: x.get("value", 0))
        peak_start = float(peak.get("start_time", 0))
        peak_end = float(peak.get("end_time", peak_start))
        peak_mid = (peak_start + peak_end) / 2.0

        start = max(0.0, peak_mid - 10.0)
        end = start + clip_len
        if end > duration:
            end = duration
            start = max(0.0, end - clip_len)

        print(f"[*] Auto-Clip Heatmap: puncak {peak_mid:.1f}s -> potong {start:.1f}s s/d {end:.1f}s")
        return start, end
    except Exception as e:
        print(f"[!] Gagal membaca heatmap: {e}")
        return None, None


def trim_video(raw_mp4: str, start: float | str, end: float | str, out_mp4: str):
    cmd = ["ffmpeg", "-y", "-i", raw_mp4]
    if start not in ("", None):
        cmd += ["-ss", str(start)]
    if end not in ("", None):
        cmd += ["-to", str(end)]
    cmd += [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-c:a", "aac", "-b:a", "192k",
        out_mp4,
    ]
    run_cmd(cmd, f"Memotong video ({start or 'awal'} -> {end or 'akhir'})")


def transcribe_audio(video_path: str, model_size: str = "small", source_lang: str = ""):
    print(f"[*] Fallback transkripsi Faster-Whisper ({model_size})...")
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    kwargs = {"beam_size": 5, "vad_filter": False}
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
                "id": "",
            })
    return items, info.language


def parse_ai_json(raw_text: str) -> dict:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return json.loads(cleaned)


def translate_with_gemini(prompt: str) -> dict | None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("[!] GEMINI_API_KEY kosong, melewati Gemini.")
        return None
    client = genai.Client(api_key=api_key)
    for attempt in range(1, 3):
        try:
            print(f"[*] Menerjemahkan via Gemini (percobaan {attempt})...")
            resp = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.25,
                ),
            )
            return parse_ai_json(resp.text or "")
        except Exception as e:
            print(f"[!] Gemini error (percobaan {attempt}): {e}")
            time.sleep(2 * attempt)
    return None


def translate_with_kimi(prompt: str) -> dict | None:
    api_key = os.environ.get("KIMI_API_KEY", "").strip()
    if not api_key:
        print("[!] KIMI_API_KEY tidak diset, melewati fallback Kimi.")
        return None
    print("[*] Fallback: menerjemahkan via Kimi (Moonshot API)...")
    try:
        resp = requests.post(
            "[https://api.moonshot.cn/v1/chat/completions](https://api.moonshot.cn/v1/chat/completions)",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": "moonshot-v1-8k",
                "messages": [
                    {"role": "system", "content": "Kamu hanya mengembalikan JSON valid tanpa teks tambahan."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.3,
            },
            timeout=45,
        )
        if not resp.ok:
            print(f"[!] Kimi HTTP {resp.status_code}: {resp.text[:300]}")
            return None
        content = resp.json()["choices"][0]["message"]["content"]
        return parse_ai_json(content)
    except Exception as e:
        print(f"[!] Kimi error: {e}")
        return None


def apply_translation_and_hook(items: list[dict], detected_lang: str, user_title: str, video_title: str):
    if not items:
        return items, user_title

    orig_lines = [it["orig"] for it in items]
    need_translate = detected_lang != "id"

    prompt = (
        "Kamu penerjemah lirik lagu profesional untuk penonton Indonesia.\n"
        f"Judul lagu/video: {video_title or '-'}\n"
        f"Bahasa sumber: {detected_lang}\n"
        f"Baris lirik asli ({len(orig_lines)} baris):\n"
        f"{json.dumps(orig_lines, ensure_ascii=False)}\n\n"
        "Tugas:\n"
        + (
            "1. Terjemahkan setiap baris ke Bahasa Indonesia yang MUDAH DIMENGERTI orang Indonesia, "
            "natural, puitis, dan menyentuh (simpan di array `translations` dengan jumlah elemen SAMA PERSIS).\n"
            if need_translate
            else "1. Karena sudah Bahasa Indonesia, isi `translations` dengan array string kosong sejumlah baris.\n"
        )
        + "2. Buat 1 kalimat judul hook pendek (maks 7 kata) yang elegan & bikin merenung (simpan di `hook`).\n"
        'Balas HANYA JSON: {"hook": "...", "translations": ["...", "..."]}'
    )

    data = translate_with_gemini(prompt)
    if not data:
        data = translate_with_kimi(prompt)

    if data:
        hook = str(data.get("hook", "")).strip()
        trs = data.get("translations", [])
        if need_translate and isinstance(trs, list):
            for i, it in enumerate(items):
                if i < len(trs):
                    it["id"] = str(trs[i]).strip()
            print("[*] Terjemahan Bahasa Indonesia berhasil diterapkan!")
        return items, (user_title.strip() or hook)

    print("[!] PERINGATAN: Gemini & Kimi sama-sama gagal menerjemahkan.")
    return items, user_title


def fmt_ass_time(sec: float) -> str:
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_ass(items: list[dict], ass_path: str, title: str = ""):
    # Putih bersih: &H00FFFFFF
    # Krem hangat lembut (#F5E6C8 -> BGR C8E6F5): &H00C8E6F5
    header = """[Script Info]
Title: Aesthetic Dual Subtitle
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Orig,DejaVu Sans,46,&H00FFFFFF,&H000000FF,&H70000000,&H50000000,-1,0,0,0,100,100,0.4,0,1,1.2,2,2,85,85,375,1
Style: Indo,DejaVu Sans,38,&H00C8E6F5,&H000000FF,&H70000000,&H50000000,0,-1,0,0,100,100,0.2,0,1,1.0,2,2,85,85,295,1
Style: Header,DejaVu Sans,32,&H28FFFFFF,&H000000FF,&H70000000,&H50000000,0,0,0,0,100,100,1.4,0,1,1.0,1,8,85,85,180,1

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


def render_aesthetic_video(input_mp4: str, ass_path: str, output_mp4: str, flip: bool = False):
    dur = max(1.0, get_video_duration(input_mp4))
    flip_filter = "hflip," if flip else ""

    # 1. Crop tipis 8% di tiap tepi video asli untuk menghilangkan watermark/logo TV
    # 2. Latar belakang ambient blur gelap lembut (anti-claim & estetik)
    # 3. Kartu video utama di tengah dengan padding tipis halus (hanya memperindah layout)
    # 4. Progress bar super tipis 2px di bawah kartu + dual subtitle elegan
    filter_complex = (
        f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920,boxblur=36:8,eq=brightness=-0.38:saturation=0.65:contrast=1.04[bg];"
        f"[0:v]{flip_filter}crop=iw*0.86:ih*0.86:iw*0.07:ih*0.07,"
        f"scale=940:-2,"
        f"eq=contrast=1.07:saturation=0.88:brightness=-0.04,"
        f"noise=alls=4:allf=t+u,"
        f"pad=iw+8:ih+8:4:4:color=white@0.14[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2-90[v1];"
        f"[v1]vignette=angle=PI/3.8,"
        f"drawbox=x=120:y=1735:w=840:h=2:color=white@0.20:t=fill,"
        f"drawbox=x=120:y=1735:w='840*min(t/{dur:.2f},1)':h=2:color=white@0.88:t=fill,"
        f"ass={ass_path}[outv]"
    )

    cmd = [
        "ffmpeg", "-y",
        "-i", input_mp4,
        "-filter_complex", filter_complex,
        "-map", "[outv]",
        "-map", "0:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        output_mp4,
    ]
    run_cmd(cmd, "Render video 9:16 frame aesthetic + hapus watermark + dual subtitle")


def send_telegram(video_path: str, caption: str):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[*] Token/Chat ID Telegram tidak diset, lewati kirim Telegram.")
        return

    print("[*] Mengirim video hasil ke Telegram...")
    url = f"[https://api.telegram.org/bot](https://api.telegram.org/bot){token}/sendVideo"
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
    parser.add_argument("--url", required=True, help="Link video sumber YouTube/dll")
    parser.add_argument("--start", default="", help="Waktu mulai (opsional, kosong = auto-clip)")
    parser.add_argument("--end", default="", help="Waktu selesai (opsional, kosong = auto-clip)")
    parser.add_argument("--title", default="", help="Judul hook (opsional, kosong = auto-hook AI)")
    parser.add_argument("--lang", default="", help="Kode bahasa asli (kosong = auto)")
    parser.add_argument("--model", default="small", help="Ukuran model Whisper (base/small)")
    parser.add_argument("--flip", action="store_true", help="Balik video horizontal (hflip)")
    args = parser.parse_args()

    raw_mp4 = "temp_raw.mp4"
    info_json = "temp_raw.info.json"
    trimmed_mp4 = "temp_trimmed.mp4"
    ass_path = "dual_sub.ass"
    output_mp4 = "final_music_quote.mp4"

    download_video_and_info(args.url, raw_mp4, info_json)
    video_title = get_video_title_from_info(info_json)
    song_query = clean_song_query(video_title)
    total_dur = get_video_duration(raw_mp4)

    # Tentukan rentang waktu potong (clip_start, clip_end)
    if args.start or args.end:
        clip_start_str = args.start or "0"
        clip_end_str = args.end or str(total_dur)
        trim_video(raw_mp4, clip_start_str, clip_end_str, trimmed_mp4)
        clip_dur = get_video_duration(trimmed_mp4)
        try:
            clip_start_sec = float(clip_start_str)
        except Exception:
            clip_start_sec = 0.0
        clip_end_sec = clip_start_sec + clip_dur
    else:
        s_auto, e_auto = find_most_replayed_segment(info_json, clip_len=30.0)
        if s_auto is not None and e_auto is not None:
            clip_start_sec, clip_end_sec = s_auto, e_auto
            trim_video(raw_mp4, s_auto, e_auto, trimmed_mp4)
        else:
            clip_start_sec, clip_end_sec = 0.0, min(total_dur, 35.0)
            trim_video(raw_mp4, clip_start_sec, clip_end_sec, trimmed_mp4)

    # 1. Coba ambil lirik asli tersinkronisasi (.lrc) dulu
    official_lrc = fetch_official_lrc(song_query)
    items = slice_lrc_for_clip(official_lrc, clip_start_sec, clip_end_sec) if official_lrc else []
    detected_lang = args.lang or "auto"

    # 2. Jika lirik asli tidak ditemukan di LRCLIB, fallback ke Whisper
    if not items:
        print("[*] Lirik asli tidak ditemukan di rentang ini, beralih ke Faster-Whisper...")
        items, detected_lang = transcribe_audio(trimmed_mp4, args.model, args.lang)

    # 3. Terjemahkan ke Bahasa Indonesia (Gemini -> fallback Kimi)
    items, final_title = apply_translation_and_hook(items, detected_lang, args.title, video_title)

    # 4. Buat ASS & Render frame aesthetic tanpa watermark
    build_ass(items, ass_path, final_title)
    render_aesthetic_video(trimmed_mp4, ass_path, output_mp4, flip=args.flip)

    caption = f"✅ Selesai!\n{final_title}\n\nSumber: {args.url}"
    send_telegram(output_mp4, caption)


if __name__ == "__main__":
    main()
