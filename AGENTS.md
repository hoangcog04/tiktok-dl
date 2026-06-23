# tiktok-topic-crawler

Python 3.10+ TikTok topic discovery, ranking, download and export tool.

## Runtime

- `cli/main.py`: CLI orchestration and REST-shared `run_topic_crawls`.
- `core/tiktok_discovery.py`: Playwright TikTok Search discovery.
- `core/tiktok_extractor.py`: yt-dlp metadata/download plus browser-payload fallback.
- `core/topic_crawler.py`: relevance filtering, ranking and output.
- `storage/topic_database.py`: crawl runs, candidates, matches and download state.

## Rules

- Prefix shell commands with `rtk`.
- Keep network I/O async; wrap blocking yt-dlp calls with `asyncio.to_thread`.
- Never log cookies or credentials.
- Mock TikTok network calls in tests.
- Run `python -m pytest -q` and `python -m ruff check .`.
