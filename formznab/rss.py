"""Build the Newznab XML. Standard library only."""

import xml.etree.ElementTree as ET

CATEGORY = "5000"
SERIES_ID = 387219


def _tostring(element):
    return ET.tostring(element, encoding="utf-8", xml_declaration=True)


def build_caps():
    caps = ET.Element("caps")
    ET.SubElement(caps, "server", version="1.0", title="Formznab")
    ET.SubElement(caps, "limits", max="1000", default="1000")
    ET.SubElement(caps, "registration", available="no", open="no")
    searching = ET.SubElement(caps, "searching")
    ET.SubElement(searching, "search", available="yes", supportedParams="q")
    # Without supportedParams Prowlarr never forwards season/ep/tvdbid searches.
    ET.SubElement(
        searching, "tv-search", available="yes", supportedParams="q,season,ep,tvdbid"
    )
    categories = ET.SubElement(caps, "categories")
    ET.SubElement(categories, "category", id=CATEGORY, name="Formula 1")
    return _tostring(caps)


def build_error(code, description):
    return _tostring(ET.Element("error", code=str(code), description=description))


def build_item(channel, match):
    """Append an <item> for one matched release to channel and return it."""
    release, episode = match["entry"], match["tvdb_episode"]
    season, number = str(episode["seasonNumber"]), str(episode["number"])

    item = ET.SubElement(channel, "item")
    # Sonarr ignores Newznab season/episode attributes and parses the title, which
    # it cannot do for most F1 names. nzbget/F1Rename relies on this exact prefix.
    ET.SubElement(item, "title").text = (
        f"Formula 1 S{season}E{number.zfill(2)} {release['title']}"
    )
    # Sonarr drops releases whose guid it already holds, and the same NZBs also
    # reach it from the indexer itself, with the unparsable title.
    ET.SubElement(item, "guid").text = "formula1-" + release["guid"]
    for name in ("link", "comments", "pubDate", "description"):
        ET.SubElement(item, name).text = release[name]
    ET.SubElement(item, "enclosure", release["enclosure"])
    ET.SubElement(item, "category").text = CATEGORY
    # Prowlarr drops results without a numeric category from the caps list.
    for name, value in (
        ("category", CATEGORY),
        ("season", "S" + season),
        ("episode", "E" + number.zfill(3)),
        ("tvdbid", str(SERIES_ID)),
    ):
        ET.SubElement(item, "newznab:attr", name=name, value=value)
    return item


def build_feed(matches):
    rss = ET.Element(
        "rss",
        {
            "version": "2.0",
            "xmlns:atom": "http://www.w3.org/2005/Atom",
            "xmlns:newznab": "http://www.newznab.com/DTD/2010/feeds/attributes/",
        },
    )
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "Formznab"
    ET.SubElement(channel, "description").text = "Formula 1 releases numbered for Sonarr"
    for match in matches:
        build_item(channel, match)
    return _tostring(rss)
