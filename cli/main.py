from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path
from typing import Any, List, Optional, Sequence

from cli.progress_display import ProgressDisplay
from config import ConfigLoader
from core import (
    TikTokExtractor,
    TikTokSearchDiscovery,
    TopicCrawler,
    TopicCrawlResult,
    TopicSpec,
)
from storage import TopicDatabase
from utils.logger import set_console_log_level, setup_logger

logger = setup_logger("CLI")
display = ProgressDisplay()


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _build_topics(args: argparse.Namespace, config: ConfigLoader) -> List[TopicSpec]:
    cli_topics = list(getattr(args, "topic", None) or [])
    if cli_topics:
        queries = list(getattr(args, "query", None) or [])
        hashtags = list(getattr(args, "hashtag", None) or [])
        return [
            TopicSpec(name=name, queries=queries, hashtags=hashtags)
            for name in cli_topics
        ]
    return config.get_topics()


async def run_topic_crawls(
    config: ConfigLoader,
    topics: Sequence[TopicSpec],
    *,
    limit: Optional[int] = None,
    days: Optional[int] = None,
    candidate_limit: Optional[int] = None,
    region: Optional[str] = None,
    language: Optional[str] = None,
) -> List[TopicCrawlResult]:
    if not topics:
        raise ValueError("At least one topic is required")

    database = TopicDatabase(
        db_path=str(config.get("database_path") or "tiktok_downloader.db")
    )
    await database.initialize()
    browser_cfg = config.get("browser_fallback") or {}
    if not isinstance(browser_cfg, dict):
        browser_cfg = {}
    cookie_file = config.get_cookie_file()
    extractor = TikTokExtractor(
        cookie_file=cookie_file,
        proxy=str(config.get("proxy") or ""),
        video_quality=str(config.get("video_quality") or "highest"),
        retry_times=int(config.get("retry_times") or 3),
    )
    discovery = TikTokSearchDiscovery(
        cookie_file=cookie_file,
        proxy=str(config.get("proxy") or ""),
        headless=_as_bool(browser_cfg.get("headless"), False),
        max_scrolls=int(browser_cfg.get("max_scrolls") or 120),
        idle_rounds=int(browser_cfg.get("idle_rounds") or 10),
        wait_timeout_seconds=int(browser_cfg.get("wait_timeout_seconds") or 120),
    )
    crawler = TopicCrawler(
        output_path=str(config.get("path") or "./Downloaded/"),
        database=database,
        extractor=extractor,
        discovery=discovery,
        thread=int(config.get("thread") or 5),
    )

    results: List[TopicCrawlResult] = []
    try:
        for topic in topics:
            options = config.resolve_topic_options(
                topic,
                limit=limit,
                days=days,
                candidate_limit=candidate_limit,
                region=region,
                language=language,
            )
            display.print_info(
                f"Crawl '{topic.name}': top {options['limit']}, "
                f"{options['days']} day(s), {options['region']}/{options['language']}"
            )
            result = await crawler.crawl(topic, **options)
            results.append(result)
            display.print_success(
                f"{topic.name}: selected={result.selected_count}, "
                f"downloaded={result.success}, failed={result.failed}, "
                f"output={result.output_dir}"
            )
    finally:
        await database.close()
    return results


async def main_async(args: argparse.Namespace) -> int:
    config_path = str(args.config or "config.yml")
    config = ConfigLoader(config_path if Path(config_path).exists() else None)
    if args.path:
        config.update(path=args.path)
    if args.thread is not None:
        config.update(thread=args.thread)
    if args.proxy is not None:
        config.update(proxy=args.proxy)
    if args.cookie_file is not None:
        config.update(cookie_file=args.cookie_file)

    if args.command == "serve":
        from server.app import run_server

        await run_server(config, host=args.host, port=args.port)
        return 0

    if args.command == "capture-cookies":
        from tools.cookie_fetcher import capture_tiktok_cookies

        await capture_tiktok_cookies(
            output_path=config.get_cookie_file(),
            headless=args.headless,
        )
        display.print_success(f"Cookies saved: {config.get_cookie_file()}")
        return 0

    topics = _build_topics(args, config)
    if not topics:
        display.print_error("No topics configured. Use --topic or config.yml.")
        return 2
    if not config.validate(require_topics=False):
        display.print_error("Invalid configuration")
        return 2

    try:
        results = await run_topic_crawls(
            config,
            topics,
            limit=getattr(args, "limit", None),
            days=getattr(args, "days", None),
            candidate_limit=getattr(args, "candidate_limit", None),
            region=getattr(args, "region", None),
            language=getattr(args, "language", None),
        )
    except Exception as exc:
        display.print_error(f"Crawl failed: {exc}")
        logger.exception("Topic crawl failed")
        return 1
    return 0 if all(result.failed == 0 for result in results) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="TikTok Topic Crawler - discover, rank and download videos by topic"
    )
    parser.add_argument("-c", "--config", help="Config path (default: config.yml)")
    parser.add_argument("-p", "--path", help="Output directory")
    parser.add_argument("-t", "--thread", type=int, help="Concurrent workers")
    parser.add_argument("--proxy", help="HTTP/SOCKS proxy")
    parser.add_argument("--cookie-file", help="Netscape cookie file")
    parser.add_argument("-v", "--verbose", action="store_true")

    subparsers = parser.add_subparsers(dest="command")
    crawl = subparsers.add_parser("crawl-topic", help="Crawl and rank TikTok videos")
    crawl.add_argument("--topic", action="append", help="Repeat for multiple topics")
    crawl.add_argument("--query", action="append", help="Additional search query")
    crawl.add_argument("--hashtag", action="append", help="Additional hashtag")
    crawl.add_argument("--limit", type=int, help="Ranked videos, 1-1000")
    crawl.add_argument("--days", type=int, help="Age window; 0 means all time")
    crawl.add_argument("--candidate-limit", type=int, help="Unique search candidates")
    crawl.add_argument("--region", help="Market code, e.g. VN")
    crawl.add_argument("--language", help="Language code, e.g. vi")

    capture = subparsers.add_parser(
        "capture-cookies", help="Export TikTok login cookies"
    )
    capture.add_argument("--headless", action="store_true")

    serve = subparsers.add_parser("serve", help="Run REST API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    try:
        from __init__ import __version__
    except ImportError:
        __version__ = "1.0.0"
    parser.add_argument("--version", action="version", version=__version__)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    set_console_log_level(logging.INFO if args.verbose else logging.ERROR)
    try:
        code = asyncio.run(main_async(args))
    except KeyboardInterrupt:
        code = 130
    except Exception as exc:
        display.print_error(f"Fatal error: {exc}")
        logger.exception("Fatal error")
        code = 1
    raise SystemExit(code)


if __name__ == "__main__":
    main()
