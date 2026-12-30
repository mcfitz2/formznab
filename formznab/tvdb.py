"""Fetch the Formula 1 episode list from TheTVDB (API v4)."""

import logging
import threading
import time

import requests

from formznab.prowlarr import UpstreamError
from formznab.rss import SERIES_ID

log = logging.getLogger(__name__)

BASE_URL = "https://api4.thetvdb.com/v4"
TIMEOUT = (5, 30)
CACHE_SECONDS = 60 * 60
MAX_PAGES = 50


class TvdbClient:
    def __init__(self, api_key, pin="", session=None, clock=time.monotonic):
        self._credentials = {"apikey": api_key}
        if pin:
            self._credentials["pin"] = pin
        self._session = session or requests.Session()
        self._clock = clock
        self._lock = threading.Lock()
        self._episodes = None
        self._expires = 0.0

    def _request(self, method, path, **kwargs):
        try:
            response = self._session.request(method, BASE_URL + path, timeout=TIMEOUT, **kwargs)
            if response.status_code != 200:
                raise UpstreamError(f"TVDB answered HTTP {response.status_code}")
            return response.json()
        except requests.RequestException as e:
            raise UpstreamError(f"TVDB request failed: {type(e).__name__}") from None

    def _fetch(self):
        token = self._request("POST", "/login", json=self._credentials)["data"]["token"]
        headers = {"Authorization": f"Bearer {token}"}
        episodes = []
        for page in range(MAX_PAGES):
            body = self._request(
                "GET",
                f"/series/{SERIES_ID}/episodes/default",
                params={"page": page},
                headers=headers,
            )
            episodes.extend((body.get("data") or {}).get("episodes") or [])
            if not (body.get("links") or {}).get("next"):
                break
        if not episodes:
            raise UpstreamError("TVDB returned no episodes")
        return episodes

    def episodes(self):
        """The episode list, cached. An expired list is kept if TVDB is down."""
        with self._lock:
            if self._episodes is None or self._clock() >= self._expires:
                try:
                    self._episodes = self._fetch()
                    self._expires = self._clock() + CACHE_SECONDS
                except UpstreamError as e:
                    if self._episodes is None:
                        raise
                    log.warning("keeping the cached episode list: %s", e)
            return self._episodes
