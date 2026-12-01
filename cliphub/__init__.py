"""cliphub — автономный конвейер ClipHub Factory.

Модули:
    config      — загрузка/валидация YAML-конфига
    state       — SQLite-дедупликация (что скачали/опубликовали)
    sources     — поиск свежих видео через yt-dlp
    downloader  — загрузка аудио/видео фрагментов
    transcribe  — faster-whisper транскрибация с таймкодами
    momentfind  — скоринг и выбор «моментов» (хуков)
    editor      — вертикальный монтаж + баннер FunPay + субтитры (FFmpeg)
    publisher   — YouTube Data API v3 (OAuth)
    pipeline    — оркестрация, schedule
"""

__version__ = "0.1.0"
