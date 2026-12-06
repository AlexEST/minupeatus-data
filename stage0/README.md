# Stage 0 scripts

Measurement scripts for `REPORT_stage0.md`. Python 3.12+, standard library only; `mypy --strict` clean.
Downloaded feeds are untrusted input: keep them under `work/` and run Python with `-I`.

```bash
# 1. Feeds (URLs from peatus.ee → "Veebilehest ja ühistranspordi avaandmetest")
mkdir -p work/feeds/regional work/out
curl -sS -o work/feeds/estonia_unified_gtfs.zip https://eu-gtfs.remix.com/estonia_unified_gtfs.zip
for n in tallinn tartu parnu narva kohtla_jarve rakvere harjumaa laanemaa laane_virumaa raplamaa ida_viru \
         jogevamaa jarvamaa polvamaa vorumaa parnumaa tartumaa valgamaa viljandimaa hiiumaa saaremaa \
         kaugliinid elron tslaevad; do
  curl -sS -o work/feeds/regional/$n.zip https://eu-gtfs.remix.com/$n.zip
done

# 2. Files, columns, row counts
python -I -X utf8 stage0/inventory.py work/out/inventory_unified.json work/feeds/estonia_unified_gtfs.zip
python -I -X utf8 stage0/inventory.py work/out/inventory_regional.json work/feeds/regional/*.zip

# 3. Naive SQLite (shapes skipped) and its gzip size
python -I -X utf8 stage0/naive_db.py work/feeds/estonia_unified_gtfs.zip work/out/naive.sqlite
gzip -9 -k -c work/out/naive.sqlite | wc -c

# 4. Stop grouping strategies
python -I -X utf8 stage0/analyze_stops.py work/out/naive.sqlite

# 5. Compact SQLite prototype (TZ §6.1) + round-trip; calendar_base = day before the build
python -I -X utf8 stage0/compact_db.py work/out/naive.sqlite work/out/compact.sqlite 2026-12-05
gzip -9 -k -c work/out/compact.sqlite | wc -c

# 6. Validity per feed, stop_times quirks, calendar cross-check, coverage per authority, table sizes
python -I -X utf8 stage0/feed_facts.py work/feeds/regional work/out/naive.sqlite work/out/compact.sqlite 2026-12-05

# 7. Real-time sources (read-only)
python -I -X utf8 stage0/probe_realtime.py work/out/naive.sqlite
```

Numbers depend on the day the feeds are downloaded.
