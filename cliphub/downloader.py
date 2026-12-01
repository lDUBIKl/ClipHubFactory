"""Загрузка исходников через yt-dlp.

Два режима:
  download_audio — быстрый (только аудио, для транскрибации всей длины)
  download_video — видео в разумном качестве для последующего монтажа
"""

from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger("cliphub.downloader")


def _base_opts(max_mb: int) -> dict:
    return {
        "quiet": True,
        "no_warnings": True,
        "restrictfilenames": True,
        "outtmpl": None,  # задается вызывающим
        "overwrites": True,
        # защита от бесконечных загрузок 12-часовых VOD:
        "max_filesize": max_mb * 1024 * 1024,
        # при rate-limit YouTube иногда нужен sleep; 0.5s достаточно точечно
        "sleep_interval_requests": 1,
    }


def download_audio(video_url: str, dest_dir: Path, video_id: str,
                   max_mb: int = 60) -> Path | None:
    """Аудио m4a/opus ~48k — оптимально для faster-whisper."""
    import yt_dlp

    out = dest_dir / f"{video_id}.m4a"
    if out.exists() and out.stat().st_size > 10_000:
        log.info("Аудио уже скачано: %s", out.name)
        return out

    opts = _base_opts(max_mb)
    opts.update({
        "format": "bestaudio[acodec^='mp4a']/bestaudio/best",
        "outtmpl": str(out.with_suffix("")),
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "m4a",
            "preferredquality": "48",
        }],
    })
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([video_url])
        # FFmpegExtractAudio может переименовать в .m4a сам
        for cand in (out, dest_dir / f"{video_id}.opus", dest_dir / f"{video_id}.webm"):
            if cand.exists():
                log.info("Аудио: %s (%.1f МБ)", cand.name,
                         cand.stat().st_size / 1e6)
                return cand
        log.warning("Файл аудио не найден после загрузки (%s)", video_id)
        return None
    except Exception as e:
        log.error("Не удалось скачать аудио %s: %s", video_url, e)
        return None


def download_video(video_url: str, dest_dir: Path, video_id: str,
                   max_mb: int = 1500, height: int = 1080) -> Path | None:
    """Видео <=height для монтажа клипов (720p часто достаточно)."""
    import yt_dlp

    out = dest_dir / f"{video_id}.mp4"
    if out.exists() and out.stat().st_size > 100_000:
        log.info("Видео уже скачано: %s", out.name)
        return out

    opts = _base_opts(max_mb)
    opts.update({
        "format": f"bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]"
                  f"/bestvideo[height<={height}]+bestaudio"
                  f"/best[height<={height}]/best",
        "merge_output_format": "mp4",
        "outtmpl": str(out.with_suffix("")),
    })
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([video_url])
        if out.exists():
            log.info("Видео: %s (%.1f МБ)", out.name, out.stat().st_size / 1e6)
            return out
        # merge мог дать другое имя
        produced = sorted(dest_dir.glob(f"{video_id}*"), key=lambda p: p.stat().st_mtime)
        return produced[-1] if produced else None
    except Exception as e:
        log.error("Не удалось скачать видео %s: %s", video_url, e)
        return None
