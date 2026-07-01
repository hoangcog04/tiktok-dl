from __future__ import annotations

import asyncio
import csv
import json
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from core.tiktok_discovery import TikTokSearchDiscovery
from core.tiktok_extractor import TikTokExtractor
from core.tiktok_models import TikTokItem, TopicCrawlResult, TopicSpec
from storage.topic_database import TopicDatabase
from utils.logger import setup_logger
from utils.validators import sanitize_filename

logger = setup_logger("TopicCrawler")

_AUDIO_EXTENSIONS = {".aac", ".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav"}


def _normalize_text(value: str) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).casefold().strip()


def _match_item(item: TikTokItem, terms: Sequence[str]) -> str:
    haystack = _normalize_text(
        " ".join([item.title, item.description, *item.hashtags])
    )
    compact_hashtags = {_normalize_text(tag).replace(" ", "") for tag in item.hashtags}
    for term in terms:
        normalized = _normalize_text(term).lstrip("#")
        if not normalized:
            continue
        if normalized in haystack or normalized.replace(" ", "") in compact_hashtags:
            return term
    return ""


def _eligible(item: TikTokItem, *, cutoff: Optional[int], terms: Sequence[str]) -> bool:
    if cutoff is not None and (item.create_time is None or item.create_time < cutoff):
        return False
    matched = _match_item(item, terms)
    if matched:
        item.matched_query = matched
        return True
    if not item.description and not item.title and not item.hashtags:
        return False
    item.matched_query = ""
    return True


def rank_items(items: Iterable[TikTokItem]) -> List[TikTokItem]:
    ranked = sorted(
        items,
        key=lambda item: (
            -(item.view_count or 0),
            -item.like_count,
            -item.comment_count,
            -(item.create_time or 0),
            item.item_id,
        ),
    )
    for index, item in enumerate(ranked, 1):
        item.rank = index
    return ranked


