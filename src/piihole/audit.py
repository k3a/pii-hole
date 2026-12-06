from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import aiosqlite

from .masking import mask_value

# Bumped when stored data needs a one-time fix-up; see AuditLog._migrate.
SCHEMA_VERSION = 2

# DETECTION_FAILURE rows hold the exception text, not a detected value.
FAILURE_TYPE = "DETECTION_FAILURE"

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    request_id TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    value TEXT,
    token TEXT,
    rule TEXT,
    direction TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events (ts);
CREATE INDEX IF NOT EXISTS idx_events_direction_type
    ON events (direction, entity_type);
"""


# record_failure() always writes with direction 'request', so restating it here
# is a no-op on the result but lets SQLite seek into the composite index rather
# than scan it end to end.
FAILURE_COUNT_SQL = (
    "SELECT COUNT(*) FROM events"
    " WHERE direction = 'request' AND entity_type = 'DETECTION_FAILURE'"
)


class AuditLog:
    def __init__(self, db_path: str, retention_days: int) -> None:
        self.db_path = db_path
        self.retention_days = retention_days
        self._db: aiosqlite.Connection | None = None

    async def open(self) -> None:
        self._db = await aiosqlite.connect(self.db_path)
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(SCHEMA)
        await self._db.commit()
        os.chmod(self.db_path, 0o600)
        await self._migrate()

    async def _migrate(self) -> None:
        """Bring a database written by an older version up to date, once.

        Version 0 kept every detected value verbatim in `events` and, in a
        `mappings` table, every token's full value for 90 days. Neither is
        kept any more, so the table is dropped and old values are masked, then
        VACUUM rewrites the file so the clear text does not linger in free pages.

        Version 1 had a `lang` column that language-agnostic detection never
        filled. Version 2 adds `rule` (which pattern/banlist line matched) in
        its place; the dead `lang` column is left in old files, unread.
        """
        async with self._db.execute("PRAGMA user_version") as cursor:
            version = (await cursor.fetchone())[0]
        if version >= SCHEMA_VERSION:
            return
        if version < 2:
            async with self._db.execute("PRAGMA table_info(events)") as cursor:
                columns = {row["name"] async for row in cursor}
            if "rule" not in columns:
                await self._db.execute("ALTER TABLE events ADD COLUMN rule TEXT")
        await self._db.execute("DROP TABLE IF EXISTS mappings")
        async with self._db.execute(
            "SELECT id, value FROM events WHERE entity_type != ? AND value IS NOT NULL",
            (FAILURE_TYPE,),
        ) as cursor:
            masked = [(mask_value(row["value"]), row["id"]) async for row in cursor]
        await self._db.executemany("UPDATE events SET value = ? WHERE id = ?", masked)
        await self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        await self._db.commit()
        await self._db.execute("VACUUM")

    async def close(self) -> None:
        if self._db is not None:
            await self._db.close()
            self._db = None

    async def record(
        self,
        request_id: str,
        entity_type: str,
        value: str,
        token: str,
        rule: str | None,
        direction: str,
    ) -> None:
        # The one place a detected value reaches the database: callers pass the
        # real value and it is masked here, so no call site can forget.
        await self._insert(request_id, entity_type, mask_value(value), token, rule, direction)

    async def _insert(
        self,
        request_id: str,
        entity_type: str,
        value: str,
        token: str,
        rule: str | None,
        direction: str,
    ) -> None:
        await self._db.execute(
            "INSERT INTO events (ts, request_id, entity_type, value, token, rule, direction)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                datetime.now(timezone.utc).isoformat(),
                request_id,
                entity_type,
                value,
                token,
                rule,
                direction,
            ),
        )
        await self._db.commit()

    async def record_failure(self, request_id: str, reason: str) -> None:
        await self._insert(request_id, FAILURE_TYPE, reason, "", None, "request")

    async def purge(self) -> int:
        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=self.retention_days)
        ).isoformat()
        cursor = await self._db.execute("DELETE FROM events WHERE ts < ?", (cutoff,))
        await self._db.commit()
        return cursor.rowcount

    async def stats(self) -> dict:
        total = (
            await (
                await self._db.execute(
                    "SELECT COUNT(*) FROM events WHERE direction = 'request'"
                )
            ).fetchone()
        )[0]
        failures = (
            await (await self._db.execute(FAILURE_COUNT_SQL)).fetchone()
        )[0]
        by_type: dict[str, int] = {}
        async with self._db.execute(
            "SELECT entity_type, COUNT(*) AS n FROM events"
            " WHERE direction = 'request' GROUP BY entity_type"
        ) as cursor:
            async for row in cursor:
                by_type[row["entity_type"]] = row["n"]
        return {"total_events": total, "failures": failures, "by_type": by_type}

    async def recent(self, limit: int = 50, offset: int = 0) -> list[dict]:
        async with self._db.execute(
            "SELECT ts, request_id, entity_type, value, token, rule, direction"
            " FROM events ORDER BY id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ) as cursor:
            return [dict(row) async for row in cursor]
