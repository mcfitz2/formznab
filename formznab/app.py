"""The Newznab HTTP API Prowlarr or Sonarr talks to."""

import hmac
import logging
import re
import threading
import time

from flask import Flask, Response, request

from formznab.config import Config
from formznab.matching import match_releases, search_names_of_episode
from formznab.prowlarr import ProwlarrClient, UpstreamError
from formznab.rss import SERIES_ID, build_caps, build_error, build_feed
from formznab.tvdb import TvdbClient

log = logging.getLogger(__name__)

KEYWORDS = ("f1", "formula1")
# Results to read per query. An RSS poll only needs the newest uploads. A whole
# season has more releases than SEASON_RESULTS, so a search for one episode
# asks for its race weekend by name instead.
RSS_RESULTS = 200
WEEKEND_RESULTS = 300
SEASON_RESULTS = 1000
CACHE_SECONDS = 60

_F1_QUERY = re.compile(r"\b(f1|formula ?(1|one))\b")


def is_f1_query(q, tvdbid):
    """False for a search that is about some other series."""
    if tvdbid and tvdbid != str(SERIES_ID):
        return False
    words = re.sub(r"[^a-z0-9]+", " ", (q or "").lower()).strip()
    return not words or bool(_F1_QUERY.search(words))


class TtlCache:
    """Remember successful results briefly. Failures are never cached."""

    def __init__(self, seconds, clock=time.monotonic):
        self._seconds, self._clock = seconds, clock
        self._lock = threading.Lock()
        self._entries = {}

    def get(self, key, compute):
        # One lock for everything: identical polls arriving together must not
        # each spend indexer API calls.
        with self._lock:
            now = self._clock()
            self._entries = {k: v for k, v in self._entries.items() if v[0] > now}
            if key not in self._entries:
                value = compute()
                self._entries[key] = (self._clock() + self._seconds, value)
            return self._entries[key][1]


def create_app(config=None, prowlarr=None, tvdb=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = config or Config.from_env()
    prowlarr = prowlarr or ProwlarrClient(
        config.prowlarr_url, config.prowlarr_api_key, config.indexer_ids
    )
    tvdb = tvdb or TvdbClient(config.tvdb_api_key, config.tvdb_pin)
    # Raw releases are cached per query set, so searches for several sessions of
    # one weekend share one set of indexer calls.
    cache = TtlCache(CACHE_SECONDS)
    app = Flask(__name__)

    def xml(body, status=200):
        return Response(body, status=status, mimetype="application/xml")

    def weekend_names(year, ep):
        """Search names for one episode's race weekend, or () if unknown."""
        number = re.search(r"\d+", ep)
        if not (year and number):
            return ()
        for episode in tvdb.episodes():
            if (episode.get("seasonNumber"), episode.get("number")) == (int(year), int(number.group())):
                return tuple(search_names_of_episode(episode.get("name")))
        return ()

    def releases(year, names):
        if names:
            queries = [f"{KEYWORDS[1]} {year} {name}" for name in names]
            return prowlarr.search(queries, WEEKEND_RESULTS)
        if year:
            return prowlarr.search([f"{k} {year}" for k in KEYWORDS], SEASON_RESULTS)
        return prowlarr.search(KEYWORDS, RSS_RESULTS)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/api")
    def api():
        args = request.args
        function = args.get("t", "")
        if function == "caps":
            return xml(build_caps())
        if config.api_key and not hmac.compare_digest(
            args.get("apikey", "").encode(), config.api_key.encode()
        ):
            return xml(build_error(100, "Incorrect user credentials"), 401)
        if function not in ("search", "tvsearch"):
            return xml(build_error(202, "No such function"), 400)

        season, ep = args.get("season", ""), args.get("ep", "")
        offset = args.get("offset", 0, type=int)
        # Every match is returned at once, so a second page is always empty.
        if offset > 0 or not is_f1_query(args.get("q"), args.get("tvdbid")):
            return xml(build_feed([]))
        year = re.search(r"\d+", season)
        year = year.group() if year else ""
        if year and int(year) < 1950:
            return xml(build_feed([]))  # season 5 of something else
        try:
            names = weekend_names(year, ep)
            found = cache.get((year, names), lambda: releases(year, names))
            matches = list(match_releases(found, tvdb.episodes(), season=season, ep=ep))
        except UpstreamError as e:
            # An error, not an empty feed: Prowlarr and Sonarr must see the outage.
            log.error("search failed: %s", e)
            return xml(build_error(900, str(e)), 502)
        log.info("season=%s ep=%s: %d of %d releases matched", season or "-", ep or "-", len(matches), len(found))
        return xml(build_feed(matches))

    return app
