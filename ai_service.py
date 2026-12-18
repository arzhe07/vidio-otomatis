import json
import os
import re
import time
from faster_whisper import WhisperModel
from google import genai
from google.genai import types


def transcribe_audio(video_path: str, model_size: str = "small", source_lang: str = ""):
    print(f"[*] Transkripsi audio Faster-Whisper ({model_size})...")
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    kwargs = {"beam_size": 5, "vad_filter": False}
    if source_lang:
        kwargs["language"] = source_lang

    segments, info = model.transcribe(video_path, **kwargs)
    print(f"[*] Bahasa terdeteksi: {info.language} (prob={info.language_probability:.2f})")

    items = [
        {"start": round(s.start, 2), "end": round(s.end, 2), "orig": s.text.strip(), "id": ""}
        for s in segments
        if s.text.strip()
    ]
    return items, info.language


def _parse_json(raw_text: str) -> dict:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return json.loads(cleaned)


def _call_gemini(prompt: str) -> dict | None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("[!] GEMINI_API_KEY kosong, melewati Gemini.")
        return None
    client = genai.Client(api_key=api_key)
    for attempt in range(1, 4):
        try:
            print(f"[*] Memproses via Gemini (percobaan {attempt})...")
            resp = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2,
                ),
            )
            return _parse_json(resp.text or "")
        except Exception as e:
            print(f"[!] Gemini error (percobaan {attempt}): {e}")
            time.sleep(2 * attempt)
    return None


def auto_detect_song(whisper_items: list[dict], raw_title: str, raw_artist: str) -> tuple[str, str]:
    sample_lyrics = " / ".join(it["orig"] for it in whisper_items[:10])
    prompt = (
        "Identifikasi NAMA PENYANYI ASLI dan JUDUL LAGU ASLI dari petunjuk berikut "
        "(ini bisa berupa video cover atau potongan lagu):\n"
        f"- Judul video YouTube: {raw_title or '-'}\n"
        f"- Channel/Uploader: {raw_artist or '-'}\n"
        f"- Potongan lirik yang terdengar: {sample_lyrics or '-'}\n\n"
        "JANGAN terjemahkan nama penyanyi atau judul lagu.\n"
        'Balas HANYA JSON: {"artist": "...", "song_title": "..."}'
    )
    data = _call_gemini(prompt)
    if data:
        artist = str(data.get("artist") or raw_artist).strip()
        title = str(data.get("song_title") or raw_title).strip()
        print(f"[*] Auto-Detect Lagu: {artist} — {title}")
        return title, artist
    return raw_title, raw_artist


def fix_lyrics_and_translate(items: list[dict], detected_lang: str, song_title: str, artist: str):
    if not items:
        return items

    orig_lines = [it["orig"] for it in items]
    need_translate = detected_lang != "id"

    prompt = (
        "Kamu adalah editor dan penerjemah lirik musik profesional.\n"
        f"Lagu: {artist} - {song_title}\n"
        f"Bahasa sumber: {detected_lang}\n"
        f"Berikut {len(orig_lines)} baris lirik hasil transkripsi audio (urutan & timing sudah sesuai video):\n"
        f"{json.dumps(orig_lines, ensure_ascii=False)}\n\n"
        "Tugasmu:\n"
        "1. Koreksi setiap baris agar kata-katanya 100% sesuai LIRIK ASLI lagu tersebut "
        f"(perbaiki salah dengar/typo akibat musik), tetap ikuti bagian yang dinyanyikan ({len(orig_lines)} baris).\n"
        + (
            "2. Terjemahkan setiap baris lirik asli ke Bahasa Indonesia yang natural, "
            "mudah dimengerti orang Indonesia, dan menyentuh (`id`).\n"
            if need_translate
            else "2. Karena sudah Bahasa Indonesia, isi `id` dengan string kosong.\n"
        )
        + 'Balas HANYA JSON: {"lines": [{"orig": "...", "id": "..."}]}'
    )

    data = _call_gemini(prompt)
    if data and isinstance(data.get("lines"), list):
        for i, it in enumerate(items):
            if i < len(data["lines"]) and isinstance(data["lines"][i], dict):
                fixed_orig = str(data["lines"][i].get("orig") or "").strip()
                tr_id = str(data["lines"][i].get("id") or "").strip()
                if fixed_orig:
                    it["orig"] = fixed_orig
                if need_translate:
                    it["id"] = tr_id
        print("[*] Koreksi lirik asli & terjemahan Bahasa Indonesia selesai!")
    return items
