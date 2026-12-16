import os, json, time, asyncio, requests, edge_tts, whisper
from PIL import Image, ImageDraw
if not hasattr(Image, "ANTIALIAS"):
    Image.ANTIALIAS = Image.Resampling.LANCZOS

from google import genai
from moviepy.editor import (
    ImageClip, AudioFileClip, CompositeVideoClip,
    TextClip, concatenate_videoclips, CompositeAudioClip
)
import moviepy.audio.fx.all as afx

GEMINI_KEY = os.environ["GEMINI_API_KEY"]
TG_TOKEN = os.environ["TELEGRAM_TOKEN"]
TG_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
TOPIK = os.environ.get("TOPIK_VIDEO", "Kenapa pesawat terbang dicat warna putih")

os.makedirs("temp", exist_ok=True)
client = genai.Client(api_key=GEMINI_KEY)

def kirim_pesan_tg(teks):
    requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data={"chat_id": TG_CHAT_ID, "text": teks})

def kirim_video_tg(path_video, caption):
    with open(path_video, "rb") as f:
        requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendVideo", data={"chat_id": TG_CHAT_ID, "caption": caption}, files={"video": f})

def buat_naskah(topik):
    prompt = f"""
    Buatkan naskah video fakta menarik gaya storytelling cepat (1 menit, sekitar 140 kata total) dalam Bahasa Indonesia tentang: "{topik}".
    Mulai dengan HOOK yang mengejutkan di kalimat pertama (3 detik pertama).
    Bagi naskah menjadi TEPAT 15 segmen pendek (masing-masing 1 kalimat singkat sekitar 8-10 kata).
    Untuk setiap segmen, berikan 1-2 kata kunci pencarian foto dalam Bahasa Inggris (contoh: "airplane sky", "jet engine", "earth atmosphere").
    Kembalikan HANYA format JSON valid tanpa markdown:
    [
      {{"narasi": "Teks kalimat pertama...", "keyword": "commercial airplane sky"}}
    ]
    """
    daftar_model = ["gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.5-flash-lite"]
    for percobaan in range(6):
        model_aktif = daftar_model[percobaan % len(daftar_model)]
        try:
            resp = client.models.generate_content(model=model_aktif, contents=prompt)
            teks_bersih = resp.text.strip().removeprefix("```json").removesuffix("```").strip()
            return json.loads(teks_bersih)
        except Exception as e:
            print(f"Percobaan {percobaan+1} gagal: {e}")
            time.sleep(10)
    raise RuntimeError("Server Gemini penuh.")

async def buat_suara(teks, output_path):
    communicate = edge_tts.Communicate(teks, "id-ID-ArdiNeural", rate="+7%")
    await communicate.save(output_path)

def buat_gambar_cadangan(output_path, indeks):
    warna_list = [(20, 25, 60), (45, 15, 70), (15, 55, 65), (60, 20, 40)]
    w1 = warna_list[indeks % len(warna_list)]
    img = Image.new("RGB", (1080, 1920), w1)
    draw = ImageDraw.Draw(img)
    for y in range(0, 1920, 40):
        draw.line([(0, y), (1080, y + 120)], fill=(255, 255, 255, 15), width=2)
    img.save(output_path)

def ambil_visual(keyword, output_path, indeks):
    headers = {"User-Agent": "ShortsAutoBot/1.0 (contact@example.com)"}
    url = f"https://commons.wikimedia.org/w/api.php?action=query&generator=search&gsrsearch=filetype:bitmap+{requests.utils.quote(keyword)}&gsrnamespace=6&gsrlimit=5&prop=imageinfo&iiprop=url&iiurlwidth=1080&format=json"
    try:
        r = requests.get(url, headers=headers, timeout=20).json()
        pages = r.get("query", {}).get("pages", {})
        for p in pages.values():
            info = p.get("imageinfo", [{}])[0]
            img_url = info.get("thumburl") or info.get("url")
            if img_url and img_url.lower().endswith((".jpg", ".jpeg", ".png")):
                img_data = requests.get(img_url, headers=headers, timeout=25)
                if img_data.status_code == 200 and len(img_data.content) > 5000:
                    with open(output_path, "wb") as f:
                        f.write(img_data.content)
                    im = Image.open(output_path).convert("RGB")
                    rasio = max(1080 / im.width, 1920 / im.height)
                    im = im.resize((int(im.width * rasio), int(im.height * rasio)))
                    kiri = (im.width - 1080) // 2
                    atas = (im.height - 1920) // 2
                    im.crop((kiri, atas, kiri + 1080, atas + 1920)).save(output_path)
                    return
    except Exception as e:
        print(f"Gagal ambil foto untuk {keyword}: {e}")
    buat_gambar_cadangan(output_path, indeks)

async def proses_utama():
    kirim_pesan_tg(f"⏳ Sedang membuat video 1 menit untuk topik:\n{TOPIK}\n\nTunggu sekitar 2-3 menit...")
    segmen_list = buat_naskah(TOPIK)
    klip_video = []

    for i, item in enumerate(segmen_list):
        audio_path, img_path = f"temp/audio_{i}.mp3", f"temp/img_{i}.png"
        await buat_suara(item["narasi"], audio_path)
        ambil_visual(item.get("keyword", TOPIK), img_path, i)

        audio_clip = AudioFileClip(audio_path)
        durasi = audio_clip.duration
        img_clip = (
            ImageClip(img_path)
            .set_duration(durasi)
            .resize(lambda t: 1 + 0.07 * (t / durasi))
            .set_position(("center", "center"))
        )
        klip_video.append(CompositeVideoClip([img_clip], size=(1080, 1920)).set_audio(audio_clip))

    video_mentah = concatenate_videoclips(klip_video, method="compose")
    video_mentah.write_audiofile("temp/full_voice.mp3", logger=None)

    model_whisper = whisper.load_model("base")
    hasil = model_whisper.transcribe("temp/full_voice.mp3", word_timestamps=True)

    klip_subtitle = []
    for seg in hasil["segments"]:
        for w in seg.get("words", []):
            if w["end"] > w["start"]:
                txt = TextClip(
                    w["word"].strip().upper(), fontsize=85, color="yellow",
                    font="font.ttf", stroke_color="black", stroke_width=4
                ).set_position(("center", 1250)).set_start(w["start"]).set_end(w["end"])
                klip_subtitle.append(txt)

    audio_utama = video_mentah.audio
    if os.path.exists("bgm.mp3"):
        bgm = AudioFileClip("bgm.mp3").volumex(0.12)
        bgm = afx.audio_loop(bgm, duration=video_mentah.duration) if bgm.duration < video_mentah.duration else bgm.subclip(0, video_mentah.duration)
        audio_final = CompositeAudioClip([audio_utama, bgm])
    else:
        audio_final = audio_utama

    video_final = CompositeVideoClip([video_mentah] + klip_subtitle).set_audio(audio_final)
    video_final.write_videofile("hasil_shorts.mp4", fps=30, codec="libx264", audio_codec="aac", logger=None)
    kirim_video_tg("hasil_shorts.mp4", f"✅ Video selesai!\nTopik: {TOPIK}")

if __name__ == "__main__":
    asyncio.run(proses_utama())
