"""Deterministic release -> TVDB episode matching for the formula1 shim.

Standard library only, and nothing in here touches the network or the
environment; formznab.app feeds it the indexer and TVDB data.

A release is matched in four steps:

1. Series gate: the title must be a Formula 1 session release, not IndyCar,
   F1 Academy, a pre/post show, a notebook, a press conference, a movie...
2. Tokenise: every comparison is on whole tokens or whole token sequences, so
   the synonym "Spa" can never match inside "Spain".
3. Session type is parsed in a fixed order (sprint qualifying before sprint
   before qualifying before race) and must equal the TVDB episode's type.
4. The release date picks the candidate episodes; a location named in the
   title is a veto on top of that, never the primary key.
"""

from __future__ import annotations

import datetime
import re
import unicodedata
from email.utils import parsedate_to_datetime

# ---------------------------------------------------------------------------
# Tunables. The date numbers come from the replay in
# tests/test_matching.py::DateWindowStatistics, not from a guess.
# ---------------------------------------------------------------------------

# A release is normally posted on the day of the session or shortly after.
# aired is a calendar date and pubDate is UTC, so allow one day of slack on
# the early side.
DATE_WINDOW_BEFORE_DAYS = 1
DATE_WINDOW_AFTER_DAYS = 7

# Late re-uploads (a qualifying session posted weeks later) are accepted only
# when the title itself names the location, the year and the session, and
# exactly one episode fits. Without a location the date window is the only
# thing standing between a release and the wrong weekend, so it stays strict.
LATE_UPLOAD_MAX_DAYS = 366

# ---------------------------------------------------------------------------
# Series gate. One list, one place.
# ---------------------------------------------------------------------------

# Whole tokens that mean "this is not a Formula 1 session recording".
REJECT_TOKENS = frozenset(
    """
    indycar indy nxt academy f2 f3 f1live f1kids
    pre post show shows
    notebook notedbook teds analysis
    kids movie film magazine documentary
    conference press interview
    warm warmup wrap preview recap highlights uncut paddock chequered checkered
    shakedown test testing
    countdown grid part build podium reaction
    """.split()
)

# ---------------------------------------------------------------------------
# Locations. Key = the TVDB spelling of the location, value = synonyms, each a
# whole-token sequence. Short codes are safe because they only match a whole
# token ("us" can never match inside "russia").
# ---------------------------------------------------------------------------

COUNTRY_SYNONYMS = {
    "Great Britain": ["UK", "Britain", "British", "Great Britain", "Silverstone", "England", "GBR"],
    "Italy": ["Italy", "Italian", "Monza", "ITA"],
    "Emilia-Romagna": ["Emilia Romagna", "Emilia", "Romagna", "Imola", "San Marino"],
    "Australia": ["Australia", "Australian", "Melbourne", "AUS"],
    "Bahrain": ["Bahrain", "Sakhir", "BRN"],
    "Saudi Arabia": ["Saudi Arabia", "Saudi Arabian", "Saudi", "Arabia Saudita", "Jeddah", "KSA"],
    "Japan": ["Japan", "Suzuka", "Japanese", "JPN"],
    "China": ["China", "Shanghai", "Chinese", "CHN"],
    "United States": ["USA", "USGP", "United States", "United States of America", "American", "Austin", "COTA", "US", "America", "Texas"],
    "Miami": ["Miami"],
    "Las Vegas": ["Las Vegas", "Vegas"],
    "Azerbaijan": ["Azerbaijan", "Baku", "AZE"],
    "Netherlands": ["Netherlands", "Dutch", "Zandvoort", "NED"],
    "Monaco": ["Monaco", "Monte Carlo", "MON"],
    "Canada": ["Canada", "Montreal", "Canadian", "CAN"],
    "Austria": ["Austria", "Spielberg", "Austrian", "Red Bull Ring", "AUT"],
    "Singapore": ["Singapore", "Marina Bay", "SGP"],
    "Hungary": ["Hungary", "Budapest", "Hungarian", "Hungaroring", "HUN"],
    "Belgium": ["Belgium", "Spa", "Spa Francorchamps", "Belgian", "BEL"],
    "Mexico": ["Mexico", "Mexico City", "Mexican", "MEX"],
    "Brazil": ["Brazil", "Brasil", "Sao Paulo", "Interlagos", "Brazilian", "BRA"],
    "Qatar": ["Qatar", "Lusail", "QAT"],
    "Abu Dhabi": ["Abu Dhabi", "Yas Marina", "Yas Island", "UAE", "United Arab Emirates"],
    # 2026 has two Spanish weekends. TVDB calls the June one
    # "Barcelona-Catalunya" and the September one "Spain".
    "Spain": ["Spain", "Spanish Grand Prix", "Madrid", "Madring"],
    "Barcelona-Catalunya": ["Barcelona", "Catalunya", "Catalonia"],
}

