"""Транскрибация через faster-whisper с кэшированием в JSON."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path

log = logging.getLogger("cliphub.transcribe")

_MODEL = None
_MODEL_NAME = "small"


@dataclass
class Segment:
    start: float
    end: float
    text: str
    words: list[dict]  # [{start,end,word}] — для покадровых субтитров


def init_model(model_name: str = "small", compute_type: str = "int8"):
    """Ленивая инициализация модели (int8 — CPU без GPU обязательного)."""
    global _MODEL, _MODEL_NAME
    if _MODEL is not None and _MODEL_NAME == model_name:
        return _MODEL
    from faster_whisper import WhisperModel
    log.info("Загружаем faster-whisper '%s' (int8, CPU)...", model_name)
    _MODEL = WhisperModel(model_name, device="auto", compute_type=compute_type)
    _MODEL_NAME = model_name
    return _MODEL


def transcribe(audio_path: Path, cache_dir: Path, language: str | None = None,
               model_name: str = "small") -> list[Segment]:
    """Возвращает сегменты; результат кэшируется рядом с аудио."""
    cache_file = cache_dir / f"{audio_path.stem}.json"
    if cache_file.exists():
        log.info("Кэш транскрипта: %s", cache_file.name)
        raw = json.loads(cache_file.read_text(encoding="utf-8"))
        return [Segment(**s) for s in raw]

    model = init_model(model_name)
    # VAD вырезает тишину — быстрее и чище таймкоды
    segments_iter, info = model.transcribe(
        str(audio_path),
        language=language,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400},
        word_timestamps=True,
        beam_size=1,           # скорость: beam=1 почти не теряет качество на речи
        condition_on_previous_text=False,  # меньше галлюцинаций на длинных VOD
    )
    out: list[Segment] = []
    for seg in segments_iter:
        words = [{"start": round(w.start, 2), "end": round(w.end, 2),
                  "word": w.word.strip()} for w in (seg.words or [])]
        out.append(Segment(start=round(seg.start, 2), end=round(seg.end, 2),
                           text=seg.text.strip(), words=words))
        if len(out) % 50 == 0:
            log.debug("...транскрибировано %d сегментов", len(out))

    cache_file.write_text(json.dumps([asdict(s) for s in out], ensure_ascii=False),
                          encoding="utf-8")
    log.info("Транскрипт готов: %d сегментов, язык=%s (%.0f мин аудио)",
             len(out), info.language, (out[-1].end if out else 0) / 60)
    return out
