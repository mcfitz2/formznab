"""Tests for formznab.matching. Standard library only, no network.

Run from the repository root:  python3 -m unittest discover -s tests -t .

Fixtures (public release titles and episode metadata only):
  releases.json       NZBgeek release titles + pubDate captured through Prowlarr
                      on 2026-10-01 (seasons 2024-2026), including known bad
                      cases. `expected` is the id of the episode in
                      tvdb_episodes.json, or null when it must be rejected.
  tvdb_episodes.json  TVDB episode list for series 387219, seasons 2024-2026,
                      reduced to the fields the matcher reads. The ids are
                      made up (season * 1000 + number), not TVDB ids.
"""

import datetime
import json
import os
import re
import statistics
import unittest

from formznab import matching as m

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return json.load(f)


RELEASES = load("releases.json")
EPISODES = load("tvdb_episodes.json")
VIEWS = m.prepare_episodes(EPISODES)
BY_ID = {e["id"]: e for e in EPISODES}
BY_NAME = {(e["seasonNumber"], e["name"]): e for e in EPISODES}


def ep(season, name):
    return BY_NAME[(season, name)]


def rel(title, pub):
    """A release on `pub` (YYYY-MM-DD, noon UTC)."""
    dt = datetime.datetime.fromisoformat(pub + "T12:00:00+00:00")
    from email.utils import format_datetime

    return {"title": title, "pubDate": format_datetime(dt)}


def match(title, pub):
    return m.match_release(rel(title, pub), VIEWS)


class RootCause1SubstringLocation(unittest.TestCase):
    def test_spa_does_not_match_inside_spain(self):
        tokens = m.tokenize("Formula1.2026.Round14.Spain.Madrid.Qualifying")
        self.assertEqual(m.locations_in(tokens), {"Spain"})

    def test_spa_still_means_belgium(self):
        self.assertEqual(m.locations_in(m.tokenize("Formula1.2026.Spa.Qualifying")), {"Belgium"})
        self.assertEqual(m.locations_in(m.tokenize("Formula1.2026.Spa-Francorchamps.Race")), {"Belgium"})

    def test_short_codes_only_match_whole_tokens(self):
        for word in ("Russia", "Mauritius", "Canvas", "Italics", "Monday", "Autumn", "Brave"):
            self.assertEqual(m.locations_in(m.tokenize(f"Formula1.2026.{word}.Race")), set(), word)

    def test_madrid_release_is_never_belgium_qualifying(self):
        title = "Formula1.2026.Round14.Spain.Madrid.Qualifying.F1TV.WEB-DL.2160p.HLG.H265.Multi-MWR"
        got = match(title, "2026-09-12")
        self.assertEqual(got, ep(2026, "Spain (Qualifying)"))
        self.assertNotEqual(got, ep(2026, "Belgium (Qualifying)"))
        # Even on Belgium's qualifying date, a Madrid release must not land there.
        self.assertIsNone(match(title, "2026-07-18"))


