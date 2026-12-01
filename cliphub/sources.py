"""Поиск свежих видео по каналам через yt-dlp (без загрузки)."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

log = logging.getLogger("cliphub.sources")


@dataclass
class VideoMeta:
    video_id: str
    title: str
    url: str
    channel: str
    channel_url: str
    stream: str            # poe | streamers_ru | tech
    upload_date: str       # YYYYMMDD
    duration_s: int
    view_count: int = 0
    keywords_hit: list[str] = field(default_factory=list)


_DATE_RE = re.compile(r"(\d{4})(\d{2})(\d{2})")


def _parse_upload_date(s: str | None) -> datetime | None:
    if not s:
        return None
    m = _DATE_RE.match(str(s))
    if not m:
        return None
    return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                    tzinfo=timezone.utc)


def discover(cfg, state) -> list[VideoMeta]:
    """Возвращает новые (неизвестные state) видео из всех включенных потоков."""
    import yt_dlp  # импорт здесь — чтобы CLI работал без установленной либы

    results: list[VideoMeta] = []
    now = datetime.now(timezone.utc)

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",   # быстро: только метаданные плейлиста
        "playlist_items": "1-25",        # последние 25 видео канала
        "skip_download": True,
    }

    for stream_name, src in cfg.sources.items():
        lookback = timedelta(days=src.get("lookback_days", 14))
        kws = [k.lower() for k in src.get("keywords_boost", [])]
        min_views = src.get("min_views", 0)

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            for ch_url in src["channels"]:
                try:
                    info = ydl.extract_info(ch_url, download=False)
                except Exception as e:  # сеть/куки/возрастные ограничения
                    log.warning("[%s] канал %s недоступен: %s", stream_name, ch_url, e)
                    continue

                entries = info.get("entries") or []
                for ent in entries:
                    if not ent or ent.get("_type") == "playlist":
                        continue
                    vid = ent.get("id")
                    if not vid or state.known_video(vid):
                        continue

                    up = _parse_upload_date(ent.get("upload_date"))
                    if up and now - up > lookback:
                        continue
                    dur = int(ent.get("duration") or 0)
                    # Shorts-исходники и слишком короткие/дливые не берем:
                    # для нарезок нужны VOD/стримы от 3 минут
                    if dur and dur < 180:
                        continue

                    title = ent.get("title") or ""
                    hits = [k for k in kws if k in title.lower()]
                    views = int(ent.get("view_count") or 0)
                    if views and views < min_views and not hits:
                        continue

                    results.append(VideoMeta(
                        video_id=vid,
                        title=title,
                        url=f"https://www.youtube.com/watch?v={vid}",
                        channel=info.get("channel") or info.get("uploader") or "",
                        channel_url=ch_url,
                        stream=stream_name,
                        upload_date=ent.get("upload_date") or "",
                        duration_s=dur,
                        view_count=views,
                        keywords_hit=hits,
                    ))
                log.info("[%s] %s: найдено кандидатов всего %d",
                         stream_name, ch_url, len(results))

    # приоритет: больше попаданий ключевых слов + просмотры
    results.sort(key=lambda v: (len(v.keywords_hit), v.view_count), reverse=True)
    log.info("Итого новых видео-кандидатов: %d", len(results))
    return results
