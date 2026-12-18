import json
import os
import subprocess
import sys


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


def render_aesthetic_video(input_mp4: str, ass_path: str, output_mp4: str, flip: bool = False):
    dur = max(1.0, get_video_duration(input_mp4))
    flip_filter = "hflip," if flip else ""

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
    run_cmd(cmd, "Render video 9:16 frame aesthetic + hapus watermark + subtitle")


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