class RootCause2Synonyms(unittest.TestCase):
    def test_spain_and_barcelona_are_different_weekends(self):
        self.assertEqual(m.locations_in(m.tokenize("Madrid")), {"Spain"})
        self.assertEqual(m.locations_in(m.tokenize("Madring")), {"Spain"})
        self.assertEqual(m.locations_in(m.tokenize("Spain")), {"Spain"})
        self.assertEqual(m.locations_in(m.tokenize("Barcelona")), {"Barcelona-Catalunya"})
        self.assertEqual(m.locations_in(m.tokenize("Catalunya")), {"Barcelona-Catalunya"})
        self.assertEqual(m.locations_in(m.tokenize("Barcelona-Catalunya")), {"Barcelona-Catalunya"})

    def test_tvdb_names_resolve_to_the_same_keys(self):
        self.assertEqual(m.location_keys_of_episode("Barcelona-Catalunya (Race)"), {"Barcelona-Catalunya"})
        self.assertEqual(m.location_keys_of_episode("Spain (Race)"), {"Spain"})
        self.assertEqual(m.location_keys_of_episode("Round 14: Belgium (Race)"), {"Belgium"})

    def test_barcelona_race_and_madrid_race(self):
        bcn = "Formula1.2026.Round07.Spain.Barcelona.Race.F1TV.WEB-DL.2160p.HLG.H265.Multi-MWR"
        mad = "Formula1.2026.Round14.Spain.Madrid.Race.F1TV.WEB-DL.2160p.HLG.H265.Multi-MWR"
        self.assertEqual(match(bcn, "2026-06-14"), ep(2026, "Barcelona-Catalunya (Race)"))
        self.assertEqual(match(mad, "2026-09-13"), ep(2026, "Spain (Race)"))

    def test_late_barcelona_qualifying_upload(self):
        # Posted 2026-08-04, seven weeks after the session. The title names
        # Barcelona, the year and the session, so exactly one episode fits.
        title = "Formula1.2026.Round07.Spain.Barcelona.Qualifying.F1TV.WEB-DL.2160p.HLG.H265.Multi-MWR"
        self.assertEqual(match(title, "2026-08-04"), ep(2026, "Barcelona-Catalunya (Qualifying)"))

    def test_miami_is_not_the_us_grand_prix(self):
        got = match("Formula1.2026.Round04.USA.Miami.Race.F1TV.WEB-DL.2160p.HLG.H265.Multi-MWR", "2026-05-03")
        self.assertEqual(got, ep(2026, "Miami (Race)"))
        # A Miami release posted late must not be claimed by the October Austin race.
        got = match("Formula1.2026.Round04.USA.Miami.Race.F1TV.WEB-DL.2160p.HLG.H265.Multi-MWR", "2026-11-02")
        self.assertEqual(got, ep(2026, "Miami (Race)"))


class RootCause3NoArbitrarySession(unittest.TestCase):
    def test_british_qualifying_is_not_japan_qualifying(self):
        title = "Formula1.2026.British.Grand.Prix.Qualifying.1080p.WEB.h264-BILLIE"
        # Japan qualifying aired 2026-03-28: no GB episode exists around then.
        self.assertIsNone(match(title, "2026-03-28"))
        self.assertEqual(match(title, "2026-07-04"), ep(2026, "Great Britain (Qualifying)"))

    def test_unrecognised_venue_after_round_number_is_a_veto(self):
        title = "Formula1.2026.Round99.Narnia.Qualifying.F1TV.WEB-DL.1080p.H264"
        self.assertIsNone(match(title, "2026-03-28"))

    def test_no_location_needs_exactly_one_candidate(self):
        # Date + session type only: fine when one episode fits...
        title = "Formula1.2026.Qualifying.F1TV.WEB-DL.1080p.H264"
        self.assertEqual(match(title, "2026-03-29"), ep(2026, "Japan (Qualifying)"))
        # ...and never in the late tier, where the date no longer pins it.
        self.assertIsNone(match(title, "2026-08-04"))


