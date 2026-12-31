# minupeatus-data

Конвейер сборки `timetable.db` для приложения Minu peatus: раз в сутки скачивает единый GTFS-фид
регистра общественного транспорта, проверяет его, собирает компактную SQLite-базу и публикует её в
Cloudflare R2. Раздаёт файл Worker из `minupeatus-worker`.

Спецификация: `TZ_minupeatus_v0.2.md` §5–§7 с решениями владельца из [REPORT_stage0.md](REPORT_stage0.md) §12.

## Как работает (TZ §5.1)

1. Скачать `https://eu-gtfs.remix.com/estonia_unified_gtfs.zip`, посчитать его sha256.
2. Проверить структуру: обязательные файлы и колонки (`minupeatus_data/gtfs.py`).
3. Проверить ссылки и время в рейсах (`quality.check_feed`).
4. Собрать базу (`timetable.py`, `database.py`).
5. Проверить результат: минимумы, ±20 % к прошлой сборке, рейсы на 7 дней вперёд, срок действия,
   round-trip всех рейсов (`quality.check_timetable`, `check_round_trip`). Любой провал — выход с
   ошибкой, ничего не публикуется.
6. Если хеш содержимого совпадает с опубликованным — не публиковать, только записать проверку.
7. Иначе: gzip, загрузить базу, затем манифест; удалить из R2 всё, кроме пяти новейших версий.
8. Записать `state/last_build.json`; workflow коммитит его после каждого запуска.

## Запуск

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # Linux/macOS: .venv/bin/pip
python -m mypy
python -m unittest discover -s tests -t .

# сухой прогон: собрать и проверить в work/build, ничего не публиковать
python -m minupeatus_data.pipeline --today 2026-12-06
# публикация (нужны R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET)
python -m minupeatus_data.pipeline --publish
```

На Windows нет системной базы часовых поясов, поэтому там `--today` обязателен. В GitHub Actions
(Ubuntu) дата берётся по Таллину.

## Настройка (делает владелец)

1. Cloudflare → R2 → **Create bucket** `minupeatus-data`.
2. R2 → **Manage API tokens** → **Create API token**: права *Object Read & Write*, только этот bucket.
   Сохранить Access Key ID и Secret Access Key; Account ID — на странице R2.
3. GitHub → `minupeatus-data` → Settings → Secrets and variables → Actions:
   `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET` (= `minupeatus-data`).
4. Actions → **build-timetable** → *Run workflow*: первая публикация. Дальше — каждую ночь в 01:17 UTC.

Приёмка этапа 1 (TZ §15): три ночи подряд без вмешательства, манифест и файл доступны по URL Worker.

## Формат `timetable.db` (schema_version 1)

Таблицы TZ §6.1 и два дополнения по решениям владельца: `pattern_stop.flags` и `coverage`.

| Что | Как устроено |
|---|---|
| `meta` | `schema_version`, `data_version`, `built_at`, `feed_sha256`, `valid_from`, `valid_to`, `calendar_base` (ISO-даты) |
| `stop_group.id` | наименьший номер столба группы в регистре (`stop.gtfs_id`). Не меняется от ночи к ночи: приложение хранит его в маршрутах, на открытых экранах и в виджетах. Если номера нет ни у одного столба группы — число из `gtfs_id` первого из них, тоже постоянное, и предупреждение в журнале (`numbers.py`) |
| `route.id` | число из региона, вида транспорта и номера линии (у однофамильцев — ещё из полного названия). Тоже не меняется; номера линий самого фида не годятся, за ночь меняется 200–300 из 2 350 |
| остальные `id` | место в отсортированном списке, верны только внутри одного файла |
| `service.days` | 50 байт = 400 дней. День `calendar_base + N` активен, если в байте `N / 8` установлен бит `N % 8` (младший бит — первый день). `calendar_base` — 1-е число предыдущего месяца от дня сборки |
| `time_profile.offsets` | zigzag-varint (LEB128) дельт, по две на остановку: прибытие − прошлое отправление (для первой остановки — прибытие − `trip.start_sec`), затем отправление − прибытие. Время в секундах от начала сервисного дня, может быть > 24 ч |
| `pattern_stop.flags` | биты 0–1 — GTFS `pickup_type`, биты 2–3 — `drop_off_type` (0 обычная, 1 нельзя, 2 по звонку, 3 сказать водителю). `seq` — с 0 |
| `trip.headsign` | NULL, если совпадает с `pattern.headsign` |
| `coverage` | `authority` (= `route.authority`), `valid_from`, `valid_to` — первый и последний день с рейсами этого региона в горизонте. По нему приложение решает «на эту дату расписания нет» и баннер срока |
| `stop_group` | станция (`parent_station`) вместе с одноимёнными остановками в 250 м от неё или её платформ; остальные — одинаковые `name_norm` в кластерах 250 м независимо от `stop_area`; `area` — самая частая у участников, у которых она указана. `name_norm` — Приложение А (`minupeatus_data/normalize.py`; тот же алгоритм нужен в приложении, контрольные пары — `tests/test_normalize.py`) |
| `transfer` | пары групп ближе 300 м в обе стороны, `walk_sec` при 1,2 м/с (задел v1.1) |
| `route.type` | GTFS `route_type`: 0 трамвай, 2 поезд, 3 автобус, 4 паром, 1100 самолёт |

## Манифест (TZ §7)

R2-ключи: `v1/manifest.json`, `v1/db/<data_version>.sqlite.gz`. Worker отдаёт их как
`/minupeatus/v1/manifest` и `/minupeatus/v1/db/<data_version>.sqlite.gz`. `data_version` —
`YYYY-MM-DD.N`, N — номер публикации за день. Файл базы — `application/gzip`, без `Content-Encoding`:
приложение распаковывает его само.

## Этап 0

Разведка данных и её скрипты — [REPORT_stage0.md](REPORT_stage0.md), `stage0/`.
