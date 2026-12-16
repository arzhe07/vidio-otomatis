import os, json, time, asyncio, requests, edge_tts, whisper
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
    Untuk setiap segmen, buatkan prompt gambar bahasa Inggris bergaya animasi 3D Pixar-style yang konsisten.
    Kembalikan HANYA format JSON valid tanpa markdown:
    [
      {{"narasi": "Teks kalimat pertama...", "visual": "3D stylized Pixar animation of an airplane in bright sky, vibrant lighting, vertical 9:16, no text"}}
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
            print(f"Percobaan {percobaan+1} ({model_aktif}) gagal: {e}. Mencoba ulang dalam 10 detik...")
            time.sleep(10)
    raise RuntimeError("Semua model Gemini sedang penuh setelah 6 kali percobaan.")

async def buat_suara(teks, output_path):
    communicate = edge_tts.Communicate(teks, "id-ID-ArdiNeural", rate="+7%")
    await communicate.save(output_path)

def unduh_gambar(prompt_visual, output_path, seed):
    style = ", 3D animation style, cinematic lighting, vibrant colors, high detail, vertical 9:16, no text, no watermark"
    full_prompt = requests.utils.quote(prompt_visual + style)
    url = f"https://image.pollinations.ai/prompt/{full_prompt}?width=1080&height=1920&seed={seed}&nologo=true"
    for _ in range(3):
        try:
            r = requests.get(url, timeout=60)
            if r.status_code == 200 and len(r.content) > 1000:
                with open(output_path, "wb") as f:
                    f.write(r.content)
                return
        except Exception:
            pass
        time.sleep(5)

async def proses_utama():
    kirim_pesan_tg(f"⏳ Sedang membuat video 1 menit untuk topik:\n{TOPIK}\n\nTunggu sekitar 3-4 menit...")
    segmen_list = buat_naskah(TOPIK)
    klip_video = []

    for i, item in enumerate(segmen_list):
        audio_path, img_path = f"temp/audio_{i}.mp3", f"temp/img_{i}.png"
        await buat_suara(item["narasi"], audio_path)
        unduh_gambar(item["visual"], img_path, seed=100 + i)

        audio_clip = AudioFileClip(audio_path)
        durasi = audio_clip.duration
        img_clip = (
            ImageClip(img_path)
            .set_duration(durasi)
            .resize(lambda t: 1 + 0.06 * (t / durasi))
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