class RootCause4SprintQualifying(unittest.TestCase):
    def sess(self, name):
        return m.session_of_title(m.tokenize(name))

    def test_sprint_qualifying_spellings(self):
        for name in (
            "Formula1.2026.Round12.Netherlands.Sprint.Qualifying.F1TV",
            "Formula1.2026.Round12.Netherlands.Sprint.Quali.F1TV",
            "Formula1.2026.Round12.Netherlands.Sprint.Qualy.F1TV",
            "Formula1.2024.Round05.China.Shootout.F1TV",
            "Formula1.2024.Round05.China.Sprint.Shootout.F1TV",
            "Formula1.2026.Netherlands.Sprint-Qualifying",
        ):
            self.assertEqual(self.sess(name)[0], m.SPRINT_QUALIFYING, name)

    def test_sprint_race_and_bare_sprint(self):
        self.assertEqual(self.sess("Formula1.2026.Round12.Netherlands.Sprint.Race")[0], m.SPRINT_RACE)
        self.assertEqual(self.sess("Formula1.2026.Round12.Netherlands.Sprint.F1TV")[0], m.SPRINT_RACE)

    def test_plain_qualifying_race_and_grand_prix(self):
        self.assertEqual(self.sess("Formula1.2026.Netherlands.Qualifying")[0], m.QUALIFYING)
        self.assertEqual(self.sess("Formula1.2026.Netherlands.Qualy")[0], m.QUALIFYING)
        self.assertEqual(self.sess("Formula1.2026.Netherlands.Race")[0], m.RACE)
        self.assertEqual(self.sess("Formula1.2026.Dutch.Grand.Prix.1080p.WEB.h264-VERUM")[0], m.RACE)

    def test_misspelt_session_is_not_the_race(self):
        self.assertEqual(self.sess("Formula1.2024.Abu.Dhabi.Grand.Prix.Qualfying.1080p.AHDTV.x264-DARKSPORT")[0], None)

    def test_practice_numbers(self):
        self.assertEqual(self.sess("Formula1.2026.Round01.Australia.FP2.F1TV"), (m.PRACTICE, 2))
        self.assertEqual(self.sess("Formula1.2026.Spanish.Grand.Prix.Practice.Three"), (m.PRACTICE, 3))
        self.assertEqual(self.sess("03.F1.2024.R12.British.Grand.Prix.Free.Practice.One.SkyF1HD.1080P"), (m.PRACTICE, 1))

    def test_netherlands_sprint_qualifying_maps_to_the_right_episode(self):
        title = "Formula1.2026.Round12.Netherlands.Sprint.Qualifying.F1TV.WEB-DL.2160p.HLG.H265.Multi-MWR"
        self.assertEqual(match(title, "2026-08-21"), ep(2026, "Netherlands (Sprint Qualifying)"))

    def test_sprint_qualifying_is_not_any_episode(self):
        # The old matcher treated it as an unknown type and accepted anything.
        title = "Formula1.2026.Round12.Netherlands.Sprint.Qualifying.F1TV.WEB-DL.1080p.H264"
        got = match(title, "2026-08-22")  # the day of Sprint Race and Qualifying
        self.assertEqual(got, ep(2026, "Netherlands (Sprint Qualifying)"))

    def test_2024_shootout_maps_to_tvdb_shootout(self):
        title = "Formula1.2024x25.Round05.China.Shootout.F1TV.1080p.WEB-DL.AAC2.0.H.264-F1Carreras"
        got = match(title, "2024-04-19")
        self.assertEqual(got, ep(2024, "Round 5: China (Sprint Shootout)"))


