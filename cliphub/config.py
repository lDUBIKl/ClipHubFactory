"""Загрузка и валидация конфигурации ClipHub Factory."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger("cliphub.config")


@dataclass
class Config:
    raw: dict[str, Any]
    path: Path

    # ---- удобные геттеры -------------------------------------------------
    @property
    def general(self) -> dict:
        return self.raw["general"]

    @property
    def funpay(self) -> dict:
        return self.raw["funpay"]

    @property
    def sources(self) -> dict:
        return {k: v for k, v in self.raw["sources"].items() if v.get("enabled", True)}

    @property
    def clip(self) -> dict:
        return self.raw["clip"]

    @property
    def publish(self) -> dict:
        return self.raw["publish"]

    @property
    def workdir(self) -> Path:
        p = Path(self.general.get("workdir", "./data"))
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def outdir(self) -> Path:
        p = Path(self.general.get("outdir", "./output"))
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def db_file(self) -> Path:
        return self.workdir / self.raw["state"]["db_file"].split("/")[-1]

    @property
    def log_file(self) -> Path:
        p = Path(self.general.get("log_file", "./logs/cliphub.log"))
        p.parent.mkdir(parents=True, exist_ok=True)
        return p


_REQUIRED_SECTIONS = ["general", "funpay", "sources", "clip", "publish", "state"]


def _validate(raw: dict) -> None:
    missing = [s for s in _REQUIRED_SECTIONS if s not in raw]
    if missing:
        raise ValueError(f"config.yaml: отсутствуют секции {missing}")
    if not raw["funpay"].get("referral_url"):
        raise ValueError("config.yaml: funpay.referral_url обязателен (монетизация)")
    c = raw["clip"]
    if c["duration_min_s"] >= c["duration_max_s"]:
        raise ValueError("clip.duration_min_s должен быть меньше duration_max_s")
    if c["duration_max_s"] > 60:
        log.warning("clip.duration_max_s > 60s — YouTube может не распознать Shorts")


def load_config(path: str | Path = "config.yaml") -> Config:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Не найден конфиг: {path.resolve()}")
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    _validate(raw)
    log.info("Конфиг загружен: %s (потоков активно: %d)", path, len(
        {k: v for k, v in raw["sources"].items() if v.get("enabled", True)}))
    return Config(raw=raw, path=path)


def setup_logging(cfg: Config, verbose: bool = False) -> None:
    handlers: list[logging.Handler] = [
        logging.StreamHandler(),
        logging.FileHandler(cfg.log_file, encoding="utf-8"),
    ]
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
        handlers=handlers,
    )
