import json
import math
import os
import subprocess
import sys
from PIL import Image, ImageDraw, ImageFilter


def run_cmd(cmd: list[str], desc: str, check: bool = True):
    print(f"[*] {desc}...")
    res = subprocess.run(cmd, capture_output=True, text=True)
    if check and res.returncode != 0:
        print(f"[!] Gagal: {desc}\nSTDERR:\n{res.stderr}", file=sys.stderr)
        sys.exit(res.returncode)
    return res


def download_video_and_info(url: str, raw_mp4: str):
    use_cookies = os.path.exists("cookies.txt") and os.path.getsize("cookies.txt") > 0
    cmd = [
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
        cmd += ["--cookies", "cookies.txt"]
    else:
        cmd += ["--extractor-args", "youtube:player_client=android,web"]

    cmd.append(url)
    res = run_cmd(cmd, "Download video sumber & metadata via yt-dlp", check=False)
    if res.returncode != 0 or not os.path.exists(raw_mp4):
        print(f"[!] yt-dlp gagal:\n{res.stderr[:800]}", file=sys.stderr)
        sys.exit(1)


def get_meta_from_info(info_json_path: str) -> tuple[str, str]:
    if not os.path.exists(info_json_path):
        return "", ""
    try:
        with open(info_json_path, "r", encoding="utf-8") as f:
            info = json.load(f)
        title = str(info.get("track") or info.get("title") or "").strip()
        artist = str(info.get("artist") or info.get("uploader") or info.get("channel") or "").strip()
        return title, artist
    except Exception:
        return "", ""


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
        peak_mid = (float(peak.get("start_time", 0)) + float(peak.get("end_time", 0))) / 2.0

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


def _gradient_color(t: float) -> tuple[int, int, int, int]:
    """Gradasi simpel cyan (#38E8FF) -> violet (#8B6CFF) -> magenta (#FF4FD8)."""
    t = max(0.0, min(1.0, t))
    if t < 0.5:
        k = t * 2.0
        r = int(56 + (139 - 56) * k)
        g = int(232 + (108 - 232) * k)
        b = int(255 + (255 - 255) * k)
    else:
        k = (t - 0.5) * 2.0
        r = int(139 + (255 - 139) * k)
        g = int(108 + (79 - 108) * k)
        b = int(255 + (216 - 255) * k)
    return (r, g, b, 235)


def build_cyberpunk_frame_overlay(out_png: str = "cyber_frame.png"):
    """Frame cyberpunk neon simpel (1080x1920): border gradasi tipis, corner tick, track bar."""
    w, h = 1080, 1920
    base = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    # Kartu video di tengah (selaras dengan posisi overlay di render_aesthetic_video)
    box_x0, box_y0, box_x1, box_y1 = 126, 446, 954, 1514
    radius = 28

    # Gambar border gradasi per segmen
    draw_b = ImageDraw.Draw(base)
    draw_g = ImageDraw.Draw(glow)
    perimeter = 2 * ((box_x1 - box_x0) + (box_y1 - box_y0))
    steps = 180
    prev_pt = None
    for i in range(steps + 1):
        dist = (i / steps) * perimeter
        cw, ch = box_x1 - box_x0, box_y1 - box_y0
        if dist <= cw:
            x, y = box_x0 + dist, box_y0
        elif dist <= cw + ch:
            x, y = box_x1, box_y0 + (dist - cw)
        elif dist <= 2 * cw + ch:
            x, y = box_x1 - (dist - cw - ch), box_y1
        else:
            x, y = box_x0, box_y1 - (dist - 2 * cw - ch)

        col = _gradient_color(i / steps)
        if prev_pt is not None:
            draw_b.line([prev_pt, (x, y)], fill=col, width=4)
            draw_g.line([prev_pt, (x, y)], fill=(col[0], col[1], col[2], 120), width=14)
        prev_pt = (x, y)

    # Corner tick minimalis (kiri-atas & kanan-bawah)
    tick_col = (110, 235, 255, 160)
    draw_b.line([(box_x0 - 18, box_y0 + 36), (box_x0 - 18, box_y0 - 18), (box_x0 + 36, box_y0 - 18)], fill=tick_col, width=2)
    draw_b.line([(box_x1 - 36, box_y1 + 18), (box_x1 + 18, box_y1 + 18), (box_x1 + 18, box_y1 - 36)], fill=(255, 90, 210, 160), width=2)

    # Garis panduan luar tipis vertikal + crosshairs kecil
    guide_col = (140, 200, 255, 45)
    draw_b.line([(48, 0), (48, h)], fill=guide_col, width=1)
    draw_b.line([(w - 48, 0), (w - 48, h)], fill=guide_col, width=1)
    for cy in (56, h - 56):
        draw_b.line([(40, cy), (56, cy)], fill=(150, 235, 255, 130), width=2)
        draw_b.line([(48, cy - 8), (48, cy + 8)], fill=(150, 235, 255, 130), width=2)
        draw_b.line([(w - 56, cy), (w - 40, cy)], fill=(255, 110, 215, 130), width=2)
        draw_b.line([(w - 48, cy - 8), (w - 48, cy + 8)], fill=(255, 110, 215, 130), width=2)

    # Track bar progress (di bawah kartu, sebelum subtitle)
    track_y = 1554
    draw_b.rounded_rectangle([190, track_y - 2, 890, track_y + 2], radius=2, fill=(255, 255, 255, 55))

    glow = glow.filter(ImageFilter.GaussianBlur(radius=10))
    out = Image.alpha_composite(glow, base)
    # Potong bagian dalam kartu agar tengah tetap transparan bersih
    mask = Image.new("L", (w, h), 255)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([box_x0 + 2, box_y0 + 2, box_x1 - 2, box_y1 - 2], radius=max(4, radius - 2), fill=0)
    out_alpha = Image.composite(out.split()[3], Image.new("L", (w, h), 0), mask)
    out.putalpha(out_alpha)
    out.save(out_png)
    return out_png


def render_aesthetic_video(input_mp4: str, ass_path: str, output_mp4: str, flip: bool = False):
    dur = max(1.0, get_video_duration(input_mp4))
    flip_filter = "hflip," if flip else ""
    overlay_png = build_cyberpunk_frame_overlay("cyber_frame.png")

    # Background gelap bernuansa cyberpunk + kartu tengah + frame neon simpel + scrubber berjalan + subtitle
    filter_complex = (
        f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920,boxblur=40:8,"
        f"colorbalance=rs=-0.12:gs=-0.04:bs=0.22:rm=0.06:gm=-0.05:bm=0.16,"
        f"eq=brightness=-0.42:saturation=0.82:contrast=1.08[bg];"
        f"[0:v]{flip_filter}crop=iw*0.86:ih*0.86:iw*0.07:ih*0.07,"
        f"scale=824:1064:force_original_aspect_ratio=decrease,"
        f"pad=824:1064:(ow-iw)/2:(oh-ih)/2:color=0x0b0d17,"
        f"eq=contrast=1.08:saturation=0.95:brightness=-0.02,"
        f"noise=alls=3:allf=t+u[fg];"
        f"[1:v]format=rgba[frame];"
        f"[bg][fg]overlay=128:448[v1];"
        f"[v1][frame]overlay=0:0[v2];"
        f"[v2]drawbox=x=190:y=1552:w='700*min(t/{dur:.2f},1)':h=4:color=0x5CEEFF@0.95:t=fill,"
        f"vignette=angle=PI/4.2,"
        f"ass={ass_path}[outv]"
    )

    cmd = [
        "ffmpeg", "-y",
        "-i", input_mp4,
        "-i", overlay_png,
        "-filter_complex", filter_complex,
        "-map", "[outv]",
        "-map", "0:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        output_mp4,
    ]
    run_cmd(cmd, "Render video 9:16 frame cyberpunk neon simpel + subtitle")


def apply_black_thumbnail(video_mp4: str, thumb_jpg: str = "black_thumb.jpg"):
    run_cmd(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=1080x1920:d=1",
            "-frames:v", "1",
            thumb_jpg,
        ],
        "Membuat thumbnail hitam polos",
    )
    temp_out = "temp_with_thumb.mp4"
    res = run_cmd(
        [
            "ffmpeg", "-y",
            "-i", video_mp4,
            "-i", thumb_jpg,
            "-map", "0", "-map", "1",
            "-c", "copy",
            "-disposition:v:1", "attached_pic",
            temp_out,
        ],
        "Menyematkan thumbnail hitam polos ke file MP4",
        check=False,
    )
    if res.returncode == 0 and os.path.exists(temp_out):
        os.replace(temp_out, video_mp4)