class RootCause5SeriesGate(unittest.TestCase):
    NOT_F1 = [
        "IndyCar.Series.2026.Round01.St.Petersburg.Qualifying.SKYF1UHD.WEBRiP.2160p.H265.DDP5.1.English-MWR",
        "Formula1.Academy.2026.British.Grand.Prix.Qualifying.HLG.2160p.WEB.h265-BILLIE",
        "F1.The.Academy.S01E03.2025.1080p.Netflix.WEB-DL.AVC.DDP.5.1-DBTV",
        "F1.The.Movie.2025.2160p.USA.UHD.Blu-ray.V2.DoVi.HDR10.HEVC.Atmos.TrueHD.7.1-DIYUBits",
        "Indy.NXT.2024.Round.14.Music.City.Grand.Prix.Sky.Sports.F1.1080P",
        "Formula1.2026.Round12.Netherlands.Sprint.F1KIDS.F1TV.WEB-DL.1080p.H264.English-MWR",
        "Formula1.2026.Round04.USA.Miami.Pre-Race.Show.F1TV.WEB-DL.1080p.H264.English-MWR",
        "Formula1.2026.Round04.USA.Miami.Post-Race.Show.F1TV.WEB-DL.1080p.H264.English-MWR",
        "Formula1.2026.Round14.Spain.Madrid.Pre-Qualifying.Show.F1TV.WEB-DL.1080p.H264.English-MWR",
        "Formula1.2026.Round14.Spain.Madrid.Teds.Qualifying.Notebook.SKYF1UHD.WEBRiP.2160p.H265.DDP5.1.English-MWR",
        "Formula1.2026.Spanish.Grand.Prix.Teds.Notedbook.720p.HDTV.H264-JFF",
        "Formula1.2026.Round14.Spain.Madrid.Jolyon.Palmers.Analysis.F1TV.WEB-DL.1080p.H264.English-MWR",
        "Formula1.2026.Round14.Spain.Madrid.Race.F1LIVE.F1TV.WEB-DL.1080p.H264.English-MWR",
        "Formula1.2026.Round14.Spain.Madrid.Drivers.Press.Conference.SKYF1UHD.WEBRiP.2160p.H265.DDP5.1.English-MWR",
        "Formula1.2026.Spanish.Grand.Prix.Weekend.Warm-Up.1080p.WEB.H.264-BILLIE",
        "Formula1.2026.Spanish.Grand.Prix.The.F1.Show.1080p.AHDTV.x264-DARKSPORT",
        "Formula1.2025.Canadian.Grand.Prix.Qualifying.Build.Up.1080p.AHDTV.x264-DARKSPORT",
        "Formula1.2025.Las.Vegas.Grand.Prix.UNCUT.1080p.AHDTV.x264-DARKSPORT",
        "Formula1.2026.Round00.Barcelona.Shakedown.Day.One.SKYF1UHD.WEBRiP.2160p.H265.DDP5.1.English-MWR",
        "Australian.Grand.Prix.The.F1.Show.Lights.Out.720p.HDTV.H264-JFF",
        "Utopia-F11 Die Schatten Teil 1-Audiobook-DE-2024-VOiCE",
        "[Erai-raws].Oni.no.Hanayome-08.[1080p.CR.WEBRip.HEVC.AAC][MultiSub][D8A41F1A]",
    ]

    def test_rejected_on_any_date(self):
        for title in self.NOT_F1:
            self.assertIsNone(m.parse_title(title), title)
            for pub in ("2026-03-06", "2026-03-15", "2026-09-12", "2026-09-13"):
                self.assertIsNone(match(title, pub), (title, pub))

    def test_f1_is_a_whole_token_not_a_substring(self):
        self.assertIsNone(m.parse_title("SKYF1UHD.2026.Race"))
        self.assertIsNotNone(m.parse_title("F1.2026.Netherlands.Race.1080p"))
        self.assertIsNotNone(m.parse_title("Formula.1.2026.Netherlands.Race.1080p"))
        self.assertIsNotNone(m.parse_title("[RFM]Formula1.2024.Round02.Saudi.Arabia.Race.SkySportsF1HD.720p50.x264.English-RFM"))
        self.assertIsNotNone(m.parse_title("07.F1.2024.R11.Austrian.Grand.Prix.Race.SkyF1HD.1080P"))

    def test_reject_list_is_one_set(self):
        self.assertIsInstance(m.REJECT_TOKENS, frozenset)
        for tok in ("indycar", "academy", "f2", "f3", "notebook", "analysis", "pre", "post", "kids", "f1live", "show"):
            self.assertIn(tok, m.REJECT_TOKENS)


class RootCause6ReleaseDate(unittest.TestCase):
    TITLE = "Formula1.2026.Round12.Netherlands.Qualifying.F1TV.WEB-DL.1080p.H264"

    def test_window_edges(self):
        want = ep(2026, "Netherlands (Qualifying)")  # aired 2026-08-22
        self.assertEqual(match(self.TITLE, "2026-08-21"), want)  # one day early (UTC vs local)
        self.assertEqual(match(self.TITLE, "2026-08-22"), want)
        self.assertEqual(match(self.TITLE, "2026-08-29"), want)  # +7 days
        self.assertEqual(match(self.TITLE, "2026-10-10"), want)  # late upload, location named
        self.assertIsNone(match(self.TITLE, "2026-08-20"))  # two days early

    def test_the_date_chooses_between_otherwise_identical_titles(self):
        title = "Formula1.2026.Qualifying.F1TV.WEB-DL.1080p.H264"
        self.assertEqual(match(title, "2026-03-15"), ep(2026, "China (Qualifying)"))
        self.assertEqual(match(title, "2026-03-29"), ep(2026, "Japan (Qualifying)"))

    def test_late_upload_does_not_cross_seasons(self):
        # A 2025 release is only ever a 2025 episode.
        title = "Formula1.2025.Abu.Dhabi.Grand.Prix.HDR.2160p.WEB.h265-VERUM"
        self.assertEqual(match(title, "2026-01-27"), ep(2025, "Abu Dhabi (Race)"))

    def test_bad_pubdate_is_no_match(self):
        self.assertIsNone(m.match_release({"title": self.TITLE, "pubDate": "not a date"}, VIEWS))
        self.assertIsNone(m.match_release({"title": self.TITLE}, VIEWS))

    def test_accepts_iso_and_rfc2822(self):
        self.assertEqual(m.parse_pubdate("Sat, 22 Aug 2026 15:00:00 +0000"), datetime.date(2026, 8, 22))
        self.assertEqual(m.parse_pubdate("2026-08-22T15:00:00Z"), datetime.date(2026, 8, 22))


