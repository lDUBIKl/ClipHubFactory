"""Монтаж вертикального Shorts через FFmpeg (без moviepy — быстрее и стабильнее).

Конвейер одного клипа:
 1. Трим [-ss, -to] исходника.
 2. scale+crop до 1080x1920 (центр/авто), fps=30.
 3. Субтитры из word-timestamps (ASS, карусельный показ по словам).
 4. Баннер FunPay (drawtext/drawbox) первые N секунд + угольный ватермарк.
 5. Аудио: loudnorm к YouTube-стандарту (-14 LUFS).
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

log = logging.getLogger("cliphub.editor")


# ---------------------------------------------------------------- ASS -----
def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("{", "(").replace("}", ")") \
            .replace(",", "\\,").replace(";", "\\;")


def build_ass(segments, out_path: Path, sub_cfg: dict, vw: int, vh: int,
              t0: float, t1: float) -> Path:
    """ASS-субтитры: сегменты речи, разбитые на строки <=6 слов."""
    fs = sub_cfg.get("font_size", 60)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {vw}
PlayResY: {vh}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, Outline, Shadow, Alignment, MarginL, MarginR, MarginV
Style: Def,Arial,{fs},{sub_cfg.get('primary_color','&H00FFFFFF')},{sub_cfg.get('outline_color','&H00000000')},&H00000000,-1,{sub_cfg.get('outline',3)},1,2,60,60,{sub_cfg.get('margin_v',340)}

[Events]
Format: Layer, Start, End, Style, Text
"""
    lines = [header]

    def ts(t: float) -> str:
        t = max(0.0, t)
        h, rem = divmod(int(t), 3600)
        m, s = divmod(rem, 60)
        cs = int((t - int(t)) * 100)
        return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

    for seg in segments:
        if seg.end <= t0 or seg.start >= t1:
            continue
        words = seg.words or [{"start": seg.start, "end": seg.end,
                               "word": seg.text}]
        # группируем слова в чанки по 4-6
        chunk: list[dict] = []
        for w in words:
            chunk.append(w)
            if len(chunk) >= 5:
                _emit(lines, chunk, ts, t0)
                chunk = []
        if chunk:
            _emit(lines, chunk, ts, t0)

    out_path.write_text("\n".join(lines), encoding="utf-8-sig")
    return out_path


def _emit(lines, chunk, ts, t0):
    start = ts(chunk[0]["start"] - t0)
    end = ts(chunk[-1]["end"] - t0)
    text = " ".join(_esc(w["word"]) for w in chunk)
    lines.append(f"Dialogue: 0,{start},{end},Def,{{\\fad(80,80)}}{text}")


# ------------------------------------------------------------- banner ------
def banner_filters(cfg: dict, duration: float, vw: int, vh: int) -> list[str]:
    """FFmpeg draw* фильтры рекламного баннера FunPay.

    Возвращает список элементов для цепочки -vf (каждый — самостоятельный фильтр).
    Если задан banner.image — добавляется overlay PNG-логотипа поверх плашки.
    """
    b = cfg["funpay"]["banner"]
    # кириллица и спецсимволы в drawtext требуют fontfile; ищем дефолтный шрифт
    fontfile = b.get("fontfile") or _find_cyrillic_font()
    ff = f":fontfile='{fontfile}'" if fontfile else ""
    text = _drawtext_escape(b.get("text", "FunPay"))
    margin = b.get("margin", 60)
    fontsize = b.get("fontsize", 42)
    color = b.get("fontcolor", "white")
    show_s = b.get("show_first_sec", 3)
    pos_y_top = margin + fontsize
    pos_y_bot = f"h-{margin}-{fontsize}"
    y = pos_y_bot if b.get("position", "bottom") == "bottom" else pos_y_top

    enable_big = f"between(t,0,{show_s})"
    # последние N% — маленький водяной знак в углу
    wm_pct = b.get("watermark_last_pct", 15)
    wm_from = duration * (1 - wm_pct / 100.0)
    enable_wm = f"gte(t,{wm_from:.1f})"

    filters = []
    box = ""
    if b.get("box", True):
        box = f":box=1:boxcolor={b.get('boxcolor','black@0.55')}:boxborderw={b.get('boxborderw',18)}"

    big_fs = int(fontsize * 1.25)
    filters.append(
        f"drawtext=text='{text}'{ff}:fontsize={big_fs}:fontcolor={color}"
        f":x=(w-text_w)/2:y={y}{box}:enable='{enable_big}'"
    )
    wm_fs = max(24, int(fontsize * 0.6))
    wm_y = f"h-{margin}" if b.get("position", "bottom") == "bottom" else margin
    filters.append(
        f"drawtext=text='{text}'{ff}:fontsize={wm_fs}:fontcolor={color}@0.85"
        f":x=w-text_w-{margin}:y={wm_y}{box}:enable='{enable_wm}'"
    )
    img = b.get("image")
    if img and Path(img).exists():
        # логотип поверх крупного баннера (первые N секунд)
        ly = f"y-{fontsize + 30}" if b.get("position", "bottom") == "bottom" else f"y+{fontsize + 30}"
        logo_h = int(fontsize * 1.6)
        filters.append(
            f"movie='{str(img).replace(chr(92), '/')}'[logosrc];"
            f"[logosrc]scale=-1:{logo_h}[logo];[v][logo]"
            f"overlay=x=(W-w)/2:{ly}:enable='{enable_big}'"
        )
    return filters


