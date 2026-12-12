"""Small, retrying BSD Football API v2 client. Never logs credentials or full URLs."""
from __future__ import annotations

import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from typing import Any

BASE_URL = "https://sports.bzzoiro.com/api/v2"


class BSDAPIError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class BSDClient:
    def __init__(self, token: str | None = None, timeout: int = 25):
        if token is not None:
            tokens = [token.strip()] if token.strip() else []
        else:
            tokens = []
            for number in range(1, 21):
                name = "BZZOIRO_API_KEY" if number == 1 else f"BZZOIRO_API_KEY{number}"
                value = os.getenv(name, "").strip()
                if value:
                    tokens.append(value)
        self.tokens = tokens
        self.token_index = 0
        self.timeout = timeout
        if not self.tokens:
            raise BSDAPIError("No BSD API key configured (BZZOIRO_API_KEY through BZZOIRO_API_KEY20)")

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        query = urlencode({k: v for k, v in (params or {}).items() if v is not None})
        url = f"{BASE_URL}{path}" + (f"?{query}" if query else "")
        last_error: BSDAPIError | None = None

        # Rotate across configured keys to spread request volume. If a key is
        # rejected or rate-limited, immediately retry this request with the
        # next configured key. Credentials are never included in exceptions.
        for key_offset in range(len(self.tokens)):
            key_index = (self.token_index + key_offset) % len(self.tokens)
            token = self.tokens[key_index]
            headers = {
                "Accept": "application/json",
                "Authorization": f"Token {token}",
                "User-Agent": "Hooshball-LiveBot/1.0",
            }
            retry_with_next_key = False
            for attempt in range(4):
                request = Request(url, headers=headers, method="GET")
                try:
                    with urlopen(request, timeout=self.timeout) as response:
                        raw = response.read()
                    payload = json.loads(raw.decode("utf-8")) if raw else {}
                    self.token_index = (key_index + 1) % len(self.tokens)
                    return payload
                except HTTPError as exc:
                    if exc.code in (401, 403, 429):
                        last_error = BSDAPIError(f"BSD API HTTP {exc.code} on {path}", exc.code)
                        retry_with_next_key = True
                        break
                    if exc.code in (500, 502, 503, 504) and attempt < 3:
                        time.sleep(min(2 ** attempt, 8))
                        continue
                    raise BSDAPIError(f"BSD API HTTP {exc.code} on {path}", exc.code) from None
                except (URLError, TimeoutError, OSError) as exc:
                    if attempt < 3:
                        time.sleep(min(2 ** attempt, 8))
                        continue
                    raise BSDAPIError(f"BSD API network error ({type(exc).__name__})") from None
                except (UnicodeDecodeError, json.JSONDecodeError):
                    raise BSDAPIError(f"BSD API returned invalid JSON on {path}") from None
            if not retry_with_next_key:
                break

        if last_error is not None:
            raise last_error
        raise BSDAPIError(f"BSD API request failed on {path}")

    @staticmethod
    def rows(payload: Any, keys: tuple[str, ...] = ("results", "events", "fixtures", "matches", "data")) -> list[dict[str, Any]]:
        if isinstance(payload, list):
            return [x for x in payload if isinstance(x, dict)]
        if not isinstance(payload, dict):
            return []
        for key in keys:
            value = payload.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
            if isinstance(value, dict):
                nested = BSDClient.rows(value, keys)
                if nested:
                    return nested
        return []

    def all_pages(self, path: str, params: dict[str, Any], page_size: int = 200,
                  keys: tuple[str, ...] = ("results", "events", "fixtures", "matches", "data")) -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []
        offset = 0
        while offset < 10000:
            page_params = {**params, "limit": page_size, "offset": offset}
            payload = self.get(path, page_params)
            page = self.rows(payload, keys)
            output.extend(page)
            if len(page) < page_size:
                break
            offset += len(page)
            count = payload.get("count") if isinstance(payload, dict) else None
            try:
                if count is not None and offset >= int(count):
                    break
            except (TypeError, ValueError):
                pass
        return output

    def event(self, event_id: str | int) -> dict[str, Any]:
        payload = self.get(f"/events/{event_id}/")
        if not isinstance(payload, dict):
            raise BSDAPIError(f"BSD returned an invalid event detail for {event_id}")
        return payload

    def event_resource(self, event_id: str | int, resource: str) -> Any:
        return self.get(f"/events/{event_id}/{resource.strip('/')}/")

    def image(self, kind: str, entity_id: Any) -> bytes | None:
        if entity_id in (None, "", 0, "0"):
            return None
        variants = ("?bg=transparent", "") if kind == "team" else ("",)
        for suffix in variants:
            url = f"https://sports.bzzoiro.com/img/{kind}/{entity_id}/{suffix}"
            try:
                req = Request(url, headers={"User-Agent": "Hooshball-Graphics/1.0"})
                with urlopen(req, timeout=12) as response:
                    raw = response.read()
                if raw[:8] == bytes.fromhex("89504e470d0a1a0a") or raw[:3] == bytes.fromhex("ffd8ff") or raw[:4] == b"RIFF":
                    return raw
            except (HTTPError, URLError, TimeoutError, OSError):
                continue
        return None