# A specific venue in a country that also has its own generic entry. When the
# title names both ("USA.Miami"), the venue wins and the country is dropped.
SPECIFIC_OVERRIDES = {
    "Miami": "United States",
    "Las Vegas": "United States",
}


def normalize_token(text):
    """Lowercase, strip accents, keep only letters and digits."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return "".join(c for c in text.lower() if c.isalnum())


def tokenize(text):
    """Split a release or episode name into whole normalised tokens."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    tokens = []
    for tok in re.split(r"[^0-9a-z]+", text.lower()):
        # "BritishGP", "SingaporeGP" -> "british", "gp"
        m = re.fullmatch(r"([a-z]{4,})gp", tok)
        if m:
            tokens.extend([m.group(1), "gp"])
        elif tok:
            tokens.append(tok)
    return tokens


def _build_synonym_index():
    index = []
    for key, synonyms in COUNTRY_SYNONYMS.items():
        for syn in synonyms:
            index.append((tuple(tokenize(syn)), key))
    return index


_SYNONYM_INDEX = _build_synonym_index()


def _contains_sequence(tokens, seq):
    n = len(seq)
    if n == 0 or n > len(tokens):
        return False
    return any(tuple(tokens[i : i + n]) == seq for i in range(len(tokens) - n + 1))


def locations_in(tokens):
    """The set of location keys named by a token list (whole tokens only)."""
    found = {key for seq, key in _SYNONYM_INDEX if _contains_sequence(tokens, seq)}
    for specific, generic in SPECIFIC_OVERRIDES.items():
        if specific in found:
            found.discard(generic)
    return found


# ---------------------------------------------------------------------------
# Session types
# ---------------------------------------------------------------------------

PRACTICE = "practice"
QUALIFYING = "qualifying"
SPRINT_QUALIFYING = "sprint qualifying"
SPRINT_RACE = "sprint race"
RACE = "race"

_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "1": 1, "2": 2, "3": 3}
_QUALI_WORDS = {"qualifying", "quali", "qualy", "qualification"}


# Tokens that can follow "RoundNN" without being a venue name.
_NOT_A_PLACE = (
    _QUALI_WORDS
    | {"sprint", "race", "shootout", "practice", "free", "grand", "gp", "fp1", "fp2", "fp3"}
)


_TECHNICAL_TOKEN = re.compile(
    r"\d{3,4}[pi]\d*|web|webrip|webdl|dl|hdtv|ahdtv|hlg|hdr|dv|uhd|proper|repack|"
    r"h|[hx]?26[45]|aac\d*|ddp\d*|mpa\d*|\d{1,2}|multi|english|sky\w*|f1tv"
)