class RootCause7HonourSeasonAndEpisode(unittest.TestCase):
    def feed(self, **kw):
        return list(m.match_releases(RELEASES, EPISODES, **kw))

    def test_seasons_differ(self):
        a = {r["entry"]["title"] for r in self.feed(season="2025")}
        b = {r["entry"]["title"] for r in self.feed(season="2026")}
        self.assertTrue(a and b)
        self.assertFalse(a & b)
        for r in self.feed(season="2025"):
            self.assertEqual(r["tvdb_episode"]["seasonNumber"], 2025)
        for r in self.feed(season="2026"):
            self.assertEqual(r["tvdb_episode"]["seasonNumber"], 2026)

    def test_ep_returns_only_that_episode(self):
        got = self.feed(season="2026", ep="66")
        self.assertTrue(got)
        for r in got:
            self.assertEqual(r["tvdb_episode"], ep(2026, "Netherlands (Sprint Qualifying)"))
        self.assertEqual(self.feed(season="2026", ep="E066"), got)

    def test_no_season_means_current_and_previous_only(self):
        this_year = datetime.date.today().year
        seasons = {r["tvdb_episode"]["seasonNumber"] for r in self.feed()}
        self.assertTrue(seasons <= {this_year, this_year - 1})

    def test_output_is_not_capped(self):
        # All of 2026's releases, well past the old 400-item ceiling.
        self.assertGreater(len(self.feed(season="2026")), 400)

    def test_every_quality_variant_is_emitted(self):
        titles = [r["entry"]["title"] for r in self.feed(season="2026", ep="66")]
        self.assertTrue(any("2160p" in t for t in titles))
        self.assertTrue(any("1080p" in t for t in titles))

    def test_year_of_a_season_that_has_no_releases_is_empty(self):
        self.assertEqual(self.feed(season="2019"), [])


