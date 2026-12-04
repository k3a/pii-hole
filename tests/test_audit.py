import os
import stat

from piihole.audit import FAILURE_COUNT_SQL, AuditLog


async def test_record_and_recent(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    await log.record("req1", "EMAIL_ADDRESS", "a@b.fr", "[EMAIL_1]", "fr", "request")
    await log.record("req1", "PERSON", "Jean Dupont", "[PERSON_1]", "fr", "request")
    rows = await log.recent(limit=10)
    assert len(rows) == 2
    assert rows[0]["entity_type"] == "PERSON"
    assert rows[0]["value"] == "Jean Dupont"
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
    await log.record("r1", "EMAIL_ADDRESS", "a@b.fr", "[EMAIL_1]", "fr", "request")
    await log.record("r2", "EMAIL_ADDRESS", "c@d.fr", "[EMAIL_2]", "en", "request")
    await log.record_failure("r3", "TimeoutError()")
    s = await log.stats()
    assert s["total_events"] == 3
    assert s["failures"] == 1
    assert s["by_type"]["EMAIL_ADDRESS"] == 2
    await log.close()


async def test_stats_ignores_response_direction_restorations(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    await log.record("r1", "EMAIL_ADDRESS", "a@b.fr", "[EMAIL_1]", "fr", "request")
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
    await log.record("r1", "PERSON", "Jean", "[PERSON_1]", "fr", "request")
    await log._db.execute(
        "UPDATE events SET ts = '2020-01-01T00:00:00+00:00'"
    )
    await log._db.commit()
    assert await log.purge() == 1
    assert await log.recent() == []
    await log.close()


async def test_mappings_roundtrip_and_purge(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    await log.save_mappings(
        [("[EMAIL_1]", "a@b.fr", "EMAIL_ADDRESS"), ("[PERSON_1]", "Jean", "PERSON")]
    )
    assert sorted(await log.load_mappings()) == [
        ("[EMAIL_1]", "a@b.fr", "EMAIL_ADDRESS"),
        ("[PERSON_1]", "Jean", "PERSON"),
    ]
    await log._db.execute(
        "UPDATE mappings SET last_used_at = '2000-01-01T00:00:00+00:00'"
        " WHERE token = '[EMAIL_1]'"
    )
    await log._db.commit()
    assert await log.purge_mappings() == ["[EMAIL_1]"]
    assert [m[0] for m in await log.load_mappings()] == ["[PERSON_1]"]
    await log.close()


async def test_save_mappings_refreshes_last_used(tmp_path):
    log = AuditLog(str(tmp_path / "audit.db"), retention_days=30)
    await log.open()
    row = ("[EMAIL_1]", "a@b.fr", "EMAIL_ADDRESS")
    await log.save_mappings([row])
    await log._db.execute("UPDATE mappings SET last_used_at = '2000-01-01T00:00:00+00:00'")
    await log._db.commit()
    await log.save_mappings([row])
    assert await log.purge_mappings() == []
    await log.close()
