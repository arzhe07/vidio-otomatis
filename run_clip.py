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


def run_cmd(cmd: list[str], desc: str, check: bool = True):
    print(f"[*] {desc}...")
    res = subprocess.run(cmd, capture_output=True, text=True)
    if check and res.returncode != 0:
        print(f"[!] Gagal: {desc}\nSTDERR:\n{res.stderr}", file=sys.stderr)
        sys.exit(res.returncode)
    return res


def download_via_cobalt(url: str, out_mp4: str) -> bool:
    print("[*] yt-dlp terblokir, mencoba fallback YouTube downloader via Cobalt API...")
    cobalt_instances = [
        "https://api.cobalt.tools/",
    ]
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0",
    }
    payload = {
        "url": url,
        "videoQuality": "720",
        "filenameStyle": "basic",
    }
    for api_url in cobalt_instances:
        try:
            resp = requests.post(api_url, json=payload, headers=headers, timeout=30)
            if not resp.ok:
                print(f"[!] Cobalt ({api_url}) status {resp.status_code}: {resp.text[:200]}")
                continue
            data = resp.json()
            dl_url = data.get("url")
            if dl_url:
                print("[*] Link download didapat dari Cobalt, mengunduh video...")
                with requests.get(dl_url, stream=True, timeout=180) as r:
                    r.raise_for_status()
                    with open(out_mp4, "wb") as f:
                        for chunk in r.iter_content(chunk_size=1024 * 1024):
                            if chunk:
                                f.write(chunk)
                if os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 10000:
                    print("[*] Download via Cobalt berhasil!")
                    return True
        except Exception as e:
            print(f"[!] Error Cobalt ({api_url}): {e}")
    return False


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

    print(f"[!] yt-dlp gagal:\n{res.stderr[:800]}")
    if download_via_cobalt(url, raw_mp4):
        return

    print(
        "[!] Semua metode download YouTube gagal. Pastikan YT_COOKIES masih aktif atau gunakan link lain.",
        file=sys.stderr,
    )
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

        print(f"[*] Auto-Clip Heatmap ditemukan! Puncak di {peak_mid:.1f}s -> potong {start:.1f}s s/d {end:.1f}s")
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
    print(f"[*] Transkripsi audio dengan Faster-Whisper ({model_size})...")
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    kwargs = {
        "beam_size": 5,
        "vad_filter": False,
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


def gemini_pick_best_clip(items: list[dict], total_duration: float):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not items or total_duration <= 35:
        return None, None

    client = genai.Client(api_key=api_key)
    transcript_lines = [
        f"[{it['start']}s - {it['end']}s] {it['orig']}" for it in items
    ]
    prompt = (
        "Berikut transkrip lirik lagu lengkap dengan timestamp. "
        "Pilih SATU potongan paling menyentuh, puitis, dan bikin merenung "
        "dengan durasi antara 20 sampai 35 detik. "
        'Kembalikan HANYA JSON objek seperti: {"start": 15.0, "end": 45.0}\n\n'
        + "\n".join(transcript_lines)
    )

    for attempt in range(1, 3):
        try:
            print(f"[*] Fallback Auto-Clip: meminta Gemini memilih lirik terbaik (percobaan {attempt})...")
            resp = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2,
                ),
            )
            data = json.loads(resp.text)
            s = max(0.0, float(data.get("start", 0)))
            e = min(total_duration, float(data.get("end", s + 30)))
            if 10.0 <= (e - s) <= 50.0:
                print(f"[*] Gemini memilih klip: {s:.1f}s s/d {e:.1f}s")
                return s, e
        except Exception as err:
            print(f"[!] Error Gemini pick clip: {err}")
            time.sleep(3 * attempt)
    return None, None