class FixtureWide(unittest.TestCase):
    def test_every_release_maps_to_the_expected_episode_or_none(self):
        wrong = []
        for r in RELEASES:
            got = m.match_release(r, VIEWS)
            got_id = got["id"] if got else None
            if got_id != r["expected"]:
                wrong.append((r["title"], r["pubDate"], got_id, r["expected"]))
        self.assertEqual(wrong, [], "\n".join(map(str, wrong[:20])))

    def test_fixture_shape(self):
        self.assertGreater(len(RELEASES), 2000)
        mapped = [r for r in RELEASES if r["expected"]]
        self.assertGreater(len(mapped), 1000)
        for r in RELEASES:
            self.assertEqual(set(r), {"title", "pubDate", "expected"})
        for e in EPISODES:
            self.assertEqual(set(e), {"name", "aired", "seasonNumber", "number", "id"})

    def test_no_non_f1_release_is_ever_mapped(self):
        for r in RELEASES:
            if m.match_release(r, VIEWS):
                self.assertIsNotNone(m.parse_title(r["title"]), r["title"])
                self.assertFalse(
                    re.search(r"indycar|academy|f1live|f1kids|\.show\.|notebook|analysis|press", r["title"], re.I),
                    r["title"],
                )

    def _weekend_index(self):
        out = {}
        for season in (2024, 2025, 2026):
            races = sorted(
                (e for e in EPISODES if e["seasonNumber"] == season and e["name"].endswith("(Race)")),
                key=lambda e: e["aired"],
            )
            out[season] = {self._place(e): i + 1 for i, e in enumerate(races)}
        return out

    @staticmethod
    def _place(episode):
        name = re.sub(r"\s*\([^)]*\)\s*$", "", episode["name"])
        return re.sub(r"^Round \d+:\s*", "", name)

    def test_round_numbers_in_titles_agree_with_the_mapped_weekend(self):
        """Independent oracle: "RoundNN" in the title is the Nth race of the
        season, which TVDB's calendar order gives without any location logic."""
        index = self._weekend_index()
        checked = 0
        for r in RELEASES:
            got = m.match_release(r, VIEWS)
            round_no = re.search(r"Round(\d+)", r["title"])
            if not got or not round_no or int(round_no.group(1)) == 0:
                continue
            if "Race.Day.Bahrain" in r["title"]:
                continue  # one uploader's own numbering (Round05 for the 4th race)
            checked += 1
            self.assertEqual(
                index[got["seasonNumber"]][self._place(got)], int(round_no.group(1)), r["title"]
            )
        self.assertGreater(checked, 400)

    def test_2026_weekends_through_azerbaijan_all_resolve(self):
        have = {BY_ID[r["expected"]]["number"] for r in RELEASES if r["expected"] and BY_ID[r["expected"]]["seasonNumber"] == 2026}
        want = {e["number"] for e in EPISODES if e["seasonNumber"] == 2026 and 10 <= e["number"] <= 84}
        self.assertEqual(want - have, set())

    def test_named_regressions(self):
        for season, name in [
            (2026, "Belgium (Qualifying)"),
            (2026, "Barcelona-Catalunya (Qualifying)"),
            (2026, "Barcelona-Catalunya (Race)"),
            (2026, "Great Britain (Qualifying)"),
            (2026, "Great Britain (Race)"),
            (2026, "Austria (Qualifying)"),
            (2026, "Netherlands (Sprint Qualifying)"),
        ]:
            want = ep(season, name)["id"]
            titles = [r["title"] for r in RELEASES if r["expected"] == want]
            self.assertTrue(titles, name)
        # The Belgium qualifying episode holds no Madrid / Spain release.
        belgium_q = ep(2026, "Belgium (Qualifying)")["id"]
        for r in RELEASES:
            if r["expected"] == belgium_q:
                self.assertFalse(re.search(r"madrid|spain|spanish|barcelona", r["title"], re.I), r["title"])

    def test_nothing_is_attached_to_a_second_location(self):
        """Every title that names a location maps to an episode at that location."""
        for r in RELEASES:
            got = m.match_release(r, VIEWS)
            parsed = m.parse_title(r["title"])
            if got and parsed and parsed["locations"]:
                self.assertTrue(
                    parsed["locations"] & m.location_keys_of_episode(got["name"]),
                    (r["title"], got["name"]),
                )


class DateWindowStatistics(unittest.TestCase):
    """The window is set from this replay."""

    def diffs(self, season):
        out = []
        for r in RELEASES:
            got = m.match_release(r, VIEWS)
            if got and got["seasonNumber"] == season:
                out.append((m.parse_pubdate(r["pubDate"]) - m.parse_aired(got["aired"])).days)
        return out

    def test_in_window_matches_sit_inside_the_configured_window(self):
        for season in (2024, 2025, 2026):
            d = self.diffs(season)
            self.assertGreater(len(d), 100, season)
            self.assertGreaterEqual(min(d), -m.DATE_WINDOW_BEFORE_DAYS, season)
            normal = [x for x in d if x <= m.DATE_WINDOW_AFTER_DAYS]
            # the overwhelming majority are same-weekend
            self.assertGreater(len(normal) / len(d), 0.9, season)
            self.assertEqual(statistics.median(d), 0, season)

    def test_late_uploads_always_name_a_location(self):
        for r in RELEASES:
            got = m.match_release(r, VIEWS)
            if not got:
                continue
            days = (m.parse_pubdate(r["pubDate"]) - m.parse_aired(got["aired"])).days
            if days > m.DATE_WINDOW_AFTER_DAYS:
                self.assertTrue(m.parse_title(r["title"])["locations"], r["title"])


if __name__ == "__main__":
    unittest.main()
