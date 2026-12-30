"""Tests for the HTTP API, the Prowlarr and TVDB clients, and the config."""

import unittest
import xml.etree.ElementTree as ET

import requests

from formznab.app import create_app
from formznab.config import Config, ConfigError
from formznab.prowlarr import ProwlarrClient, UpstreamError, parse_feed
from formznab.tvdb import CACHE_SECONDS, TvdbClient

ENV = {
    "PROWLARR_URL": "http://prowlarr:9696/",
    "PROWLARR_API_KEY": "secret-key",
    "PROWLARR_INDEXER_IDS": "1, 7",
    "TVDB_API_KEY": "tvdb",
}
EPISODES = [
    {"id": 1, "name": "Qatar (Practice 1)", "aired": "2026-11-27", "seasonNumber": 2026, "number": 115},
    {"id": 2, "name": "Qatar (Race)", "aired": "2026-11-29", "seasonNumber": 2026, "number": 119},
]
PRACTICE = "Formula1.2026.Qatar.Grand.Prix.Practice.One.1080p.WEB.h264-BILLIE"
RACE = "Formula1.2026.Qatar.Grand.Prix.1080p.WEB.H.264-BILLIE"


def item(title, guid, pub, kind="application/x-nzb"):
    return (
        f"<item><title>{title}</title><guid>{guid}</guid><link>http://p/{guid}?a=1&amp;b=2</link>"
        f"<pubDate>{pub}</pubDate>"
        f'<enclosure url="http://p/{guid}?a=1&amp;b=2" length="5" type="{kind}"/></item>'
    )


def feed(*items):
    return f"<rss><channel>{''.join(items)}</channel></rss>".encode()


GOOD_FEED = feed(
    item(PRACTICE, "g1", "Fri, 27 Nov 2026 18:00:00 +0000"),
    item(RACE, "g2", "Sun, 29 Nov 2026 19:00:00 +0000"),
    item("Formula1.2026.Qatar.Grand.Prix.Teds.Notebook.720p", "g3", "Sun, 29 Nov 2026 19:00:00 +0000"),
)


class FakeResponse:
    def __init__(self, status=200, content=b"", body=None):
        self.status_code, self.content, self._body = status, content, body

    def json(self):
        return self._body


class FakeSession:
    """Answers with handler(method, url, params) and records the calls."""

    def __init__(self, handler):
        self.headers, self.calls, self.handler = {}, [], handler

    def request(self, method, url, params=None, **kwargs):
        self.calls.append((url, params))
        result = self.handler(method, url, params)
        if isinstance(result, Exception):
            raise result
        return result

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)


class FakeTvdb:
    def episodes(self):
        return EPISODES


class ApiTest(unittest.TestCase):
    def client(self, handler=None, **env):
        config = Config.from_env({**ENV, **env})
        self.session = FakeSession(handler or (lambda *a: FakeResponse(content=GOOD_FEED)))
        prowlarr = ProwlarrClient(
            config.prowlarr_url, config.prowlarr_api_key, config.indexer_ids, self.session
        )
        return create_app(config, prowlarr, FakeTvdb()).test_client()

    def titles(self, response):
        self.assertEqual(response.status_code, 200)
        return [e.text for e in ET.fromstring(response.data).findall("./channel/item/title")]

    def test_caps_advertise_tv_search_parameters(self):
        root = ET.fromstring(self.client().get("/api?t=caps").data)
        self.assertEqual(root.tag, "caps")
        self.assertIn("season,ep", root.find("./searching/tv-search").get("supportedParams"))
        self.assertEqual(self.session.calls, [])

    def test_episode_search_returns_only_that_episode(self):
        response = self.client().get("/api?t=tvsearch&season=2026&ep=119&tvdbid=387219")
        self.assertEqual(self.titles(response), [f"Formula 1 S2026E119 {RACE}"])

    def test_item_fields_survive(self):
        response = self.client().get("/api?t=tvsearch&season=2026&ep=119")
        found = ET.fromstring(response.data).find("./channel/item")
        self.assertEqual(found.findtext("guid"), "formula1-g2")
        self.assertEqual(found.find("enclosure").get("url"), "http://p/g2?a=1&b=2")
        self.assertEqual(found.find("enclosure").get("type"), "application/x-nzb")

    def test_searches_for_other_series_cost_no_indexer_calls(self):
        client = self.client()
        for query in (
            "tvdbid=81189&season=2026&ep=1",
            "q=Survivor&season=2026&ep=1",
            "season=5&ep=1",
            "season=2026&offset=100",
        ):
            self.assertEqual(self.titles(client.get("/api?t=tvsearch&" + query)), [], query)
        self.assertEqual(self.session.calls, [])

    def test_formula_1_spellings_are_accepted(self):
        client = self.client()
        for q in ("Formula 1", "formula1", "F1", "Formula.One", "Formula 1 2026"):
            response = client.get("/api", query_string={"t": "tvsearch", "q": q, "season": "2026"})
            self.assertEqual(len(self.titles(response)), 2, q)

    def test_sessions_of_a_weekend_share_one_set_of_calls(self):
        client = self.client()
        client.get("/api?t=tvsearch&season=2026&ep=115")
        calls = len(self.session.calls)
        client.get("/api?t=tvsearch&season=2026&ep=119")
        self.assertEqual(len(self.session.calls), calls)

    def test_episode_search_asks_for_the_weekend_by_name(self):
        self.client().get("/api?t=tvsearch&season=2026&ep=119")
        queries = {p["q"] for _, p in self.session.calls}
        self.assertEqual(queries, {"formula1 2026 Qatar", "formula1 2026 Lusail"})

    def test_unknown_episode_falls_back_to_the_season(self):
        self.client().get("/api?t=tvsearch&season=2026&ep=1")
        self.assertEqual({p["q"] for _, p in self.session.calls}, {"f1 2026", "formula1 2026"})

    def test_outage_is_an_error_and_is_not_cached(self):
        state = {"status": 500}
        client = self.client(lambda *a: FakeResponse(state["status"], GOOD_FEED))
        response = client.get("/api?t=tvsearch&season=2026")
        self.assertEqual(response.status_code, 502)
        self.assertEqual(ET.fromstring(response.data).tag, "error")
        state["status"] = 200
        self.assertEqual(len(self.titles(client.get("/api?t=tvsearch&season=2026"))), 2)

    def test_exceptions_never_leak_the_url(self):
        client = self.client(lambda *a: requests.ConnectionError("http://p/?apikey=secret-key"))
        response = client.get("/api?t=search")
        self.assertEqual(response.status_code, 502)
        self.assertNotIn(b"secret-key", response.data)

    def test_api_key_is_enforced_when_set(self):
        client = self.client(API_KEY="mine")
        self.assertEqual(client.get("/api?t=search").status_code, 401)
        self.assertEqual(client.get("/api?t=search&apikey=wrong").status_code, 401)
        self.assertEqual(client.get("/api?t=search&apikey=mine").status_code, 200)

    def test_unknown_function_and_health(self):
        client = self.client()
        self.assertEqual(client.get("/api?t=movie").status_code, 400)
        self.assertEqual(client.get("/healthz").status_code, 200)


