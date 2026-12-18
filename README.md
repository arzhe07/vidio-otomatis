vidio-otomatis/
├── run_clip.py        # Orchestrator utama (alur kerja dari awal sampai akhir)
├── media_utils.py     # Download yt-dlp, FFmpeg trim, render aesthetic, & thumbnail hitam
├── ai_service.py      # Transkripsi Faster-Whisper + Gemini (auto-detect, koreksi lirik, translate)
├── subtitle_utils.py  # Pembuat file dual subtitle .ass (elegan & rapi)
└── notify.py          # Pengirim video + thumbnail ke Telegram
