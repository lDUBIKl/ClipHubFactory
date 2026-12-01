"""Поиск «моментов» (хуков) по транскрипту + аудиоэнергии.

Алгоритм:
 1. Скользящее окно [duration_min..duration_max] по таймкодам сегментов.
 2. Скоринг окна:
      - keyword_weight : вхождения keywords_boost потока в текст окна
      - energy_weight  : средняя RMS-громкость окна (пики крика/смеха/экшена)
      - density_weight : плотность речи (меньше тишины = динамичнее)
      - бонус за «крючок» в первых 3 секундах (вопрос, эмодзи-эмоция, числа)
 3. Жадный выбор топ-N непересекающихся окон.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import numpy as np

log = logging.getLogger("cliphub.momentfind")


@dataclass
class CandidateClip:
    start: float
    end: float
    score: float
    hook_text: str
    components: dict = field(default_factory=dict)


_EMOTION_WORDS = {
    # RU
    "блин", "вау", "офиг", "шок", "убил", "умер", "лут", "дроп", "легендар",
    "имба", "жестко", "ниче", "го", "сейчас", "смотрите", "представь",
    "секрет", "никто", "только", "первый", "итог", "разоблач",
    # EN
    "insane", "omg", "holy", "dropped", "first", "secret", "nobody", "crazy",
}
_HOOK_PATTERNS = re.compile(
    r"(\?|!{1,2}|\d{2,}|самы|лучш|худш|топ|как |почему|что будет)", re.IGNORECASE
)


def _load_rms(audio_path) -> tuple[np.ndarray, int]:
    """RMS-энергия с шагом 0.5 c через ffmpeg->pcm (без scipy/librosa)."""
    import subprocess

    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(audio_path),
         "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
        capture_output=True,
    )
    if proc.returncode != 0 or not proc.stdout:
        log.warning("Не удалось снять аудио-энергию, используем нули")
        return np.zeros(1), 8000
    samples = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    hop = 4000  # 0.5 s @ 8 kHz
    n = max(1, len(samples) // hop)
    rms = np.array([np.sqrt(np.mean(samples[i * hop:(i + 1) * hop] ** 2))
                    for i in range(n)], dtype=np.float32)
    return rms, 2  # шагов в секунду


def _norm(x: np.ndarray) -> np.ndarray:
    lo, hi = float(np.min(x)), float(np.max(x))
    return (x - lo) / (hi - lo + 1e-9)


def find_moments(segments, audio_path, stream_cfg: dict, clip_cfg: dict,
                 state=None, video_id: str = "") -> list[CandidateClip]:
    kws = [k.lower() for k in stream_cfg.get("keywords_boost", [])]
    dmin = clip_cfg["duration_min_s"]
    dmax = clip_cfg["duration_max_s"]
    w_kw = clip_cfg.get("keyword_weight", 0.45)
    w_en = clip_cfg.get("energy_weight", 0.35)
    w_dn = clip_cfg.get("transcript_density_weight", 0.20)
    n_out = clip_cfg.get("candidates_per_video", 8)

    if not segments:
        return []

    rms, rate = _load_rms(audio_path)
    rms_n = _norm(rms)

    # скользящее окно: старт у каждого сегмента, конец — где >= dmin и <= dmax
    raw: list[CandidateClip] = []
    n = len(segments)
    j = 0
    for i in range(n):
        if j < i:
            j = i
        while j < n and segments[j].end - segments[i].start < dmax:
            j += 1
        # варианты концовок: минимальная достаточная и максимальная
        for jj in (j - 1, j - 2):
            if jj <= i:
                continue
            t0, t1 = segments[i].start, segments[jj].end
            dur = t1 - t0
            if dur < dmin or dur > dmax:
                continue

            text = " ".join(s.text for s in segments[i:jj + 1]).lower()
            kw_hits = sum(text.count(k) for k in kws)
            kw_score = min(1.0, kw_hits / 3.0)

            a, b = int(t0 * rate), min(len(rms_n), int(t1 * rate))
            energy = float(np.mean(rms_n[a:b])) if b > a else 0.0

            speech_s = sum(s.end - s.start for s in segments[i:jj + 1])
            density = min(1.0, speech_s / dur) if dur else 0.0

            first3 = " ".join(s.text for s in segments[i:jj + 1]
                               if s.start < t0 + 3)
            hook_bonus = 0.0
            if _HOOK_PATTERNS.search(first3):
                hook_bonus += 0.15
            if any(w in first3.lower() for w in _EMOTION_WORDS):
                hook_bonus += 0.15

            score = w_kw * kw_score + w_en * energy + w_dn * density + hook_bonus
            raw.append(CandidateClip(
                start=t0, end=t1, score=round(score, 4),
                hook_text=segments[i].text.strip(),
                components={"kw": round(kw_score, 2), "en": round(energy, 2),
                            "dn": round(density, 2)},
            ))

    # жадно выбираем непересекающиеся (с небольшим допустимым оверлопом)
    raw.sort(key=lambda c: c.score, reverse=True)
    overlap_max = clip_cfg.get("hook_overlap_max_s", 1.5)
    chosen: list[CandidateClip] = []
    for c in raw:
        if any(not (c.end <= x.start - overlap_max or c.start >= x.end + overlap_max)
               for x in chosen):
            continue
        if state is not None and video_id and state.clip_exists(video_id, c.start, c.end):
            continue
        chosen.append(c)
        if len(chosen) >= n_out:
            break

    log.info("Моментов отобрано: %d из %d кандидатов (video=%s)",
             len(chosen), len(raw), video_id)
    return chosen
