#!/usr/bin/env python3
"""ClipHub Factory — CLI.

Использование:
    python main.py authorize            # разовая OAuth-настройка YouTube
    python main.py once                 # один полный цикл (тест)
    python main.py daemon               # автономный режим (каждые N часов)
    python main.py discover             # только показать найденные видео
    python main.py testclip URL         # собрать 1 клип из URL без публикации
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from cliphub.config import load_config, setup_logging

log = logging.getLogger("cliphub.main")


def cmd_authorize(cfg):
    from cliphub import publisher
    publisher.authorize(cfg.raw)


def cmd_once(cfg):
    from cliphub import pipeline
    n = pipeline.run_once(cfg)
    log.info("Готово, опубликовано %d", n)


def cmd_daemon(cfg):
    from cliphub import pipeline
    pipeline.daemon(cfg)


def cmd_discover(cfg):
    from cliphub import sources
    from cliphub.state import StateDB
    db = StateDB(cfg.db_file)
    for v in sources.discover(cfg, db):
        print(f"[{v.stream}] {v.video_id} | views={v.view_count:>9} "
              f"| kw={v.keywords_hit} | {v.title[:70]}")


def cmd_testclip(cfg, url: str):
    """Полный путь без публикации: аудио -> транскрипт -> момент -> рендер."""
    from cliphub import downloader, editor, momentfind
    from cliphub.transcribe import transcribe

    vid = url.split("v=")[-1].split("&")[0] if "youtube.com" in url else Path(url).stem
    work = cfg.workdir / "test"
    work.mkdir(parents=True, exist_ok=True)

    audio = downloader.download_audio(url, work, vid, max_mb=100)
    if not audio:
        sys.exit("Не удалось скачать аудио")
    segs = transcribe(audio, work)
    stream_cfg = {"keywords_boost": ["boss", "смех", "GPT"]}
    moms = momentfind.find_moments(segs, audio, stream_cfg, cfg.clip)
    if not moms:
        sys.exit("Моменты не найдены")
    m = moms[0]
    print(f"Лучший момент: {m.start:.1f}-{m.end:.1f}s score={m.score} hook='{m.hook_text}'")

    video = downloader.download_video(url, work, vid, max_mb=800, height=720)
    out = editor.build_clip(video, segs, m, cfg.raw, cfg.outdir, f"test_{vid}")
    print("Результат:", out)


def main():
    ap = argparse.ArgumentParser(description="ClipHub Factory")
    ap.add_argument("-c", "--config", default="config.yaml")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("authorize")
    sub.add_parser("once")
    sub.add_parser("daemon")
    sub.add_parser("discover")
    tc = sub.add_parser("testclip")
    tc.add_argument("url")
    args = ap.parse_args()

    cfg = load_config(args.config)
    setup_logging(cfg, verbose=args.verbose)

    if args.cmd == "authorize":
        cmd_authorize(cfg)
    elif args.cmd == "once":
        cmd_once(cfg)
    elif args.cmd == "daemon":
        cmd_daemon(cfg)
    elif args.cmd == "discover":
        cmd_discover(cfg)
    elif args.cmd == "testclip":
        cmd_testclip(cfg, args.url)


if __name__ == "__main__":
    main()
