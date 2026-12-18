import argparse
from ai_service import auto_detect_song, fix_lyrics_and_translate, transcribe_audio
from media_utils import (
    apply_black_thumbnail,
    download_video_and_info,
    find_most_replayed_segment,
    get_meta_from_info,
    get_video_duration,
    render_aesthetic_video,
    trim_video,
)
from notify import send_telegram
from subtitle_utils import build_ass

# False = hanya tampil terjemahan Indonesia di bawah (rapi jika video sudah punya lirik bawaan)
# True  = tampil lirik asli + terjemahan Indonesia (2 baris)
SHOW_ORIG_SUBTITLE = False


def parse_args():
    parser = argparse.ArgumentParser(description="Auto Music Quote Video Pipeline")
    parser.add_argument("--url", required=True, help="Link video sumber")
    parser.add_argument("--start", default="", help="Waktu mulai (opsional)")
    parser.add_argument("--end", default="", help="Waktu selesai (opsional)")
    parser.add_argument("--title", default="", help="Judul lagu (opsional, kosong = auto-detect)")
    parser.add_argument("--lang", default="", help="Kode bahasa asli (kosong = auto)")
    parser.add_argument("--model", default="small", help="Ukuran model Whisper (base/small)")
    parser.add_argument("--flip", action="store_true", help="Balik video horizontal (hflip)")
    return parser.parse_args()


def main():
    args = parse_args()
    raw_mp4, info_json = "temp_raw.mp4", "temp_raw.info.json"
    trimmed_mp4, ass_path = "temp_trimmed.mp4", "dual_sub.ass"
    output_mp4, thumb_jpg = "final_music_quote.mp4", "black_thumb.jpg"

    download_video_and_info(args.url, raw_mp4)
    raw_title, raw_artist = get_meta_from_info(info_json)
    total_dur = get_video_duration(raw_mp4)

    if args.start or args.end:
        trim_video(raw_mp4, args.start or "0", args.end or str(total_dur), trimmed_mp4)
    else:
        s_auto, e_auto = find_most_replayed_segment(info_json, clip_len=30.0)
        if s_auto is not None and e_auto is not None:
            trim_video(raw_mp4, s_auto, e_auto, trimmed_mp4)
        else:
            trim_video(raw_mp4, 0.0, min(total_dur, 35.0), trimmed_mp4)

    whisper_items, detected_lang = transcribe_audio(trimmed_mp4, args.model, args.lang)

    if args.title.strip():
        song_title, artist = args.title.strip(), raw_artist
    else:
        song_title, artist = auto_detect_song(whisper_items, raw_title, raw_artist)

    items = fix_lyrics_and_translate(whisper_items, detected_lang, song_title, artist)

    build_ass(items, ass_path, song_title=song_title, artist=artist, show_orig=SHOW_ORIG_SUBTITLE)
    render_aesthetic_video(trimmed_mp4, ass_path, output_mp4, flip=args.flip)
    apply_black_thumbnail(output_mp4, thumb_jpg)

    caption = f"✅ {artist} — {song_title}\n\nSumber: {args.url}"
    send_telegram(output_mp4, caption, thumb_path=thumb_jpg)


if __name__ == "__main__":
    main()
