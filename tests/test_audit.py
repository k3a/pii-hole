import os
import sqlite3
import stat

from piihole.masking import mask_value
from piihole.audit import FAILURE_COUNT_SQL, SCHEMA_VERSION, AuditLog


async def test_record_and_recent(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    await log.record("req1", "EMAIL_ADDRESS", "a@b.fr", "[EMAIL_1]", "Email (Medium)", "request")
    await log.record("req1", "PERSON", "Jean Dupont", "[PERSON_1]", "Email (Medium)", "request")
    rows = await log.recent(limit=10)
    assert len(rows) == 2
    assert rows[0]["entity_type"] == "PERSON"
    assert rows[0]["value"] == mask_value("Jean Dupont")
    assert rows[0]["direction"] == "request"
    await log.close()


async def test_file_permissions_600(tmp_path):
    path = tmp_path / "audit.db"
    log = AuditLog(str(path), retention_days=30)
    await log.open()
    mode = stat.S_IMODE(os.stat(path).st_mode)
    assert mode == 0o600
    await log.close()


async def test_stats_and_failures(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    await log.record("r1", "EMAIL_ADDRESS", "a@b.fr", "[EMAIL_1]", "Email (Medium)", "request")
    await log.record("r2", "EMAIL_ADDRESS", "c@d.fr", "[EMAIL_2]", "Email (Medium)", "request")
    await log.record_failure("r3", "TimeoutError()")
    s = await log.stats()
    assert s["total_events"] == 3
    assert s["failures"] == 1
    assert s["by_type"]["EMAIL_ADDRESS"] == 2
    await log.close()


async def test_stats_ignores_response_direction_restorations(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    await log.record("r1", "EMAIL_ADDRESS", "a@b.fr", "[EMAIL_1]", "Email (Medium)", "request")
    await log.record("r1", "EMAIL_ADDRESS", "a@b.fr", "[EMAIL_1]", None, "response")
    s = await log.stats()
    assert s["total_events"] == 1
    assert s["by_type"] == {"EMAIL_ADDRESS": 1}
    rows = await log.recent()
    assert {row["direction"] for row in rows} == {"request", "response"}
    await log.close()


async def test_open_creates_index_for_stats_queries(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    async with log._db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index'"
    ) as cursor:
        names = {row["name"] async for row in cursor}
    assert "idx_events_direction_type" in names
    await log.close()


async def test_stats_query_uses_the_index_instead_of_scanning(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    async with log._db.execute(
        "EXPLAIN QUERY PLAN SELECT COUNT(*) FROM events WHERE direction = 'request'"
    ) as cursor:
        plan = " ".join([row["detail"] async for row in cursor])
    assert "idx_events_direction_type" in plan
    assert "SCAN events" not in plan
    await log.close()


async def test_failure_count_seeks_the_index_instead_of_scanning_it(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    async with log._db.execute(
        f"EXPLAIN QUERY PLAN {FAILURE_COUNT_SQL}"
    ) as cursor:
        plan = " ".join([row["detail"] async for row in cursor])
    assert "SEARCH events" in plan
    assert "SCAN" not in plan
    await log.close()


async def test_purge_removes_old_rows(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    await log.record("r1", "PERSON", "Jean", "[PERSON_1]", "Email (Medium)", "request")
    await log._db.execute(
        "UPDATE events SET ts = '2020-01-01T00:00:00+00:00'"
    )
    await log._db.commit()
    assert await log.purge() == 1
    assert await log.recent() == []
    await log.close()


CLEAR_KEY = "sk-" + "live" + "Q7x2" * 6


async def test_full_value_never_reaches_the_database_file(tmp_path):
    path = tmp_path / "audit.db"
    log = AuditLog(str(path), retention_days=30)
    await log.open()
    await log.record("r1", "SECRET", CLEAR_KEY, "sk-1234567890abcdefghijklmnopqrstuvwxyzABCDEF1234", None, "request")
    await log.record("r1", "SECRET", CLEAR_KEY, "sk-1234567890abcdefghijklmnopqrstuvwxyzABCDEF1234", None, "response")
    rows = await log.recent()
    await log.close()
    assert {row["value"] for row in rows} == {mask_value(CLEAR_KEY)}
    raw = path.read_bytes()
    assert CLEAR_KEY.encode() not in raw
    assert CLEAR_KEY[8:].encode() not in raw


async def test_detection_failure_reason_stays_readable(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    await log.record_failure("r1", "TimeoutError()")
    [row] = await log.recent()
    await log.close()
    assert row["entity_type"] == "DETECTION_FAILURE"
    assert row["value"] == "TimeoutError()"


def make_legacy_db(path):
    db = sqlite3.connect(path)
    db.executescript(
        """
        CREATE TABLE events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
            request_id TEXT NOT NULL, entity_type TEXT NOT NULL, value TEXT,
            token TEXT, lang TEXT, direction TEXT NOT NULL);
        CREATE TABLE mappings (
            token TEXT PRIMARY KEY, value TEXT NOT NULL, entity_type TEXT NOT NULL,
            created_at TEXT NOT NULL, last_used_at TEXT NOT NULL);
        """
    )
    now = "2026-12-01T00:00:00+00:00"
    db.execute(
        "INSERT INTO events (ts, request_id, entity_type, value, token, lang, direction)"
        " VALUES (?, 'r1', 'SECRET', ?, 'sk-1234567890abcdefghijklmnopqrstuvwxyzABCDEF1234', 'en', 'request')",
        (now, CLEAR_KEY),
    )
    db.execute(
        "INSERT INTO events (ts, request_id, entity_type, value, token, lang, direction)"
        " VALUES (?, 'r2', 'DETECTION_FAILURE', 'TimeoutError()', '', NULL, 'request')",
        (now,),
    )
    db.execute(
        "INSERT INTO mappings VALUES ('sk-1234567890abcdefghijklmnopqrstuvwxyzABCDEF1234', ?, 'SECRET', ?, ?)",
        (CLEAR_KEY, now, now),
    )
    db.commit()
    db.close()


async def test_legacy_database_is_scrubbed_once(tmp_path):
    path = tmp_path / "audit.db"
    make_legacy_db(path)
    assert CLEAR_KEY.encode() in path.read_bytes()

    log = AuditLog(str(path), retention_days=30)
    await log.open()
    rows = {row["entity_type"]: row["value"] for row in await log.recent()}
    assert rows == {"SECRET": mask_value(CLEAR_KEY), "DETECTION_FAILURE": "TimeoutError()"}
    tables = {
        r[0] async for r in await log._db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "mappings" not in tables
    await log.close()
    assert CLEAR_KEY.encode() not in path.read_bytes()
    assert CLEAR_KEY[8:].encode() not in path.read_bytes()

    # A second start must not mask the already masked values again.
    log = AuditLog(str(path), retention_days=30)
    await log.open()
    rows = {row["entity_type"]: row["value"] for row in await log.recent()}
    await log.close()
    assert rows["SECRET"] == mask_value(CLEAR_KEY)
    assert sqlite3.connect(path).execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


async def test_rule_is_stored_and_legacy_database_gains_the_column(tmp_path):
    path = tmp_path / "audit.db"
    make_legacy_db(path)
    log = AuditLog(str(path), retention_days=30)
    await log.open()
    async with log._db.execute("PRAGMA table_info(events)") as cursor:
        columns = {row["name"] async for row in cursor}
    assert "rule" in columns
    await log.record("r9", "SECRET", CLEAR_KEY, "password=false", "api-key-sk", "request")
    rows = await log.recent()
    await log.close()
    assert rows[0]["rule"] == "api-key-sk"
    assert all(row["rule"] is None for row in rows[1:])