def session_of_title(tokens):
    """Return (session_type, practice_number) for a release title, or (None, None).

    Order matters: sprint qualifying, sprint, qualifying, race, practice, and
    only then a bare "Grand Prix" meaning the race.
    """
    tset = set(tokens)

    if "sprintqualifying" in tset or "sprintshootout" in tset:
        return SPRINT_QUALIFYING, None
    for i, tok in enumerate(tokens):
        if tok == "sprint":
            nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
            if nxt in _QUALI_WORDS or nxt == "shootout":
                return SPRINT_QUALIFYING, None
    if "shootout" in tset:
        return SPRINT_QUALIFYING, None
    if "sprint" in tset:
        # "Sprint", "Sprint.Race". A "Race" token next to it is the sprint.
        return SPRINT_RACE, None
    if tset & _QUALI_WORDS:
        return QUALIFYING, None
    if "race" in tset:
        return RACE, None
    for i, tok in enumerate(tokens):
        m = re.fullmatch(r"fp([123])", tok)
        if m:
            return PRACTICE, int(m.group(1))
        if tok == "practice":
            nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
            if nxt in _NUMBER_WORDS:
                return PRACTICE, _NUMBER_WORDS[nxt]
            return PRACTICE, None
        m = re.fullmatch(r"practice([123])", tok)
        if m:
            return PRACTICE, int(m.group(1))
    # "Formula1.2024.Miami.Grand.Prix.1080p.WEB": the grand prix itself.
    # Only when nothing but technical tags follows, so a misspelt "Qualfying"
    # or an unknown programme name is not mistaken for the race.
    for i in range(len(tokens) - 1):
        if tokens[i] == "grand" and tokens[i + 1] == "prix":
            # The last token may be the release group ("...x264-DARKSPORT").
            rest = tokens[i + 2 : -1]
            if all(_TECHNICAL_TOKEN.fullmatch(t) for t in rest):
                return RACE, None
    return None, None


def session_of_episode(name):
    """Session type and practice number from a TVDB episode name.

    "China (Sprint Race)", "Austria (Sprint Shootout)", "Miami (Practice)",
    "Spain (Practice 2)". Names without a parenthesised session (testing days)
    return (None, None).
    """
    m = re.search(r"\(([^)]*)\)\s*$", name or "")
    if not m:
        return None, None
    inner = tokenize(m.group(1))
    text = " ".join(inner)
    if text in ("sprint shootout", "sprint qualifying"):
        return SPRINT_QUALIFYING, None
    if text in ("sprint", "sprint race"):
        return SPRINT_RACE, None
    if text == "qualifying":
        return QUALIFYING, None
    if text == "race":
        return RACE, None
    pm = re.fullmatch(r"practice(?: ([123]))?", text)
    if pm:
        return PRACTICE, int(pm.group(1)) if pm.group(1) else None
    return None, None


def location_keys_of_episode(name):
    """Location keys for a TVDB episode name; falls back to the raw text."""
    base = re.sub(r"\([^)]*\)\s*$", "", name or "")
    base = re.sub(r"^\s*Round\s*\d+\s*:\s*", "", base, flags=re.I)
    tokens = tokenize(base)
    keys = locations_in(tokens)
    if not keys and tokens:
        keys = {" ".join(tokens)}
    return keys


def search_names_of_episode(name):
    """Names to search an indexer for, to find an episode's race weekend.

    Empty for an episode whose location is not in COUNTRY_SYNONYMS. Codes such
    as "AUT" are left out: releases rarely use them, and each name costs a call.
    """
    names = []
    for key in sorted(location_keys_of_episode(name)):
        names += [n for n in COUNTRY_SYNONYMS.get(key, []) if len(n) > 3 or n in ("USA", "UK", "Spa", "UAE")]
    return names


# ---------------------------------------------------------------------------
# Titles
# ---------------------------------------------------------------------------

_LEADING_TAG = re.compile(r"^\s*(?:\[[^\]]*\]\s*)+")


def parse_title(title):
    """Parse a release title. Returns a dict, or None if it is not a Formula 1
    session release (the series gate)."""
    stripped = _LEADING_TAG.sub("", title or "")
    all_words = tokenize(stripped)
    start = 0
    while start < len(all_words) and all_words[start].isdigit():
        start += 1  # Sky's "03.F1.2024..." running-order prefix
    tokens = list(all_words[start:])
    if not tokens:
        return None

    if tokens[0] in ("formula1", "f1"):
        body = tokens[1:]
    elif tokens[0] == "formula" and len(tokens) > 1 and tokens[1] == "1":
        body = tokens[2:]
    else:
        return None
    if REJECT_TOKENS & set(tokens):
        return None

    year = None
    for tok in body:
        m = re.match(r"s?(20\d{2})", tok)
        if m:
            year = int(m.group(1))
            break
    if year is None:
        return None

    session, practice_number = session_of_title(body)
    locations = locations_in(body)

    # "Round07.<place>": the token after RoundNN names the venue. If it names
    # something we have no synonym for, we cannot verify it, so it is a veto
    # (the location is "named but unrecognised"), not a licence to guess.
    unrecognised_location = False
    if not locations:
        for i, tok in enumerate(body):
            if re.fullmatch(r"round\d+", tok) and i + 1 < len(body):
                nxt = body[i + 1]
                if not re.fullmatch(r"\d+[a-z]*", nxt) and nxt not in _NOT_A_PLACE:
                    unrecognised_location = True
                break

    return {
        "year": year,
        "session": session,
        "practice_number": practice_number,
        "locations": locations,
        "unrecognised_location": unrecognised_location,
        "tokens": body,
    }


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------


