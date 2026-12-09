import os
import time
import requests
from config import API_BASE_URL

class ApiFootballError(RuntimeError):
    pass

class ApiFootballClient:
    def __init__(self):
        key = os.getenv("API_FOOTBALL_KEY")
        if not key:
            raise ApiFootballError("Missing API_FOOTBALL_KEY environment variable")
        self.session = requests.Session()
        self.session.headers.update({"x-apisports-key": key})

    def _request_json(self, endpoint, params=None):
        url = f"{API_BASE_URL}/{endpoint.lstrip('/')}"
        last_error = None
        for attempt in range(3):
            try:
                response = self.session.get(url, params=params or {}, timeout=30)
                if response.status_code in (429, 500, 502, 503, 504):
                    last_error = f"HTTP {response.status_code}: {response.text[:300]}"
                    time.sleep(2 ** attempt)
                    continue
                response.raise_for_status()
                payload = response.json()
                if payload.get("errors"):
                    raise ApiFootballError(f"{endpoint}: {payload['errors']}")
                return payload
            except requests.RequestException as exc:
                last_error = str(exc)
                time.sleep(2 ** attempt)
        raise ApiFootballError(f"API request failed ({endpoint}): {last_error}")

    def get(self, endpoint, params=None):
        return self._request_json(endpoint, params).get("response", [])

    def get_all_pages(self, endpoint, params=None):
        params = dict(params or {})
        first = self._request_json(endpoint, {**params, "page": 1})
        items = list(first.get("response", []))
        paging = first.get("paging") or {}
        total_pages = int(paging.get("total", 1) or 1)
        for page in range(2, total_pages + 1):
            payload = self._request_json(endpoint, {**params, "page": page})
            items.extend(payload.get("response", []))
        return items
