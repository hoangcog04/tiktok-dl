from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import aiosqlite

from core.tiktok_models import TikTokItem


def _now_ts() -> int:
    return int(datetime.now(timezone.utc).timestamp())


class TopicDatabase:
    def __init__(self, db_path: str = "tiktok_downloader.db"):
        self.db_path = str(db_path)
        self._conn: Optional[aiosqlite.Connection] = None

    async def initialize(self) -> None:
        Path(self.db_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA synchronous=NORMAL")
        await self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS crawl_run (
                run_id TEXT PRIMARY KEY,
                topic TEXT NOT NULL,
                region TEXT NOT NULL,
                language TEXT NOT NULL,
                days INTEGER NOT NULL,
                requested_limit INTEGER NOT NULL,
                candidate_limit INTEGER NOT NULL,
                status TEXT NOT NULL,
                candidate_count INTEGER NOT NULL DEFAULT 0,
                eligible_count INTEGER NOT NULL DEFAULT 0,
                selected_count INTEGER NOT NULL DEFAULT 0,
                success_count INTEGER NOT NULL DEFAULT 0,
                failed_count INTEGER NOT NULL DEFAULT 0,
                output_dir TEXT,
                error TEXT,
                created_at INTEGER NOT NULL,
                finished_at INTEGER
            );

            CREATE TABLE IF NOT EXISTS candidate (
                item_id TEXT PRIMARY KEY,
                source_url TEXT NOT NULL,
                media_type TEXT NOT NULL,
                title TEXT,
                description TEXT,
                author_id TEXT,
                author_unique_id TEXT,
                author_name TEXT,
                create_time INTEGER,
                view_count INTEGER,
                like_count INTEGER,
                comment_count INTEGER,
                share_count INTEGER,
                duration REAL,
                hashtags TEXT,
                metadata TEXT,
                metric_snapshot_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS topic_match (
                run_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                topic TEXT NOT NULL,
                matched_query TEXT,
                rank INTEGER,
                PRIMARY KEY (run_id, item_id),
                FOREIGN KEY (run_id) REFERENCES crawl_run(run_id),
                FOREIGN KEY (item_id) REFERENCES candidate(item_id)
            );

            CREATE TABLE IF NOT EXISTS download (
                item_id TEXT PRIMARY KEY,
                file_path TEXT,
                status TEXT NOT NULL,
                error TEXT,
                downloaded_at INTEGER,
                updated_at INTEGER NOT NULL,
                FOREIGN KEY (item_id) REFERENCES candidate(item_id)
            );

            CREATE INDEX IF NOT EXISTS idx_candidate_create_time
                ON candidate(create_time);
            CREATE INDEX IF NOT EXISTS idx_candidate_view_count
                ON candidate(view_count DESC);
            CREATE INDEX IF NOT EXISTS idx_topic_match_run_rank
                ON topic_match(run_id, rank);
            """
        )
        await self._conn.commit()

    def _db(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("TopicDatabase.initialize() must be called first")
        return self._conn

    async def start_run(self, data: Dict[str, Any]) -> None:
        await self._db().execute(
            """
            INSERT INTO crawl_run (
                run_id, topic, region, language, days, requested_limit,
                candidate_limit, status, output_dir, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?, ?)
            """,
            (
                data["run_id"],
                data["topic"],
                data["region"],
                data["language"],
                data["days"],
                data["requested_limit"],
                data["candidate_limit"],
                data.get("output_dir", ""),
                _now_ts(),
            ),
        )
        await self._db().commit()

    async def upsert_candidate(self, item: TikTokItem) -> None:
        now = _now_ts()
        await self._db().execute(
            """
            INSERT INTO candidate (
                item_id, source_url, media_type, title, description,
                author_id, author_unique_id, author_name, create_time,
                view_count, like_count, comment_count, share_count, duration,
                hashtags, metadata, metric_snapshot_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(item_id) DO UPDATE SET
                source_url=excluded.source_url,
                media_type=excluded.media_type,
                title=excluded.title,
                description=excluded.description,
                author_id=excluded.author_id,
                author_unique_id=excluded.author_unique_id,
                author_name=excluded.author_name,
                create_time=excluded.create_time,
                view_count=excluded.view_count,
                like_count=excluded.like_count,
                comment_count=excluded.comment_count,
                share_count=excluded.share_count,
                duration=excluded.duration,
                hashtags=excluded.hashtags,
                metadata=excluded.metadata,
                metric_snapshot_at=excluded.metric_snapshot_at,
                updated_at=excluded.updated_at
            """,
            (
                item.item_id,
                item.webpage_url or item.source_url,
                item.media_type,
                item.title,
                item.description,
                item.author_id,
                item.author_unique_id,
                item.author_name,
                item.create_time,
                item.view_count,
                item.like_count,
                item.comment_count,
                item.share_count,
                item.duration,
                json.dumps(item.hashtags, ensure_ascii=False),
                json.dumps(item.raw_metadata, ensure_ascii=False, default=str),
                now,
                now,
            ),
        )

    async def upsert_match(self, run_id: str, topic: str, item: TikTokItem) -> None:
        await self._db().execute(
            """
            INSERT INTO topic_match (run_id, item_id, topic, matched_query, rank)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(run_id, item_id) DO UPDATE SET
                matched_query=excluded.matched_query,
                rank=excluded.rank
            """,
            (run_id, item.item_id, topic, item.matched_query, item.rank),
        )

    async def get_downloaded_path(self, item_id: str) -> str:
        cursor = await self._db().execute(
            "SELECT file_path FROM download WHERE item_id=? AND status='success'",
            (item_id,),
        )
        row = await cursor.fetchone()
        if not row or not row[0]:
            return ""
        path = Path(row[0])
        if path.is_file() and path.stat().st_size > 0:
            return str(path)
        if path.is_dir() and any(child.is_file() for child in path.iterdir()):
            return str(path)
        return ""

    async def record_download(
        self,
        item_id: str,
        *,
        status: str,
        file_path: str = "",
        error: str = "",
    ) -> None:
        now = _now_ts()
        await self._db().execute(
            """
            INSERT INTO download (
                item_id, file_path, status, error, downloaded_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(item_id) DO UPDATE SET
                file_path=excluded.file_path,
                status=excluded.status,
                error=excluded.error,
                downloaded_at=excluded.downloaded_at,
                updated_at=excluded.updated_at
            """,
            (
                item_id,
                file_path,
                status,
                error,
                now if status == "success" else None,
                now,
            ),
        )
        await self._db().commit()

    async def finish_run(self, run_id: str, data: Dict[str, Any]) -> None:
        await self._db().execute(
            """
            UPDATE crawl_run SET
                status=?, candidate_count=?, eligible_count=?,
                selected_count=?, success_count=?, failed_count=?,
                output_dir=?, error=?, finished_at=?
            WHERE run_id=?
            """,
            (
                data["status"],
                data.get("candidate_count", 0),
                data.get("eligible_count", 0),
                data.get("selected_count", 0),
                data.get("success_count", 0),
                data.get("failed_count", 0),
                data.get("output_dir", ""),
                data.get("error", ""),
                _now_ts(),
                run_id,
            ),
        )
        await self._db().commit()

    async def commit(self) -> None:
        await self._db().commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
