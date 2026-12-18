ASS_HEADER = """[Script Info]
Title: Cyberpunk Minimal Dual Subtitle
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: HeaderArtist,DejaVu Sans,34,&H18FFE86E,&H000000FF,&H80000000,&H40000000,-1,0,0,0,100,100,6.0,0,1,1.0,1,8,80,80,155,1
Style: HeaderTitle,DejaVu Serif,42,&H10E6F7FF,&H000000FF,&H80000000,&H40000000,0,1,0,0,100,100,0.6,0,1,1.0,1,8,80,80,208,1
Style: Orig,DejaVu Sans,44,&H00FFFFFF,&H000000FF,&H70000000,&H50000000,-1,0,0,0,100,100,0.3,0,1,1.0,2,2,90,90,265,1
Style: Indo,DejaVu Sans,38,&H00C8F0FF,&H000000FF,&H70000000,&H50000000,0,-1,0,0,100,100,0.2,0,1,1.0,2,2,90,90,195,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def fmt_ass_time(sec: float) -> str:
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = min(99, int(round((sec - int(sec)) * 100)))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_ass(
    items: list[dict],
    ass_path: str,
    song_title: str = "",
    artist: str = "",
    show_orig: bool = False,
):
    lines = [ASS_HEADER]

    if items:
        end_all = fmt_ass_time(max(it["end"] for it in items) + 1.0)
        if artist:
            safe_artist = artist.upper().replace("{", "").replace("}", "")
            lines.append(f"Dialogue: 0,0:00:00.00,{end_all},HeaderArtist,,0,0,0,,{safe_artist}")
        if song_title:
            safe_title = song_title.replace("{", "").replace("}", "")
            lines.append(f"Dialogue: 0,0:00:00.00,{end_all},HeaderTitle,,0,0,0,,{safe_title}")

    for it in items:
        s, e = fmt_ass_time(it["start"]), fmt_ass_time(it["end"])
        if show_orig:
            orig_txt = it["orig"].replace("\n", " ").replace("{", "").replace("}", "")
            lines.append(f"Dialogue: 1,{s},{e},Orig,,0,0,0,,{orig_txt}")
        if it.get("id"):
            id_txt = it["id"].replace("\n", " ").replace("{", "").replace("}", "")
            lines.append(f"Dialogue: 1,{s},{e},Indo,,0,0,0,,{id_txt}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"[*] File subtitle dibuat: {ass_path} (show_orig={show_orig})")
