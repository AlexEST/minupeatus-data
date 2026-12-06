"""Every tunable number and name of the pipeline, in one place."""

from __future__ import annotations

FEED_URL = "https://eu-gtfs.remix.com/estonia_unified_gtfs.zip"
FEED_DOWNLOAD_TIMEOUT_S = 300
# Resolved with zoneinfo when the pipeline runs (the system tz database; Windows has none, pass --today there).
TIMEZONE = "Europe/Tallinn"

# timetable.db format (TZ §6, owner decisions in REPORT_stage0.md §12)
SCHEMA_VERSION = 1
HORIZON_DAYS = 400
GROUP_CLUSTER_RADIUS_M = 250.0
TRANSFER_RADIUS_M = 300.0
# Walking speed for transfer.walk_sec (v1.1 routing); TZ does not fix one, 1.2 m/s is a common planning value.
WALK_SPEED_M_PER_S = 1.2

# Quality checks (TZ §5.2)
MAX_COUNT_CHANGE = 0.20
# About 60 % of what the feed held at stage 0 (REPORT_stage0.md §6: 16 768 stops, 2 344 routes, 59 617 trips).
MIN_STOPS = 10_000
MIN_ROUTES = 1_400
MIN_TRIPS = 35_000
ACTIVE_DAYS_AHEAD = 7
# An authority whose coverage ends sooner than this is reported as a warning (owner decision 2).
COVERAGE_WARNING_DAYS = 7

# Publication (TZ §7)
MANIFEST_SCHEMA = 1
PUBLIC_PREFIX = "/minupeatus/v1"
OBJECT_PREFIX = "v1"
MANIFEST_KEY = f"{OBJECT_PREFIX}/manifest.json"
DB_KEY_PREFIX = f"{OBJECT_PREFIX}/db/"
DB_SUFFIX = ".sqlite.gz"
KEEP_VERSIONS = 5
GZIP_LEVEL = 9
