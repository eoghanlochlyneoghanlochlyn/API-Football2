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

    def get(self, endpoint, params=None):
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
                errors = payload.get("errors")
                if errors:
                    raise ApiFootballError(f"{endpoint}: {errors}")
                return payload.get("response", [])
            except requests.RequestException as exc:
                last_error = str(exc)
                time.sleep(2 ** attempt)
        raise ApiFootballError(f"API request failed ({endpoint}): {last_error}")

    def get_all_pages(self, endpoint, params=None):
        params = dict(params or {})
        page = 1
        items = []
        while True:
            params["page"] = page
            payload = self.get(endpoint, params)
            items.extend(payload)
            # API-Football paginates large responses; stop when a page is short.
            if len(payload) < 100:
                break
            page += 1
        return items
