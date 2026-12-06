# Timetable Test

Rail systems graded against their own published timetables. Every minute it records where each train is, from the
agency's own live data. Then it checks each day against the timetable the agency published for that day. It runs live at
[neon-avocado.com/transit](https://neon-avocado.com/transit/).

Graded so far: Chicago (CTA 'L'), New York (MTA Subway), Washington DC (WMATA rail), San Francisco (BART), Boston
(MBTA subway), Atlanta (MARTA rail), London (Underground), Tokyo (Toei Subway), Yokohama (Yokohama Municipal Subway),
and Sydney (Sydney Trains and Metro). Minneapolis (METRO light rail) is collecting its first week of data. The code for
Denver (RTD rail) is here but switched off while RTD rebuilds its downtown tracks.

## How a grade is made

Each line, each day, gets a score out of 100 from four things riders feel:

- **Trains that ran** (40 points): every scheduled train at every station along the way, matched to a train actually
  seen there from 5 minutes early to 15 minutes late.
- **Extra wait** (30 points): how much longer than the timetable promised riders waited on the platform, in minutes.
- **Bunching** (20 points): trains arriving close behind each other, which leaves long gaps elsewhere.
- **Long waits** (10 points): waits of more than 15 minutes at the busiest station that the timetable didn't promise.

The full method and its limits are on the site's How it works page.

## The pieces

- `tt/cities/`: one module per city. Its lines, how to read its live feed and alerts, and where its timetable lives.
- `tt/collect.py`: the collector. Asks every enabled city's live feed where every train is, once a minute, and saves the answers.
- `tt/gtfs.py`: reads a city's timetable (GTFS) for any day. Cities that publish another format (Tokyo and Yokohama: ODPT,
  London: TransXChange) bring their own reader, which hands the same shape to the scorer.
- `tt/score.py`: compares the two for each service day and saves the counts and the worst incidents.
- `tt/build.py`: turns the scored days into a static site in `site/`, in English and Japanese.
- `tt/speakup.py`: the "Ask for better service" pages (contacts are in `tt/data/contacts.json`).
- `tt/sample.py`: sample data only, for a preview before real data exists.
- `deploy/`: scripts to run it on an Ubuntu server and publish to Cloudflare Pages.

## Setting it up

Python 3.11 or newer.

    pip install -r requirements.txt
    cp config.example.json config.json      # then fill in your own keys (see below)
    python3 -m tt collect                   # leave running: records every train once a minute
    python3 -m tt nightly                   # once a night: new timetables, score, rebuild, publish
    python3 -m tt score chicago 2026-10-09  # re-score one city and day
    python3 -m tt sample                    # a preview site from sample data

`config.json` holds your keys and is never committed (see `.gitignore`). Set `"enabled": false` on a city to skip it.
Keys are free from each agency:

| City | Setting | Where to get it |
| --- | --- | --- |
| Chicago | `api_key` | CTA Train Tracker API: transitchicago.com/developers |
| Washington DC | `api_key` | WMATA: developer.wmata.com |
| Tokyo (Toei), Yokohama | `consumer_key` | ODPT: developer.odpt.org (approval can take a few days) |
| Sydney | `api_key` | Transport for NSW Open Data Hub: opendata.transport.nsw.gov.au |
| London | `api_key` | TfL Unified API: api-portal.tfl.gov.uk |
| Atlanta | `api_key` | MARTA: itsmarta.com/developer-reg-rtt.aspx |
| New York, San Francisco, Boston, Minneapolis, Denver | none | |

On a server, `deploy/setup.sh` installs everything, runs the collector as a service, and schedules the nightly job.
`deploy/publish-setup.sh` asks for a Cloudflare account and token once and keeps them in a file only the server can read.

## Data

Every agency's data is used under that agency's own terms, and each city's page on the site carries the attribution its
terms ask for. If you run your own copy, check the terms for each city you enable. This repository holds no collected
data or timetables. They're downloaded by the code and stay in `data/`, which is never committed.

## License

The code is under the MIT License (see `LICENSE`). The fonts in `tt/data/fonts` are under the SIL Open Font License,
with their license files next to them.