def parse_pubdate(value):
    """Newznab pubDate (RFC 2822) or an ISO 8601 string -> date (UTC)."""
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            dt = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc)
    return dt.date()


def parse_aired(value):
    try:
        return datetime.date.fromisoformat((value or "")[:10])
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


def _episode_view(ep):
    session, practice_number = session_of_episode(ep.get("name", ""))
    return {
        "ep": ep,
        "session": session,
        "practice_number": practice_number,
        "aired": parse_aired(ep.get("aired")),
        "locations": location_keys_of_episode(ep.get("name", "")),
    }


def prepare_episodes(tvdb_episodes):
    """Parse the TVDB list once; reuse the result for every release."""
    return [v for v in map(_episode_view, tvdb_episodes) if v["session"] and v["aired"]]


def _session_ok(parsed, view):
    if parsed["session"] != view["session"]:
        return False
    if parsed["session"] != PRACTICE:
        return True
    want, have = parsed["practice_number"], view["practice_number"]
    if want is None or have is None:
        # Sprint weekends have a single "Practice"; it is FP1.
        return (want or 1) == (have or 1)
    return want == have


def _location_ok(parsed, view):
    if parsed["unrecognised_location"]:
        return False
    if not parsed["locations"]:
        return True
    return bool(parsed["locations"] & view["locations"])


def match_release(item, views):
    """Map one release to a TVDB episode (the dict that came from TVDB) or None.

    `views` is prepare_episodes(...). `item` needs `title` and `pubDate`.
    """
    parsed = parse_title(item.get("title", ""))
    if not parsed or not parsed["session"]:
        return None
    pub = parse_pubdate(item.get("pubDate"))
    if pub is None:
        return None

    pool = [
        v
        for v in views
        if v["ep"].get("seasonNumber") == parsed["year"]
        and _session_ok(parsed, v)
        and _location_ok(parsed, v)
    ]

    in_window = [
        v
        for v in pool
        if -DATE_WINDOW_BEFORE_DAYS <= (pub - v["aired"]).days <= DATE_WINDOW_AFTER_DAYS
    ]
    if len(in_window) == 1:
        return in_window[0]["ep"]
    if len(in_window) > 1:
        return None  # ambiguous: report nothing rather than guess

    # Nothing inside the window. A late upload is accepted only when the title
    # names the location, so the episode is pinned by year + place + session.
    if parsed["locations"]:
        late = [
            v
            for v in pool
            if DATE_WINDOW_AFTER_DAYS < (pub - v["aired"]).days <= LATE_UPLOAD_MAX_DAYS
        ]
        if len(late) == 1:
            return late[0]["ep"]
    return None


def match_releases(items, tvdb_episodes, season=None, ep=None):
    """Yield {"entry", "tvdb_episode"} for every acceptable release.

    season / ep restrict the output the way Sonarr's tvsearch parameters do.
    Without season, only the current and previous season are returned.
    """
    views = prepare_episodes(tvdb_episodes)
    season_filter = _to_int(season)
    ep_filter = _to_int(ep)
    this_year = datetime.date.today().year
    for item in items:
        episode = match_release(item, views)
        if episode is None:
            continue
        number = _to_int(episode.get("seasonNumber"))
        if season_filter is not None:
            if number != season_filter:
                continue
        elif number not in (this_year, this_year - 1):
            continue
        if ep_filter is not None and _to_int(episode.get("number")) != ep_filter:
            continue
        yield {"entry": item, "tvdb_episode": episode, "title": item.get("title", "")}


def _to_int(value):
    if value is None or value == "":
        return None
    m = re.search(r"\d+", str(value))
    return int(m.group()) if m else None