def fix_lyrics_translate_and_hook(
    items: list[dict],
    detected_lang: str,
    user_title: str,
    video_title: str = "",
):
    if not items:
        return items, user_title

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("[!] GEMINI_API_KEY tidak ditemukan. Melewati koreksi lirik, terjemahan & auto-hook.")
        for it in items:
            it["id"] = ""
        return items, user_title

    client = genai.Client(api_key=api_key)
    raw_lines = [it["orig"] for it in items]
    need_translate = detected_lang != "id"

    prompt = (
        "Kamu adalah editor konten kutipan musik/renungan untuk TikTok & Reels.\n"
        f"Judul video sumber (untuk referensi lagu): {video_title or 'Tidak diketahui'}\n"
        f"Bahasa terdeteksi: {detected_lang}\n"
        f"Berikut {len(raw_lines)} baris hasil transkripsi audio (bisa mengandung salah dengar karena musik):\n"
        f"{json.dumps(raw_lines, ensure_ascii=False)}\n\n"
        "Tugas:\n"
        "1. Koreksi setiap baris menjadi LIRIK ASLI yang benar sesuai lagu dan ejaan bahasa aslinya. "
        f"Masukkan ke array `original_lyrics` dengan jumlah elemen SAMA PERSIS ({len(raw_lines)} elemen).\n"
        + (
            "2. Karena bahasa bukan Bahasa Indonesia, terjemahkan setiap baris lirik asli yang sudah dikoreksi "
            "ke Bahasa Indonesia yang alami, puitis, dan menyentuh (membuat pembaca merenung). "
            f"Masukkan ke array `translations` dengan jumlah elemen SAMA PERSIS ({len(raw_lines)} elemen).\n"
            if need_translate
            else f"2. Karena sudah Bahasa Indonesia, isi `translations` dengan array string kosong sebanyak {len(raw_lines)}.\n"
        )
        + "3. Buat 1 kalimat judul hook pendek (maksimal 8 kata) yang memancing penonton merenung sesuai makna lirik di atas.\n"
        'Kembalikan HANYA JSON objek:\n'
        '{"hook": "...", "original_lyrics": ["...", "..."], "translations": ["...", "..."]}'
    )

    for attempt in range(1, 4):
        try:
            print(f"[*] Mengoreksi lirik asli, menerjemahkan & membuat hook via Gemini (percobaan {attempt})...")
            resp = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.3,
                ),
            )
            data = json.loads(resp.text)
            hook = str(data.get("hook", "")).strip()
            orig_fixed = data.get("original_lyrics", [])
            translations = data.get("translations", [])

            if isinstance(orig_fixed, list) and len(orig_fixed) == len(items):
                for it, fixed_line in zip(items, orig_fixed):
                    txt = str(fixed_line).strip()
                    if txt:
                        it["orig"] = txt

            if need_translate and isinstance(translations, list) and len(translations) == len(items):
                for it, tr in zip(items, translations):
                    it["id"] = str(tr).strip()
            else:
                for it in items:
                    it["id"] = ""

            final_title = user_title.strip() or hook
            return items, final_title
        except Exception as e:
            err = str(e)
            print(f"[!] Error Gemini API: {err}")
            if "429" in err or "503" in err or "UNAVAILABLE" in err:
                time.sleep(4 * attempt)
            else:
                break

    for it in items:
        it["id"] = ""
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
    header = """[Script Info]
Title: Reflective Dual Subtitle Music Quote
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Orig,DejaVu Sans,50,&H00FFFFFF,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,3,3,2,80,80,615,1
Style: Indo,DejaVu Sans,42,&H0082E0FF,&H000000FF,&H00000000,&H90000000,0,-1,0,0,100,100,0.5,0,1,2,3,2,80,80,530,1
Style: Header,DejaVu Sans,38,&H00E8E8E8,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,2,2,8,70,70,210,1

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
    dur = max(1.0, get_video_duration(input_mp4))
    flip_filter = "hflip," if flip else ""
    filter_complex = (
        # 1. Background blur gelap hangat (moody)
        f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920,boxblur=30:6,eq=brightness=-0.38:saturation=0.68:contrast=1.06[bg];"
        # 2. Kartu video tengah + color grading sinematik + film grain tipis + bingkai emas halus
        f"[0:v]{flip_filter}scale=900:-2,"
        f"eq=contrast=1.10:saturation=0.88:brightness=-0.03,"
        f"noise=alls=6:allf=t+u,"
        f"pad=iw+12:ih+12:6:6:color=0xFFE082@0.45[fg];"
        # 3. Audio waveform lembut di bagian bawah
        f"[0:a]showwaves=s=860x85:mode=cline:colors=0xFFE082@0.82:rate=30[wave];"
        # 4. Gabungkan background + kartu video tengah
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2-180[v1];"
        # 5. Dark glass panel di area subtitle & garis aksen header
        f"[v1]drawbox=x=70:y=1180:w=940:h=250:color=black@0.35:t=fill,"
        f"drawbox=x=380:y=290:w=320:h=3:color=0xFFE082@0.65:t=fill,"
        # 6. Progress bar berjalan otomatis sesuai durasi klip
        f"drawbox=x=110:y=1475:w=860:h=5:color=white@0.20:t=fill,"
        f"drawbox=x=110:y=1475:w='860*min(t/{dur:.2f},1)':h=5:color=0xFFE082@0.95:t=fill[v2];"
        # 7. Tempel waveform di bawah progress bar
        f"[v2][wave]overlay=(W-w)/2:1515[v3];"
        # 8. Vignette sinematik + bakar dual subtitle
        f"[v3]vignette=angle=PI/4,ass={ass_path}[outv]"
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
    run_cmd(cmd, "Render video 9:16 gaya pemutar musik sinematik + anti-copyright + dual subtitle")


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
    total_dur = get_video_duration(raw_mp4)

    if args.start or args.end:
        trim_video(raw_mp4, args.start, args.end, trimmed_mp4)
        items, detected_lang = transcribe_audio(trimmed_mp4, args.model, args.lang)
    else:
        s_auto, e_auto = find_most_replayed_segment(info_json, clip_len=30.0)
        if s_auto is not None and e_auto is not None:
            trim_video(raw_mp4, s_auto, e_auto, trimmed_mp4)
            items, detected_lang = transcribe_audio(trimmed_mp4, args.model, args.lang)
        else:
            print("[*] Tidak ada data Most Replayed, beralih ke Fallback Auto-Clip Gemini...")
            full_items, detected_lang = transcribe_audio(raw_mp4, args.model, args.lang)
            s_gem, e_gem = gemini_pick_best_clip(full_items, total_dur)
            if s_gem is not None and e_gem is not None:
                trim_video(raw_mp4, s_gem, e_gem, trimmed_mp4)
                items, detected_lang = transcribe_audio(trimmed_mp4, args.model, detected_lang)
            else:
                trim_video(raw_mp4, "", "", trimmed_mp4)
                items = full_items

    items, final_title = fix_lyrics_translate_and_hook(
        items, detected_lang, args.title, video_title=video_title
    )
    build_ass(items, ass_path, final_title)
    render_anti_copyright(trimmed_mp4, ass_path, output_mp4, flip=args.flip)

    caption = f"✅ Selesai!\n{final_title}\n\nSumber: {args.url}"
    send_telegram(output_mp4, caption)


if __name__ == "__main__":
    main()
