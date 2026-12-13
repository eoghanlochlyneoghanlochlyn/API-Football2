"""BSD Football API v2 client with account-aware quota and retry handling."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from typing import Any

BASE_URL = "https://sports.bzzoiro.com/api/v2"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso(value: Any) -> datetime | None:
    try:
        raw = str(value or "").strip().replace("Z", "+00:00")
        if not raw:
            return None
        parsed = datetime.fromisoformat(raw)
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def parse_rate_limit(value: str | None) -> dict[str, Any]:
    """Parse BSD's documented Structured-Fields RateLimit item.

    BSD currently returns a value like: "football";r=7213;t=52800.
    """
    if not value:
        return {}
    parts = [part.strip() for part in value.split(";")]
    result: dict[str, Any] = {}
    if parts:
        result["scope"] = parts[0].strip('"')
    for part in parts[1:]:
        if "=" not in part:
            continue
        key, raw = (piece.strip() for piece in part.split("=", 1))
        if key in {"r", "t"}:
            try:
                result["remaining" if key == "r" else "reset_seconds"] = max(0, int(raw))
            except ValueError:
                continue
    return result


class BSDAPIError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


class BSDQuotaExhausted(BSDAPIError):
    def __init__(self, retry_after: int, accounts: list[str]):
        super().__init__(
            f"BSD daily quota is exhausted for all configured accounts; retry in {retry_after}s",
            429,
            "taster_exhausted",
        )
        self.retry_after = retry_after
        self.accounts = accounts


class BSDClient:
    """API client that treats keys from one BSD account as one shared quota.

    Preferred configuration:
      BZZOIRO_API_KEYS       one token per line
      BZZOIRO_API_KEY_GROUPS one account label per line, in the same order

    Keys carrying the same group label are routed through one logical account
    bucket. Different labels are kept separate even if their token strings are
    identical; this does not create additional upstream quota when the token
    belongs to the same BSD account. When groups are omitted, all configured
    keys are conservatively one account.
    Legacy BZZOIRO_API_KEY through BZZOIRO_API_KEY20 remain supported.
    """

    def __init__(
        self,
        token: str | None = None,
        timeout: int = 25,
        quota_state: dict[str, Any] | None = None,
    ):
        self.timeout = timeout
        self.quota_state = quota_state if quota_state is not None else {}
        self.request_count = 0
        self.image_request_count = 0
        self.success_count = 0
        self.failed_count = 0
        self.last_rate_limit: dict[str, Any] = {}
        self._quota_snapshot: dict[str, dict[str, Any]] = {}
        self._invalid_tokens: set[str] = set()
        self._group_cursor = 0
        self._group_request_count: dict[str, int] = {}
        self._key_cursor: dict[str, int] = {}

        if token is not None:
            raw_tokens = [token.strip()] if token.strip() else []
            raw_groups = ["default"] * len(raw_tokens)
        else:
            raw_tokens = []
            raw_groups = []
            multiline = os.getenv("BZZOIRO_API_KEYS", "")
            groups_text = os.getenv("BZZOIRO_API_KEY_GROUPS", "")
            if multiline.strip():
                raw_tokens = [line.strip() for line in multiline.splitlines() if line.strip()]
                supplied_groups = [line.strip() for line in groups_text.splitlines() if line.strip()]
                if supplied_groups and len(supplied_groups) != len(raw_tokens):
                    raise BSDAPIError(
                        "BZZOIRO_API_KEY_GROUPS must contain one non-empty account label per BZZOIRO_API_KEYS line"
                    )
                raw_groups = supplied_groups or ["default"] * len(raw_tokens)
            else:
                for number in range(1, 21):
                    name = "BZZOIRO_API_KEY" if number == 1 else f"BZZOIRO_API_KEY{number}"
                    value = os.getenv(name, "").strip()
                    if not value:
                        continue
                    account_name = "BZZOIRO_API_ACCOUNT" if number == 1 else f"BZZOIRO_API_ACCOUNT{number}"
                    group = os.getenv(account_name, "").strip() or "default"
                    raw_tokens.append(value)
                    raw_groups.append(group)

        # A token may intentionally be assigned to multiple logical groups.
        # Keep one slot per (group, token) pair: duplicate values across
        # different groups remain independently schedulable, while accidental
        # duplicate lines inside the same group do not cause redundant retries.
        self.tokens = []
        self.token_groups = []
        seen_group_tokens: set[tuple[str, str]] = set()
        for value, group in zip(raw_tokens, raw_groups):
            pair = (group, value)
            if pair in seen_group_tokens:
                continue
            seen_group_tokens.add(pair)
            self.tokens.append(value)
            self.token_groups.append(group)
        self.group_keys: dict[str, list[str]] = {}
        for value, group in zip(self.tokens, self.token_groups):
            self.group_keys.setdefault(group, []).append(value)
        self.groups = list(self.group_keys)
        scheduler_state = self.quota_state.get("_scheduler", {})
        if isinstance(scheduler_state, dict):
            try:
                self._group_cursor = int(scheduler_state.get("next_group_index", 0)) % max(1, len(self.groups))
            except (TypeError, ValueError):
                self._group_cursor = 0
        for group, keys in self.group_keys.items():
            saved_index = self.quota_state.get(group, {}).get("preferred_key_index")
            try:
                if saved_index is not None:
                    self._key_cursor[group] = int(saved_index) % len(keys)
            except (TypeError, ValueError):
                pass

        if not self.tokens:
            raise BSDAPIError(
                "No BSD API key configured. Set BZZOIRO_API_KEYS or BZZOIRO_API_KEY through BZZOIRO_API_KEY20."
            )

    @staticmethod
    def _header(headers: Any, name: str) -> str | None:
        try:
            value = headers.get(name)
        except AttributeError:
            value = None
        return str(value).strip() if value is not None else None

    @staticmethod
    def _retry_after(headers: Any, default: int = 1) -> int:
        raw = BSDClient._header(headers, "Retry-After")
        try:
            return max(1, min(int(float(raw)), 86400)) if raw else default
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _error_payload(error: HTTPError) -> dict[str, Any]:
        try:
            payload = json.loads(error.read().decode("utf-8"))
            return payload if isinstance(payload, dict) else {}
        except Exception:
            return {}

    def _record_quota(self, group: str, headers: Any) -> None:
        info = parse_rate_limit(self._header(headers, "RateLimit"))
        if not info:
            return
        self.last_rate_limit = info
        if info.get("scope") != "football" or "remaining" not in info:
            return
        snapshot = {"remaining": info["remaining"]}
        if "reset_seconds" in info:
            snapshot["reset_at"] = (utc_now() + timedelta(seconds=info["reset_seconds"])).isoformat()
        self._quota_snapshot[group] = snapshot
        # Persist only a real exhausted-account cooldown. Persisting the
        # changing remaining count on every poll would create a Git commit
        # every minute even when no match event changed.
        if info["remaining"] <= 0:
            self._block_group(group, info.get("reset_seconds", 60))

    def _block_group(self, group: str, seconds: int) -> None:
        until = utc_now() + timedelta(seconds=seconds)
        row = self.quota_state.setdefault(group, {})
        row["remaining"] = 0
        row["reset_at"] = until.isoformat()
        row["blocked_until"] = until.isoformat()

    def _group_remaining(self, group: str) -> int | None:
        row = self.quota_state.get(group, {})
        if not isinstance(row, dict):
            return None
        reset_at = parse_iso(row.get("reset_at") or row.get("blocked_until"))
        if reset_at and reset_at <= utc_now():
            row.pop("remaining", None)
            row.pop("reset_at", None)
            row.pop("blocked_until", None)
            return None
        remaining = row.get("remaining")
        try:
            return max(0, int(remaining)) if remaining is not None else None
        except (TypeError, ValueError):
            return None

    def _available_groups(self) -> list[str]:
        return [
            group for group in self.groups
            if self._group_remaining(group) is None or self._group_remaining(group) > 0
        ]

    def _select_group(self) -> str:
        available = self._available_groups()
        if not available:
            waits = []
            for group in self.groups:
                row = self.quota_state.get(group, {})
                reset = parse_iso(row.get("reset_at") or row.get("blocked_until")) if isinstance(row, dict) else None
                if reset:
                    waits.append(max(1, int((reset - utc_now()).total_seconds())))
            raise BSDQuotaExhausted(min(waits) if waits else 60, self.groups)

        known = [(self._group_remaining(group), group) for group in available]
        unknown = [group for remaining, group in known if remaining is None]
        if unknown:
            chosen = unknown[self._group_cursor % len(unknown)]
        else:
            highest = max(int(remaining or 0) for remaining, _ in known)
            best = [group for remaining, group in known if int(remaining or 0) == highest]
            chosen = best[self._group_cursor % len(best)]

        # Persist the next account group so each five-minute GitHub Actions
        # process continues the rotation instead of restarting at account 1.
        self._group_cursor = (self.groups.index(chosen) + 1) % max(1, len(self.groups))
        if len(self.groups) > 1:
            self.quota_state.setdefault("_scheduler", {})["next_group_index"] = self._group_cursor
        return chosen

    def _next_key(self, group: str) -> str | None:
        keys = self.group_keys[group]
        start = self._key_cursor.get(group, 0)
        for offset in range(len(keys)):
            index = (start + offset) % len(keys)
            token = keys[index]
            if token not in self._invalid_tokens:
                self._key_cursor[group] = (index + 1) % len(keys)
                return token
        return None

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        clean_path = "/" + path.lstrip("/")
        query = urlencode({k: v for k, v in (params or {}).items() if v is not None})
        url = f"{BASE_URL}{clean_path}" + (f"?{query}" if query else "")
        last_error: BSDAPIError | None = None
        groups_tried: set[str] = set()

        while len(groups_tried) < len(self.groups):
            group = self._select_group()
            if group in groups_tried:
                alternatives = [item for item in self._available_groups() if item not in groups_tried]
                if not alternatives:
                    break
                group = alternatives[0]
            groups_tried.add(group)

            # A 401 invalidates only this token, not every key attached to the
            # same account. Try the remaining keys in this account group first.
            while True:
                token = self._next_key(group)
                if token is None:
                    break

                rotate_account = False
                for attempt in range(4):
                    request = Request(
                        url,
                        headers={
                            "Accept": "application/json",
                            "Authorization": f"Token {token}",
                            "User-Agent": "Hooshball-LiveBot/2.0",
                        },
                        method="GET",
                    )
                    self.request_count += 1
                    self._group_request_count[group] = self._group_request_count.get(group, 0) + 1
                    try:
                        with urlopen(request, timeout=self.timeout) as response:
                            raw = response.read()
                            headers = response.headers
                        self.success_count += 1
                        self._record_quota(group, headers)
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                        return payload
                    except HTTPError as exc:
                        payload = self._error_payload(exc)
                        code = str(payload.get("code") or "").strip().lower()
                        rate_info = parse_rate_limit(self._header(exc.headers, "RateLimit"))
                        default_retry = max(1, int(rate_info.get("reset_seconds") or 1))
                        if code == "taster_exhausted" and self._header(exc.headers, "Retry-After") is None and "reset_seconds" not in rate_info:
                            now = utc_now()
                            midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                            default_retry = max(1, int((midnight - now).total_seconds()))
                        retry_after = self._retry_after(exc.headers, default_retry)
                        self._record_quota(group, exc.headers)

                        if exc.code == 401:
                            self._invalid_tokens.add(token)
                            # Remember the next candidate so a persistently bad
                            # token is not retried on every one-minute workflow run.
                            self.quota_state.setdefault(group, {})["preferred_key_index"] = self._key_cursor.get(group, 0)
                            self.failed_count += 1
                            last_error = BSDAPIError(
                                f"BSD API rejected a configured key on {clean_path}", 401, code or None
                            )
                            rotate_account = False
                            break

                        if exc.code == 429 and code == "taster_exhausted":
                            self.failed_count += 1
                            self._block_group(group, retry_after)
                            last_error = BSDAPIError(
                                f"BSD daily quota exhausted for account group {group!r}", 429, code
                            )
                            rotate_account = True
                            break

                        if exc.code == 429 and attempt < 3:
                            # This is the per-IP burst limit, not a daily quota.
                            time.sleep(retry_after)
                            continue

                        if exc.code in (500, 502, 503, 504) and attempt < 3:
                            time.sleep(min(2 ** attempt, 8))
                            continue

                        self.failed_count += 1
                        raise BSDAPIError(
                            f"BSD API HTTP {exc.code} on {clean_path}", exc.code, code or None
                        ) from None
                    except (URLError, TimeoutError, OSError) as exc:
                        if attempt < 3:
                            time.sleep(min(2 ** attempt, 8))
                            continue
                        self.failed_count += 1
                        raise BSDAPIError(
                            f"BSD API network error ({type(exc).__name__}) on {clean_path}"
                        ) from None
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        self.failed_count += 1
                        raise BSDAPIError(f"BSD API returned invalid JSON on {clean_path}") from None

                if rotate_account:
                    break
                # A 401 breaks only the per-token retry loop; ask _next_key
                # for another valid token in the same BSD account group.

        if all(self._group_remaining(group) == 0 for group in self.groups):
            waits = []
            for group in self.groups:
                row = self.quota_state.get(group, {})
                reset = parse_iso(row.get("reset_at") or row.get("blocked_until")) if isinstance(row, dict) else None
                if reset:
                    waits.append(max(1, int((reset - utc_now()).total_seconds())))
            raise BSDQuotaExhausted(min(waits) if waits else 60, self.groups)
        if last_error is not None:
            raise last_error
        raise BSDAPIError(f"BSD API request failed on {clean_path}")

    @staticmethod
    def rows(
        payload: Any,
        keys: tuple[str, ...] = ("results", "events", "fixtures", "matches", "data", "changes", "commentary"),
    ) -> list[dict[str, Any]]:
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

    def all_pages(
        self,
        path: str,
        params: dict[str, Any],
        page_size: int = 200,
        keys: tuple[str, ...] = ("results", "events", "fixtures", "matches", "data"),
    ) -> list[dict[str, Any]]:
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

    def event_resource(self, event_id: str | int, resource: str, params: dict[str, Any] | None = None) -> Any:
        return self.get(f"/events/{event_id}/{resource.strip('/')}/", params)

    def image(self, kind: str, entity_id: Any) -> bytes | None:
        if entity_id in (None, "", 0, "0"):
            return None
        variants = ("?bg=transparent", "") if kind == "team" else ("",)
        for suffix in variants:
            url = f"https://sports.bzzoiro.com/img/{kind}/{entity_id}/{suffix}"
            try:
                req = Request(url, headers={"User-Agent": "Hooshball-Graphics/2.0"})
                self.image_request_count += 1
                with urlopen(req, timeout=12) as response:
                    raw = response.read()
                if (
                    raw[:8] == bytes.fromhex("89504e470d0a1a0a")
                    or raw[:3] == bytes.fromhex("ffd8ff")
                    or raw[:4] == b"RIFF"
                ):
                    return raw
            except (HTTPError, URLError, TimeoutError, OSError):
                continue
        return None

    def quota_report(self) -> dict[str, Any]:
        return {
            "requests_this_run": self.request_count,
            "image_download_attempts": self.image_request_count,
            "successful_requests": self.success_count,
            "failed_requests": self.failed_count,
            "accounts": {
                group: {
                    "requests_this_run": self._group_request_count.get(group, 0),
                    "remaining": self._quota_snapshot.get(group, {}).get("remaining", self._group_remaining(group)),
                    "reset_at": self._quota_snapshot.get(group, {}).get("reset_at", self.quota_state.get(group, {}).get("reset_at")),
                }
                for group in self.groups
            },
        }
