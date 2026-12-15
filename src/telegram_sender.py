"""Telegram transport. A notification is considered sent only after Telegram says ok=true."""
from __future__ import annotations

import json
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class TelegramError(RuntimeError):
    pass


def _credentials() -> tuple[str, str]:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        raise TelegramError("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is missing")
    return token, chat_id


def channel_post(message: str) -> str:
    footer = "🧠⚽️ @Hooshball"
    plain = str(message).rstrip()
    return plain if plain.splitlines()[-1:] == [footer] else f"{plain}\n\n{footer}"


def _request(url: str, data: bytes, headers: dict[str, str]) -> dict:
    for attempt in range(4):
        try:
            req = Request(url, data=data, headers=headers, method="POST")
            with urlopen(req, timeout=45) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if isinstance(payload, dict) and payload.get("ok") is True:
                return payload
            raise TelegramError("Telegram API rejected the notification")
        except HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(min(2 ** attempt, 8))
                continue
            try:
                detail = json.loads(exc.read().decode("utf-8")).get("description", "request rejected")
            except Exception:
                detail = "request rejected"
            raise TelegramError(f"Telegram HTTP {exc.code}: {detail}") from None
        except (URLError, TimeoutError, OSError) as exc:
            if attempt < 3:
                time.sleep(min(2 ** attempt, 8))
                continue
            raise TelegramError(f"Telegram network error ({type(exc).__name__})") from None
    raise TelegramError("Telegram notification failed after retries")


def send_text(message: str) -> None:
    token, chat_id = _credentials()
    text = re.sub(r"</?b>", "", channel_post(message))
    chunks, current = [], ""
    for line in text.splitlines():
        if len(current) + len(line) + 1 > 3800 and current:
            chunks.append(current)
            current = ""
        current += ("\n" if current else "") + line
    if current:
        chunks.append(current)
    for chunk in chunks:
        body = json.dumps({
            "chat_id": chat_id, "text": chunk,
            "disable_web_page_preview": True,
        }).encode("utf-8")
        _request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            body, {"Content-Type": "application/json"},
        )
        time.sleep(0.7)


def send_photo(photo: bytes, caption: str = "") -> None:
    token, chat_id = _credentials()
    boundary = f"----Hooshball{time.time_ns()}"
    chunks: list[bytes] = []

    def field(name: str, value: str) -> None:
        chunks.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
            value.encode("utf-8"), b"\r\n",
        ])

    field("chat_id", chat_id)
    if caption:
        field("caption", channel_post(caption)[:900])
    chunks.extend([
        f"--{boundary}\r\n".encode(),
        b'Content-Disposition: form-data; name="photo"; filename="hooshball.png"\r\n',
        b"Content-Type: image/png\r\n\r\n", photo, b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])
    response = _request(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        b"".join(chunks),
        {"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    time.sleep(0.7)
    result = response.get("result") if isinstance(response, dict) else None
    return result.get("message_id") if isinstance(result, dict) else None


def edit_photo(message_id: int, photo: bytes, caption: str = "") -> int | None:
    """Replace the media and caption of an existing Telegram photo message."""
    token, chat_id = _credentials()
    boundary = f"----HooshballEdit{time.time_ns()}"
    chunks: list[bytes] = []

    def field(name: str, value: str) -> None:
        chunks.extend([
            f"--{boundary}\\r\\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\\r\\n\\r\\n'.encode(),
            value.encode("utf-8"), b"\\r\\n",
        ])

    field("chat_id", chat_id)
    field("message_id", str(message_id))
    media = {
        "type": "photo",
        "media": "attach://photo",
        "caption": channel_post(caption)[:900],
    }
    field("media", json.dumps(media, ensure_ascii=False))
    chunks.extend([
        f"--{boundary}\\r\\n".encode(),
        b'Content-Disposition: form-data; name="photo"; filename="hooshball.png"\\r\\n',
        b"Content-Type: image/png\\r\\n\\r\\n", photo, b"\\r\\n",
        f"--{boundary}--\\r\\n".encode(),
    ])
    response = _request(
        f"https://api.telegram.org/bot{token}/editMessageMedia",
        b"".join(chunks),
        {"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    result = response.get("result") if isinstance(response, dict) else None
    return result.get("message_id") if isinstance(result, dict) else message_id
