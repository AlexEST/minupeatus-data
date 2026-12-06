"""Stage 0, read-only: which open real-time sources answer, and in what format (for v1.1).

Each probe is one GET (or one GraphQL read query). Prints status, content type and the first lines.

Usage: python -I -X utf8 stage0/probe_realtime.py [<naive.sqlite>]
"""

from __future__ import annotations

import json
import sqlite3
import sys
import urllib.error
import urllib.request

TIMEOUT_S = 20
PREVIEW_LINES = 4
USER_AGENT = "minupeatus-stage0-probe"

GET_PROBES = {
    "Tallinn vehicle positions": "https://transport.tallinn.ee/gps.txt",
    "Tallinn stop departures (SIRI-like), stop 1281": "https://transport.tallinn.ee/siri-stop-departures.php?stopid=1281",
    "Tallinn stop list (ID = GTFS stop_code, SiriID)": "https://transport.tallinn.ee/data/stops.txt",
    "Elron train map": "https://elron.ee/api/v1/map",
}
PEATUS_GRAPHQL = "https://api.peatus.ee/routing/v1/routers/estonia/index/graphql"
PEATUS_QUERY = (
    '{ stop(id: "estonia:1281") { name code '
    "stoptimesWithoutPatterns(numberOfDepartures: 3) { realtime realtimeState scheduledDeparture realtimeDeparture } } }"
)


def show(label: str, request: urllib.request.Request) -> None:
    print(f"== {label}\n   {request.full_url}")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            body = response.read().decode("utf-8-sig", errors="replace")
            print(f"   {response.status} {response.headers.get('Content-Type')}, {len(body.splitlines())} lines")
            for line in body.splitlines()[:PREVIEW_LINES]:
                print(f"   | {line[:160]}")
    except urllib.error.HTTPError as error:
        print(f"   HTTP {error.code} {error.reason}")
    except urllib.error.URLError as error:
        print(f"   failed: {error.reason}")


def tallinn_stop_mapping(naive_path: str) -> None:
    """How Tallinn GTFS stops map to the SiriID that siri-stop-departures.php expects."""
    request = urllib.request.Request(GET_PROBES["Tallinn stop list (ID = GTFS stop_code, SiriID)"],
                                     headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        lines = response.read().decode("utf-8-sig").splitlines()
    siri_by_site_id = {parts[0]: parts[1] for parts in (line.split(";") for line in lines[1:]) if len(parts) > 1}
    connection = sqlite3.connect(naive_path)
    stops = connection.execute("SELECT stop_id, stop_code FROM stops WHERE authority = 'Tallinna linn'").fetchall()
    by_code = sum(1 for _, code in stops if siri_by_site_id.get(code))
    id_equals_siri = sum(1 for stop_id, code in stops if siri_by_site_id.get(code) == stop_id)
    print(f"== Tallinn GTFS stops: {len(stops)}; stop_code found with a SiriID: {by_code}; "
          f"GTFS stop_id equal to that SiriID: {id_equals_siri}")


def main(argv: list[str]) -> None:
    for label, url in GET_PROBES.items():
        show(label, urllib.request.Request(url, headers={"User-Agent": USER_AGENT}))
    show(
        "peatus.ee Digitransit GraphQL, realtime flags for stop 1281",
        urllib.request.Request(
            PEATUS_GRAPHQL,
            data=json.dumps({"query": PEATUS_QUERY}).encode(),
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        ),
    )
    if len(argv) > 1:
        tallinn_stop_mapping(argv[1])


if __name__ == "__main__":
    main(sys.argv)
