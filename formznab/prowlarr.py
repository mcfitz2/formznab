"""Search usenet indexers through Prowlarr's per-indexer Newznab endpoint."""

import logging
import xml.etree.ElementTree as ET

import requests

log = logging.getLogger(__name__)

# (connect, read) seconds; without it one hung upstream wedges a request forever.
TIMEOUT = (5, 60)
PAGE_SIZE = 100
NZB_TYPE = "application/x-nzb"
FIELDS = ("title", "guid", "link", "comments", "pubDate", "description")


class UpstreamError(Exception):
    """An upstream service failed. The message is safe to log and return."""


def parse_feed(body):
    """Return (number of items in the feed, the usable usenet releases)."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise UpstreamError("Prowlarr returned something that is not XML") from None
    if root.tag == "error":
        raise UpstreamError(f"Prowlarr returned Newznab error {root.get('code')}")
    items = root.findall("./channel/item")
    releases = []
    for item in items:
        release = {name: item.findtext(name) or "" for name in FIELDS}
        enclosure = item.find("enclosure")
        # A torrent offered as an NZB would only fail later, in the download client.
        if enclosure is None or enclosure.get("type") != NZB_TYPE:
            continue
        if not (release["title"] and release["guid"] and release["pubDate"]):
            continue
        release["enclosure"] = dict(enclosure.attrib)
        releases.append(release)
    return len(items), releases


class ProwlarrClient:
    def __init__(self, url, api_key, indexer_ids, session=None):
        self.url = url
        self.indexer_ids = indexer_ids
        self.session = session or requests.Session()
        # A header, not a query parameter: requests puts URLs in its exceptions.
        self.session.headers.update({"X-Api-Key": api_key, "User-Agent": "formznab"})

    def _page(self, indexer_id, query, offset):
        params = {
            "t": "search",
            "q": query,
            "cat": "5000",
            "extended": "1",
            "limit": PAGE_SIZE,
            "offset": offset,
        }
        try:
            response = self.session.get(
                f"{self.url}/{indexer_id}/api", params=params, timeout=TIMEOUT
            )
        except requests.RequestException as e:
            raise UpstreamError(f"Prowlarr request failed: {type(e).__name__}") from None
        if response.status_code != 200:
            raise UpstreamError(f"Prowlarr answered HTTP {response.status_code}")
        return parse_feed(response.content)

    def _search_indexer(self, indexer_id, queries, max_results):
        found = []
        for query in queries:
            for offset in range(0, max_results, PAGE_SIZE):
                count, releases = self._page(indexer_id, query, offset)
                found.extend(releases)
                if count < PAGE_SIZE:
                    break
        return found

    def search(self, queries, max_results):
        """Search every configured indexer and drop duplicate guids.

        One failing indexer is logged and skipped. If all of them fail this
        raises, so that an outage never looks like "no releases".
        """
        found, errors = {}, []
        for indexer_id in self.indexer_ids:
            try:
                releases = self._search_indexer(indexer_id, queries, max_results)
            except UpstreamError as e:
                log.warning("indexer %s: %s", indexer_id, e)
                errors.append(e)
                continue
            for release in releases:
                found.setdefault(release["guid"], release)
        if len(errors) == len(self.indexer_ids):
            raise errors[0]
        return list(found.values())
