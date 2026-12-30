# formznab

A small Newznab proxy that lets Sonarr recognise Formula 1 releases.

Sonarr knows Formula 1 as TVDB series [387219](https://thetvdb.com/series/formula-1),
where each session is an episode, such as `S2026E119`. Many usenet releases
name the race weekend instead. Sonarr reads
`Formula1.2026.Qatar.Grand.Prix.1080p.WEB.H.264-GROUP` as season 20, episode 26,
and rejects it.

formznab searches your usenet indexers through Prowlarr, matches each release to
a TVDB episode by session, location and date, and returns it with a title Sonarr
can read:

    Formula 1 S2026E119 Formula1.2026.Qatar.Grand.Prix.1080p.WEB.H.264-GROUP

If a release does not clearly match one episode, formznab leaves it out.

## Run it

    docker run -p 9999:9999 \
      -e PROWLARR_URL=http://prowlarr:9696 \
      -e PROWLARR_API_KEY=... \
      -e PROWLARR_INDEXER_IDS=1 \
      -e TVDB_API_KEY=... \
      -e API_KEY=... \
      ghcr.io/mcfitz2/formznab:0.1.0

| Variable | Required | Meaning |
|---|---|---|
| `PROWLARR_URL` | yes | Prowlarr's address. Sonarr must be able to reach it too, because download links point to it. |
| `PROWLARR_API_KEY` | yes | Prowlarr's API key. |
| `PROWLARR_INDEXER_IDS` | yes | Comma-separated ids of the usenet indexers to search. Do not include formznab itself, or it will call itself. |
| `TVDB_API_KEY` | yes | A TheTVDB v4 API key. |
| `TVDB_PIN` | no | Subscriber PIN, if your TVDB key needs one. |
| `API_KEY` | no | If set, searches must send this key. |

`GET http://prowlarr:9696/api/v1/indexer` lists indexer ids.

**Set `API_KEY` if anyone else can reach the service.** The download links in its
results contain your Prowlarr API key.

`GET /healthz` answers 200 while the process is up. It does not check Prowlarr or
TVDB.

## Connect it

1. In Prowlarr, add a **Generic Newznab** indexer with the URL
   `http://formznab:9999`, API path `/api`, and your `API_KEY`. Prowlarr then syncs
   it to Sonarr. You can also add it to Sonarr directly.
2. If you use NZBGet, copy `nzbget/F1Rename` into its `ScriptDir` and enable the
   extension for your TV category. Sonarr trusts the video's file name over the
   download's name, so without this step imports stop with "Invalid season or
   episode". There is no equivalent for SABnzbd yet.

## Limits

- Usenet only. Torrent results are dropped.
- Race weekend sessions only: practice, qualifying, sprint and race. Testing,
  pre- and post-race shows, highlights and support series are left out.
- An RSS poll reads the newest 200 results per keyword (`f1`, `formula1`) from
  each indexer. A search for one episode looks up its race weekend by name. A
  search for a whole season reads up to 1000 results per keyword, which can miss
  sessions in the middle of a busy season. Search those episodes one by one.
- If every indexer fails, formznab answers with HTTP 502, so the outage shows in
  Prowlarr and Sonarr.

## Develop

    uv run python -m unittest discover -s tests -t .

To add a circuit or spelling, edit `COUNTRY_SYNONYMS` in `formznab/matching.py`.

Episode metadata is provided by [TheTVDB](https://thetvdb.com). This project is
not affiliated with TheTVDB, Formula 1, Prowlarr or Sonarr.
