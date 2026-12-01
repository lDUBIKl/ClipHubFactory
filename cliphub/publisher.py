"""Публикация Shorts через YouTube Data API v3 (OAuth).

Первый запуск:
    python main.py authorize   # открывает браузер, сохраняет youtube_oauth.json
Дальше — полностью автономно (refresh-токен обновляется сам).
"""

from __future__ import annotations

import logging
import random
import re
from pathlib import Path

log = logging.getLogger("cliphub.publisher")

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
]


def _creds(cfg):
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request

    token_path = Path(cfg["publish"]["credentials_json"])
    secrets_path = cfg["publish"]["client_secrets_json"]

    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(secrets_path, SCOPES)
            creds = flow.run_local_server(port=0)
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(creds.to_json(), encoding="utf-8")
    return creds


def authorize(cfg) -> None:
    """Интерактивная OAuth-авторизация (один раз при настройке)."""
    creds = _creds(cfg)
    from googleapiclient.discovery import build
    yt = build("youtube", "v3", credentials=creds)
    ch = yt.channels().list(part="mine,contentDetails").execute()["items"][0]
    log.info("Авторизован канал: %s (%s)", ch["snippet"]["title"], ch["id"])


# ------------------------------------------------------------- metadata ----
_STOP = re.compile(r"[^\wа-яА-ЯёЁ\s!?.,-]")


def make_title(hook: str, stream: str, cfg) -> str:
    templates = cfg["publish"]["title_templates"].get(stream) or ["{hook} #shorts"]
    tpl = random.choice(templates)
    hook = _STOP.sub("", hook).strip()
    hook = re.sub(r"\s+", " ", hook)[:90] or "Лучший момент"
    title = tpl.format(hook=hook)
    return title[:100]


def make_description(meta, hook: str, cfg) -> str:
    p = cfg["publish"]
    tags = [stream_tag for stream_tag in (meta.stream, "shorts")]
    tags += meta.keywords_hit[:4]
    desc = p["description_template"].format(
        hook=hook.strip(),
        source_title=meta.title[:120],
        source_url=meta.url,
        referral_url=cfg["funpay"]["referral_url"],
        tags=" #".join(t.replace(" ", "") for t in tags),
    )
    return desc[:4900]


# ------------------------------------------------------------- upload ------
def publish_clip(video_file: Path, title: str, description: str,
                 tags: list[str], cfg) -> dict | None:
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    creds = _creds(cfg)
    yt = build("youtube", "v3", credentials=creds)

    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags[: cfg["publish"].get("tags_max", 12)],
            "categoryId": "20",  # Gaming
            "selfDeclaredMadeForKids": False,
        },
        "status": {
            "privacyStatus": cfg["publish"].get("privacy_status", "public"),
            # YouTube сам определит Shorts по формату 9:16 и длине <=60s
            "uploadStatus": "processed",
        },
    }
    media = MediaFileUpload(str(video_file), chunksize=8 * 1024 * 1024,
                            mimetype="video/mp4", resumable=True)
    try:
        req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
        resp = None
        while resp is None:
            status, resp = req.next_chunk()
            if status:
                log.info("Загрузка... %d%%", int(status.progress() * 100))
        vid = resp["id"]
        url = f"https://youtube.com/shorts/{vid}"
        log.info("ЗАГРУЖЕНО: %s | %s", title, url)
        _pin_comment(yt, vid, cfg)
        return {"id": vid, "url": url}
    except HttpError as e:
        log.error("YouTube API ошибка: %s", e)
        return None


def _pin_comment(yt, video_id: str, cfg) -> None:
    """Pinned-комментарий с рефералкой (видимость выше, чем в описании)."""
    try:
        c = yt.commentThreads().insert(part="snippet", body={
            "snippet": {
                "videoId": video_id,
                "topLevelComment": {"snippet": {
                    "textCanSerialize": True,
                    "text": f"⚡ Дешевые игры/валюта (рефералка, мне капля плюса):\n"
                            f"{cfg['funpay']['referral_url']}",
                }},
            }
        }).execute()
        cid = c["id"]
        yt.comments().setModerationStatus(id=cid, moderationStatus="heldForReview")
        # закрепить можно только со своего канала; пробуем:
        yt.commentThreads().setModerationStatus(
            id=cid, moderationStatus="published")
    except Exception as e:
        log.debug("Не удалось закрепить комментарий: %s", e)
