from datetime import datetime, timezone
from pathlib import Path

from core.tiktok_extractor import TikTokExtractor
from core.tiktok_models import TikTokItem, TopicSpec
from core.topic_crawler import TopicCrawler
from storage.topic_database import TopicDatabase


class FakeDiscovery:
    async def discover(self, query, *, candidate_limit, region, language):
        return [
            "https://www.tiktok.com/@creator/video/1",
            "https://www.tiktok.com/@creator/video/2",
            "https://www.tiktok.com/@creator/video/1",
        ][:candidate_limit]


class FakeExtractor:
    async def extract(self, url):
        item_id = url.rstrip("/").rsplit("/", 1)[-1]
        return TikTokItem(
            item_id=item_id,
            source_url=url,
            webpage_url=url,
            media_type="video",
            title=f"Sneaker {item_id}",
            description="Review giày thể thao",
            author_unique_id="creator",
            author_name="Creator",
            create_time=int(datetime.now(timezone.utc).timestamp()),
            view_count=200 if item_id == "2" else 100,
            like_count=10,
            hashtags=["giaythethao"],
        )

    async def download(self, item, output_stem):
        path = Path(str(output_stem) + ".mp4")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"video")
        return path


class BrowserDiscovery:
    async def discover(self, query, *, candidate_limit, region, language):
        return ["https://www.tiktok.com/@creator/video/9"]

    def get_item_metadata(self, url):
        return {
            "id": "9",
            "desc": "Sneaker giày thể thao",
            "createTime": int(datetime.now(timezone.utc).timestamp()),
            "author": {"uniqueId": "creator", "nickname": "Creator"},
            "stats": {"playCount": 900},
            "video": {"playAddr": "https://cdn.test/9.mp4"},
        }


class BrowserPayloadExtractor:
    from_web_payload = staticmethod(TikTokExtractor.from_web_payload)

    async def extract(self, url):
        raise AssertionError("yt-dlp should not run when browser metadata exists")

    async def download(self, item, output_stem):
        path = Path(str(output_stem) + ".mp4")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"video")
        return path


async def test_end_to_end_topic_crawl(tmp_path: Path):
    database = TopicDatabase(str(tmp_path / "crawler.db"))
    await database.initialize()
    crawler = TopicCrawler(
        output_path=str(tmp_path / "out"),
        database=database,
        extractor=FakeExtractor(),
        discovery=FakeDiscovery(),
        thread=2,
    )

    result = await crawler.crawl(
        TopicSpec("giày thể thao"),
        limit=2,
        days=30,
        candidate_limit=10,
        region="VN",
        language="vi",
    )

    assert result.status == "success"
    assert [item.item_id for item in result.items] == ["2", "1"]
    assert result.success == 2
    output = Path(result.output_dir)
    assert (output / "ranking.csv").exists()
    assert (output / "ranking.jsonl").exists()
    assert (output / "run.json").exists()
    await database.close()


async def test_browser_payload_avoids_blocked_api(tmp_path: Path):
    database = TopicDatabase(str(tmp_path / "browser.db"))
    await database.initialize()
    crawler = TopicCrawler(
        output_path=str(tmp_path / "out"),
        database=database,
        extractor=BrowserPayloadExtractor(),
        discovery=BrowserDiscovery(),
        thread=1,
    )

    result = await crawler.crawl(
        TopicSpec("giày thể thao"),
        limit=1,
        days=30,
        candidate_limit=1,
        region="VN",
        language="vi",
    )

    assert result.success == 1
    assert result.items[0].view_count == 900
    await database.close()