class ProwlarrTest(unittest.TestCase):
    def test_one_failing_indexer_does_not_hide_the_other(self):
        session = FakeSession(
            lambda m, url, p: FakeResponse(503) if "/1/" in url else FakeResponse(content=GOOD_FEED)
        )
        client = ProwlarrClient("http://p", "k", (1, 7), session)
        with self.assertLogs("formznab.prowlarr", "WARNING"):
            self.assertEqual(len(client.search(["f1"], 100)), 3)

    def test_pages_until_a_short_page_or_the_limit(self):
        full = feed(*(item("t", f"g{i}", "x") for i in range(100)))
        session = FakeSession(lambda m, u, p: FakeResponse(content=full if p["offset"] < 200 else feed()))
        ProwlarrClient("http://p", "k", (1,), session).search(["f1"], 1000)
        self.assertEqual([p["offset"] for _, p in session.calls], [0, 100, 200])
        session.calls.clear()
        ProwlarrClient("http://p", "k", (1,), session).search(["f1"], 200)
        self.assertEqual(len(session.calls), 2)

    def test_torrents_are_counted_but_dropped(self):
        body = feed(item(RACE, "g", "x", "application/x-bittorrent"))
        self.assertEqual(parse_feed(body), (1, []))

    def test_error_document_and_bad_xml(self):
        for body in (b'<error code="100" description="no"/>', b"<!DOCTYPE html><p>blocked"):
            with self.assertRaises(UpstreamError):
                parse_feed(body)

    def test_key_travels_in_a_header(self):
        session = FakeSession(lambda *a: FakeResponse(content=feed()))
        ProwlarrClient("http://p", "k", (1,), session).search(["f1"], 100)
        self.assertEqual(session.headers["X-Api-Key"], "k")
        self.assertNotIn("apikey", session.calls[0][1])


class TvdbTest(unittest.TestCase):
    def setUp(self):
        self.down, self.now = False, 0.0

    def handler(self, method, url, params):
        if self.down:
            return FakeResponse(503)
        if url.endswith("/login"):
            return FakeResponse(body={"data": {"token": "t"}})
        page = params["page"]
        return FakeResponse(
            body={"data": {"episodes": [EPISODES[page]]}, "links": {"next": "x" if page == 0 else None}}
        )

    def test_pages_caches_and_survives_an_outage(self):
        session = FakeSession(self.handler)
        client = TvdbClient("k", session=session, clock=lambda: self.now)
        self.assertEqual(client.episodes(), EPISODES)
        client.episodes()
        self.assertEqual(len(session.calls), 3)
        self.down, self.now = True, CACHE_SECONDS + 1
        with self.assertLogs("formznab.tvdb", "WARNING"):
            self.assertEqual(client.episodes(), EPISODES)

    def test_outage_without_a_cache_raises(self):
        self.down = True
        with self.assertRaises(UpstreamError):
            TvdbClient("k", session=FakeSession(self.handler)).episodes()


class ConfigTest(unittest.TestCase):
    def test_reads_the_environment(self):
        config = Config.from_env(ENV)
        self.assertEqual(config.prowlarr_url, "http://prowlarr:9696")
        self.assertEqual(config.indexer_ids, (1, 7))

    def test_rejects_missing_or_bad_values(self):
        for name in ENV:
            with self.assertRaises(ConfigError):
                Config.from_env({**ENV, name: ""})
        for ids in ("0", "a", "1,x", "-1", ","):
            with self.assertRaises(ConfigError):
                Config.from_env({**ENV, "PROWLARR_INDEXER_IDS": ids})


if __name__ == "__main__":
    unittest.main()