class TopicCrawler:
    def __init__(
        self,
        *,
        output_path: str,
        database: TopicDatabase,
        extractor: TikTokExtractor,
        discovery: TikTokSearchDiscovery,
        thread: int = 5,
    ):
        self.output_path = Path(output_path).expanduser()
        self.output_path.mkdir(parents=True, exist_ok=True)
        self.database = database
        self.extractor = extractor
        self.discovery = discovery
        self.worker_count = max(1, int(thread))
        self.discovery_semaphore = asyncio.Semaphore(min(4, self.worker_count))
        self.extract_semaphore = asyncio.Semaphore(self.worker_count)
        self.download_semaphore = asyncio.Semaphore(min(8, self.worker_count))

    async def crawl(
        self,
        topic: TopicSpec,
        *,
        limit: int,
        days: int,
        candidate_limit: int,
        region: str,
        language: str,
    ) -> TopicCrawlResult:
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:6]
        topic_dir = self.output_path / sanitize_filename(topic.name) / run_id
        video_dir = topic_dir / "videos"
        topic_dir.mkdir(parents=True, exist_ok=True)
        video_dir.mkdir(parents=True, exist_ok=True)
        await self.database.start_run(
            {
                "run_id": run_id,
                "topic": topic.name,
                "region": region,
                "language": language,
                "days": days,
                "requested_limit": limit,
                "candidate_limit": candidate_limit,
                "output_dir": str(topic_dir),
            }
        )

        candidate_urls: List[str] = []
        selected: List[TikTokItem] = []
        eligible_count = 0
        error = ""
        try:
            candidate_urls = await self._discover_topic(
                topic,
                candidate_limit=candidate_limit,
                region=region,
                language=language,
            )
            if not candidate_urls:
                raise RuntimeError(
                    "TikTok Search returned no candidates. Run "
                    "'tiktok-dl capture-cookies' and configure a proxy for "
                    "the target region if TikTok blocks this IP."
                )
            extracted = await self._extract_candidates(candidate_urls)
            if not extracted:
                raise RuntimeError(
                    "Candidates were discovered but metadata extraction failed. "
                    "Refresh cookies or proxy, then retry."
                )
            for item in extracted:
                await self.database.upsert_candidate(item)
            await self.database.commit()
            cutoff = None
            if days > 0:
                cutoff = int(datetime.now(timezone.utc).timestamp()) - days * 86400
            terms = topic.search_terms()
            eligible = [
                item for item in extracted if _eligible(item, cutoff=cutoff, terms=terms)
            ]
            eligible_count = len(eligible)
            selected = rank_items(eligible)[:limit]
            selected = await self._refresh_selected(
                selected,
                cutoff=cutoff,
                terms=terms,
            )
            selected = rank_items(selected)[:limit]
            for index, item in enumerate(selected, 1):
                item.rank = index
                await self.database.upsert_candidate(item)
                await self.database.upsert_match(run_id, topic.name, item)
            await self.database.commit()

            await self._download_selected(selected, video_dir)
            self._write_outputs(
                topic_dir,
                run_id=run_id,
                topic=topic.name,
                region=region,
                language=language,
                days=days,
                requested_limit=limit,
                candidate_count=len(candidate_urls),
                eligible_count=len(eligible),
                items=selected,
            )
            success = sum(item.download_status == "success" for item in selected)
            failed = sum(item.download_status == "failed" for item in selected)
            skipped = sum(item.download_status == "skipped" for item in selected)
            status = (
                "success"
                if len(selected) == limit and failed == 0
                else "partial"
            )
        except Exception as exc:
            logger.exception("Topic crawl failed: %s", topic.name)
            error = f"{type(exc).__name__}: {exc}"
            success = sum(item.download_status == "success" for item in selected)
            failed = max(1, sum(item.download_status == "failed" for item in selected))
            skipped = sum(item.download_status == "skipped" for item in selected)
            status = "failed"
            (topic_dir / "run.json").write_text(
                json.dumps(
                    {
                        "run_id": run_id,
                        "topic": topic.name,
                        "status": status,
                        "candidate_count": len(candidate_urls),
                        "selected_count": len(selected),
                        "error": error,
                        "created_at": datetime.now(timezone.utc)
                        .isoformat()
                        .replace("+00:00", "Z"),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

        result = TopicCrawlResult(
            run_id=run_id,
            topic=topic.name,
            status=status,
            candidate_count=len(candidate_urls),
            eligible_count=eligible_count,
            selected_count=len(selected),
            success=success,
            failed=failed,
            skipped=skipped,
            output_dir=str(topic_dir),
            items=selected,
        )
        await self.database.finish_run(
            run_id,
            {
                "status": status,
                "candidate_count": len(candidate_urls),
                "eligible_count": result.eligible_count,
                "selected_count": len(selected),
                "success_count": success,
                "failed_count": failed,
                "output_dir": str(topic_dir),
                "error": error,
            },
        )
        if status == "failed":
            raise RuntimeError(error)
        return result

    async def _discover_topic(
        self,
        topic: TopicSpec,
        *,
        candidate_limit: int,
        region: str,
        language: str,
    ) -> List[str]:
        terms = topic.search_terms()
        if not terms:
            return []
        per_term_limit = min(
            candidate_limit,
            max(120, candidate_limit // len(terms) + 50),
        )

        async def discover_one(term: str) -> List[str]:
            async with self.discovery_semaphore:
                try:
                    found = await self.discovery.discover(
                        term,
                        candidate_limit=per_term_limit,
                        region=region,
                        language=language,
                    )
                    logger.info("Discovery term=%s found=%s", term, len(found))
                    return found
                except Exception as exc:
                    logger.warning("Discovery failed term=%s error=%s", term, exc)
                    return []

        batches = await asyncio.gather(*(discover_one(term) for term in terms))
        seen = set()
        urls: List[str] = []
        for found in batches:
            for url in found:
                item_id = url.rstrip("/").rsplit("/", 1)[-1].split("?", 1)[0]
                if item_id in seen:
                    continue
                seen.add(item_id)
                urls.append(url)
                if len(urls) >= candidate_limit:
                    break
        return urls

    async def _extract_candidates(self, urls: Sequence[str]) -> List[TikTokItem]:
        async def extract_one(url: str) -> Optional[TikTokItem]:
            async with self.extract_semaphore:
                metadata_getter = getattr(self.discovery, "get_item_metadata", None)
                payload = metadata_getter(url) if callable(metadata_getter) else None
                if payload:
                    try:
                        return self.extractor.from_web_payload(
                            payload,
                            source_url=url,
                        )
                    except Exception as fallback_exc:
                        logger.warning(
                            "Browser metadata normalize failed for %s: %s",
                            url,
                            fallback_exc,
                        )
                try:
                    return await self.extractor.extract(url)
                except Exception as exc:
                    logger.warning("Skip candidate %s: %s", url, exc)
                    return None

        results = await asyncio.gather(*(extract_one(url) for url in urls))
        items: List[TikTokItem] = []
        seen = set()
        for item in results:
            if item is None or item.item_id in seen:
                continue
            seen.add(item.item_id)
            items.append(item)
        return items

    async def _refresh_selected(
        self,
        items: Sequence[TikTokItem],
        *,
        cutoff: Optional[int],
        terms: Sequence[str],
    ) -> List[TikTokItem]:
        async def refresh(item: TikTokItem) -> TikTokItem:
            if item.raw_metadata.get("_fallback_media_url") or item.raw_metadata.get(
                "_fallback_image_urls"
            ):
                return item
            async with self.extract_semaphore:
                try:
                    current = await self.extractor.extract(
                        item.webpage_url or item.source_url
                    )
                    if _eligible(current, cutoff=cutoff, terms=terms):
                        return current
                except Exception as exc:
                    logger.warning(
                        "Metric refresh failed for %s, keep previous snapshot: %s",
                        item.item_id,
                        exc,
                    )
                return item

        return list(await asyncio.gather(*(refresh(item) for item in items)))

    async def _download_selected(
        self,
        items: Sequence[TikTokItem],
        video_dir: Path,
    ) -> None:
        async def download_one(item: TikTokItem) -> None:
            existing = await self.database.get_downloaded_path(item.item_id)
            if existing:
                existing_path = Path(existing)
                is_audio_only = (
                    item.media_type == "video"
                    and existing_path.is_file()
                    and existing_path.suffix.lower() in _AUDIO_EXTENSIONS
                )
                if not is_audio_only:
                    item.downloaded_path = existing
                    item.download_status = "skipped"
                    return
            async with self.download_semaphore:
                stem = video_dir / f"{item.rank:03d}_{item.item_id}"
                try:
                    path = await self.extractor.download(item, stem)
                    item.downloaded_path = str(path)
                    item.download_status = "success"
                    await self.database.record_download(
                        item.item_id,
                        status="success",
                        file_path=str(path),
                    )
                except Exception as exc:
                    item.download_status = "failed"
                    item.download_error = f"{type(exc).__name__}: {exc}"
                    logger.warning(
                        "Download failed rank=%s item=%s url=%s error=%s",
                        item.rank,
                        item.item_id,
                        item.webpage_url or item.source_url,
                        item.download_error,
                    )
                    await self.database.record_download(
                        item.item_id,
                        status="failed",
                        error=item.download_error,
                    )

        await asyncio.gather(*(download_one(item) for item in items))

    @staticmethod
    def _write_outputs(
        topic_dir: Path,
        *,
        run_id: str,
        topic: str,
        region: str,
        language: str,
        days: int,
        requested_limit: int,
        candidate_count: int,
        eligible_count: int,
        items: Sequence[TikTokItem],
    ) -> None:
        fieldnames = [
            "rank",
            "topic",
            "matched_query",
            "item_id",
            "source_url",
            "description",
            "hashtags",
            "author_unique_id",
            "author_name",
            "create_time",
            "view_count",
            "like_count",
            "comment_count",
            "share_count",
            "duration",
            "downloaded_path",
            "download_status",
            "download_error",
        ]
        with (topic_dir / "ranking.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for item in items:
                row = item.to_dict()
                row["topic"] = topic
                row["hashtags"] = ",".join(item.hashtags)
                writer.writerow({key: row.get(key, "") for key in fieldnames})

        with (topic_dir / "ranking.jsonl").open("w", encoding="utf-8") as handle:
            for item in items:
                row = item.to_dict()
                row["topic"] = topic
                handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

        failed_items = [item for item in items if item.download_status == "failed"]
        failure_fieldnames = [
            "rank",
            "topic",
            "matched_query",
            "item_id",
            "source_url",
            "download_error",
            "description",
            "view_count",
            "like_count",
            "comment_count",
            "share_count",
        ]
        with (topic_dir / "failures.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=failure_fieldnames)
            writer.writeheader()
            for item in failed_items:
                row = item.to_dict()
                row["topic"] = topic
                writer.writerow({key: row.get(key, "") for key in failure_fieldnames})

        with (topic_dir / "failures.jsonl").open("w", encoding="utf-8") as handle:
            for item in failed_items:
                row = item.to_dict()
                row["topic"] = topic
                handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

        with (topic_dir / "download-failures.log").open("w", encoding="utf-8") as handle:
            for item in failed_items:
                handle.write(
                    (
                        f"rank={item.rank} item_id={item.item_id} "
                        f"url={item.webpage_url or item.source_url}\n"
                        f"error={item.download_error}\n\n"
                    )
                )

        manifest = {
            "run_id": run_id,
            "topic": topic,
            "region": region,
            "language": language,
            "days": days,
            "requested_limit": requested_limit,
            "candidate_count": candidate_count,
            "eligible_count": eligible_count,
            "selected_count": len(items),
            "success_count": sum(item.download_status == "success" for item in items),
            "failed_count": sum(item.download_status == "failed" for item in items),
            "skipped_count": sum(item.download_status == "skipped" for item in items),
            "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        (topic_dir / "run.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
