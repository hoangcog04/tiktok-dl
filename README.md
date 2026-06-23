# TikTok Topic Crawler

Discover TikTok videos by configurable topics, filter by time/relevance, rank by
view count, then download media with auditable CSV/JSONL metadata.

## Setup

```bash
python -m pip install -r requirements.txt
python -m playwright install chromium
copy config.example.yml config.yml
```

Capture a TikTok login session:

```bash
python run.py capture-cookies
```

Run topics from `config.yml`:

```bash
python run.py
```

Run an ad-hoc topic:

```bash
python run.py crawl-topic --topic "giày thể thao" --limit 50 --days 30 --region VN --language vi
```

CLI values override topic config, then global crawl config. `limit` accepts
1–1000. `days: 0` means all time.

## Output

```text
Downloaded/{topic}/{run_id}/
  ranking.csv
  ranking.jsonl
  run.json
  videos/
```

Ranking order: views, likes, comments, newest publish time, video ID.

## REST API

```bash
python run.py serve --host 127.0.0.1 --port 8000
```

`POST /api/v1/crawl-topic`

```json
{
  "topic": "giày da",
  "queries": ["giày tây"],
  "hashtags": ["giayda"],
  "limit": 100,
  "days": 30,
  "region": "VN",
  "language": "vi"
}
```

TikTok search results are personalized and region-dependent. Ranking represents
the candidate set collected during that run, not every video on TikTok.
