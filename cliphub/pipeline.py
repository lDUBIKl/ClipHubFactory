"""Оркестрация: discover -> download -> transcribe -> moments -> edit -> publish."""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

from . import downloader, editor, momentfind, publisher, sources, state as state_mod
from .transcribe import transcribe

log = logging.getLogger("cliphub.pipeline")


def run_once(cfg) -> int:
    """Один полный цикл. Возвращает число опубликованных роликов."""
    db = state_mod.StateDB(cfg.db_file)
    work = cfg.workdir
    out = cfg.outdir

    published = 0
    max_pub = cfg.general.get("max_publish_per_run", 3)
    quota = cfg.publish.get("daily_quota_safe_limit", 5)
    if db.published_count_today() >= quota:
        log.warning("Дневной лимит публикаций (%d) исчерпан — пропуск цикла", quota)
        return 0

    candidates = sources.discover(cfg, db)
    if not candidates:
        log.info("Новых видео нет. Цикл завершен пусто.")
        return 0

    # берем по одному лучшему видео из каждого потока (баланс направлений)
    per_stream: dict[str, list] = {}
    for v in candidates:
        per_stream.setdefault(v.stream, []).append(v)
    picks = [lst[0] for lst in per_stream.values()]
    # дополняем лучшими из остальных
    rest = [v for v in candidates if v not in picks]
    picks = (picks + rest)[: max_pub * 2]

    clip_cfg = cfg.clip
    for meta in picks:
        if published >= max_pub:
            break
        log.info("=" * 60)
        log.info("Обработка [%s] %s | %s", meta.stream, meta.video_id, meta.title[:70])

        # 1) аудио -> транскрипт
        audio = downloader.download_audio(
            meta.url, work, meta.video_id,
            max_mb=min(80, meta.duration_s // 60 * 2 + 20))
        if not audio:
            continue
        segs = transcribe(audio, work)
        if not segs:
            log.warning("Пустой транскрипт, пропускаем")
            db.mark_video_processed(meta.video_id)
            continue

        # 2) моменты
        stream_cfg = cfg.raw["sources"][meta.stream]
        moms = momentfind.find_moments(segs, audio, stream_cfg, clip_cfg,
                                       state=db, video_id=meta.video_id)
        if not moms:
            db.mark_video_processed(meta.video_id)
            continue

        # 3) видео-исходник (нужен только если еще не скачан)
        video = downloader.download_video(
            meta.url, work, meta.video_id,
            max_mb=stream_cfg.get("max_download_mb", 1500),
            height=720)
        if not video:
            continue

        # 4) монтаж + публикация топ-клипов этого видео
        made_any = False
        for cand in moms:
            if published >= max_pub:
                break
            dur = editor.probe_duration(video)
            if dur and cand.end > dur - 0.5:
                continue
            clip_id = db.add_clip(meta.video_id, cand.start, cand.end,
                                  cand.score, cand.hook_text)
            if db.was_published(clip_id):
                continue
            f = editor.build_clip(video, _shift(segs, cand), cand, cfg.raw,
                                  out, clip_id)
            if not f:
                continue
            made_any = True

            title = publisher.make_title(cand.hook_text, meta.stream, cfg.raw)
            desc = publisher.make_description(meta, cand.hook_text, cfg.raw)
            tags = [meta.stream, "shorts"] + meta.keywords_hit + \
                   list(stream_cfg.get("keywords_boost", [])[:4])
            res = publisher.publish_clip(f, title, desc, tags, cfg.raw)
            if res:
                db.mark_published(clip_id, res["id"], res["url"])
                published += 1
                f.unlink(missing_ok=True)   # не копить готовые файлы
                time.sleep(30)              # пауза между загрузками — антидетект
        if made_any or len(moms) == 0:
            db.mark_video_processed(meta.video_id)

        # освобождаем диск: исходники больше не нужны
        _cleanup(work, meta.video_id, keep_transcript=True)

    db.close()
    log.info("Цикл завершен. Опубликовано: %d", published)
    return published


def _shift(segs, cand):
    """Только сегменты внутри окна клипа (для ASS они и так фильтруются,
    но подрезаем для скорости)."""
    from dataclasses import replace
    return [s for s in segs if s.end > cand.start - 1 and s.start < cand.end + 1]


def _cleanup(workdir: Path, video_id: str, keep_transcript: bool = True) -> None:
    for p in workdir.glob(f"{video_id}.*"):
        if keep_transcript and p.suffix == ".json":
            continue
        try:
            p.unlink()
        except OSError:
            pass


def daemon(cfg) -> None:
    """Бесконечный планировщик: каждые N часов — полный цикл."""
    import schedule

    n = cfg.general.get("run_every_hours", 6)
    schedule.every(n).hours.do(_safe_run, cfg)
    log.info("ClipHub Factory запущен как демон (каждые %d ч). Ctrl+C — стоп.", n)
    _safe_run(cfg)  # первый цикл сразу
    while True:
        schedule.run_pending()
        time.sleep(60)


def _safe_run(cfg) -> None:
    try:
        run_once(cfg)
    except Exception:
        log.exception("Цикл упал с исключением — демон продолжает работать")
