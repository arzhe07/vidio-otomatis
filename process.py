import os, subprocess, json, requests, re, base64
import google.generativeai as genai

GEMINI_KEY = os.environ['GEMINI_KEY']
TG_TOKEN = os.environ['TG_TOKEN']
TG_CHAT = os.environ['TG_CHAT']

genai.configure(api_key=GEMINI_KEY)

def download(url, out):
    subprocess.run(['yt-dlp', '-f', 'best[height<=720]/best', '-o', out, url], check=True, capture_output=True)

def to_audio(inp, out):
    subprocess.run(['ffmpeg', '-i', inp, '-ar', '16000', '-ac', '1', '-y', out], check=True, capture_output=True)

def transcribe(wav_path):
    with open(wav_path, 'rb') as f:
        data = base64.b64encode(f.read()).decode()
    url = f'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={GEMINI_KEY}'
    payload = {
        'contents': [{'parts': [
            {'inline_data': {'mime_type': 'audio/wav', 'data': data}},
            {'text': 'Transkrip audio ini. Berikan HANYA JSON array: [{"t":"teks","s":0.0,"e":1.0},...]. s=start detik, e=end detik. Tanpa teks lain.'}
        ]}]
    }
    r = requests.post(url, json=payload, timeout=120)
    txt = r.json()['candidates'][0]['content']['parts'][0]['text']
    m = re.search(r'\[.*\]', txt, re.DOTALL)
    if m:
        raw = json.loads(m.group())
        return [{'text': x['t'], 'start': x['s'], 'end': x['e']} for x in raw]
    return []

def translate(text):
    url = f'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={GEMINI_KEY}'
    payload = {'contents': [{'parts': [{'text': f'Terjemahkan ke Bahasa Indonesia yang puitis dan singkat untuk subtitle video. HANYA berikan terjemahan, tanpa teks lain.\n\n{text}'}]}]}
    r = requests.post(url, json=payload, timeout=60)
    return r.json()['candidates'][0]['content']['parts'][0]['text'].strip()

def make_ass(segs, trans):
    def t(s):
        h=int(s//3600); m=int((s%3600)//60); sc=int(s%60); cs=int((s-int(s))*100)
        return f'{h}:{m:02d}:{sc:02d}.{cs:02d}'
    lines = [
        '[Script Info]', 'PlayResX: 1080', 'PlayResY: 1920', '',
        '[V4+ Styles]',
        'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding',
        'Style: A,DejaVu Sans,42,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,1,2,30,30,300,1',
        'Style: B,DejaVu Sans,56,&H0000FFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,30,30,150,1',
        '', '[Events]',
        'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text',
    ]
    for i, s in enumerate(segs):
        lines.append(f"Dialogue: 0,{t(s['start'])},{t(s['end'])},A,,0,0,0,,{s['text']}")
        if i < len(trans):
            lines.append(f"Dialogue: 0,{t(s['start'])},{t(s['end'])},B,,0,0,0,,{trans[i]}")
    return '\n'.join(lines)

def render(inp, ass, out):
    subprocess.run([
        'ffmpeg', '-i', inp,
        '-vf', f"ass='{ass}',setpts=PTS/1.05,hflip",
        '-af', 'atempo=1.05',
        '-c:v', 'libx264', '-preset', 'fast', '-crf', '28',
        '-c:a', 'aac', '-b:a', '128k',
        '-movflags', '+faststart',
        '-y', out
    ], check=True, capture_output=True)

def upload(path):
    url = f'https://api.telegram.org/bot{TG_TOKEN}/sendVideo'
    with open(path, 'rb') as f:
        r = requests.post(url, data={'chat_id': TG_CHAT, 'caption': '✅ Video siap upload!'}, files={'video': f}, timeout=120)
    print('Upload:', r.status_code)

# === MAIN ===
with open('inbox.txt') as f:
    links = [l.strip() for l in f if l.strip() and not l.startswith('#')]

print(f'Ditemukan {len(links)} link')
for i, link in enumerate(links):
    try:
        print(f'\n[{i+1}/{len(links)}] {link}')
        download(link, f'v{i}.mp4')
        to_audio(f'v{i}.mp4', f'a{i}.wav')
        segs = transcribe(f'a{i}.wav')
        print(f'  Transkrip: {len(segs)} segmen')
        trans = [translate(s['text']) for s in segs]
        with open(f's{i}.ass', 'w', encoding='utf-8-sig') as f:
            f.write(make_ass(segs, trans))
        render(f'v{i}.mp4', f's{i}.ass', f'o{i}.mp4')
        upload(f'o{i}.mp4')
        for x in [f'v{i}.mp4', f'a{i}.wav', f's{i}.ass', f'o{i}.mp4']:
            if os.path.exists(x): os.remove(x)
    except Exception as e:
        print(f'  ERROR: {e}')

with open('inbox.txt', 'w') as f:
    f.write('# Taruh link video viral di sini (1 per baris)\n')
print('\n✅ Selesai!')