_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]


def _find_cyrillic_font() -> str | None:
    import glob
    for c in _FONT_CANDIDATES:
        if Path(c).exists():
            return c
    for pat in ("/usr/share/fonts/**/*Bold*.ttf", "/usr/share/fonts/**/*.ttf"):
        for p in glob.glob(pat, recursive=True):
            if any(k in p.lower() for k in ("dejavu", "liberation", "noto", "arial")):
                return p
    return None


def _drawtext_escape(s: str) -> str:
    """Экранирование для значения text= в ffmpeg drawtext."""
    return (s.replace("\\", "\\\\").replace(":", "\\:")
             .replace("'", "\\'").replace("%", "\\%").replace(",", "\\,"))


# ------------------------------------------------------------- render ------
def build_clip(video_path: Path, segments, cand, cfg: dict,
               out_dir: Path, clip_id: str) -> Path | None:
    c = cfg["clip"]
    vw, vh = c["vertical"]["width"], c["vertical"]["height"]
    t0, t1 = cand.start, cand.end
    dur = t1 - t0

    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{clip_id}.mp4"

    ass = build_ass(segments, out_dir / f"{clip_id}.ass",
                    c["subtitle"], vw, vh, t0, t1)

    # вертикализация: fill-crop с центрированием
    vf_parts = [
        f"scale={vw}:{vh}:force_original_aspect_ratio=increase",
        f"crop={vw}:{vh}",
        "fps=30",
        "setsar=1",
    ]
    if c["subtitle"].get("enabled", True):
        # путь к ass экранируем для фильтра
        ass_esc = str(ass.resolve()).replace("\\", "/").replace(":", "\\:")
        vf_parts.append(f"subtitles=filename='{ass_esc}'")
    # movie-фильтр для логотипа не используем — картинка идет вторым входом
    banner_only = [f for f in banner_filters(cfg, dur, vw, vh) if not f.startswith("movie=")]
    vf_parts += banner_only

    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-ss", f"{t0:.2f}", "-to", f"{t1:.2f}", "-i", str(video_path),
    ]
    # PNG-логотип — вторым входом (movie-фильтр в simple chain недопустим)
    b = cfg["funpay"]["banner"]
    img = b.get("image")
    use_img = bool(img and Path(img).exists())
    if use_img:
        cmd += ["-loop", "1", "-framerate", "30", "-i", str(img)]

    fontsize = b.get("fontsize", 42)
    show_s = b.get("show_first_sec", 3)
    enable_big = f"between(t,0,{show_s})"

    if use_img:
        ly = f"H-{b.get('margin',60)}-{int(fontsize*2.6)}" \
            if b.get("position", "bottom") == "bottom" else f"b+{fontsize + 30}"
        logo_h = int(fontsize * 1.6)
        chain = ",".join(vf_parts)
        fc = (
            f"[0:v]{chain}[base];"
            f"[1:v]scale=-1:{logo_h},format=rgba[pic];"
            f"[base][pic]overlay=x=(W-w)/2:{ly}:enable='{enable_big}'[vout]"
        )
        cmd += ["-filter_complex", fc, "-map", "[vout]", "-map", "0:a"]
    else:
        cmd += ["-vf", ",".join(vf_parts)]

    cmd += [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-pix_fmt", "yuv420p",
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
        "-shortest",
        "-movflags", "+faststart",
        str(out),
    ]
    log.debug("FFmpeg: %s", " ".join(cmd))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=1200)
        if r.returncode != 0:
            log.error("FFmpeg упал (%s): %s", clip_id, r.stderr[-800:])
            return None
        if not out.exists() or out.stat().st_size < 50_000:
            log.error("Пустой результат: %s", out)
            return None
        log.info("Клип собран: %s (%.1f МБ, %.1f c)", out.name,
                 out.stat().st_size / 1e6, dur)
        return out
    except subprocess.TimeoutExpired:
        log.error("Таймаут рендера %s", clip_id)
        return None


def probe_duration(path: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0
