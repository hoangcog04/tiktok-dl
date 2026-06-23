from core.tiktok_extractor import TikTokExtractor


def test_normalize_yt_dlp_video():
    item = TikTokExtractor.normalize(
        {
            "id": "123",
            "title": "Sneaker review",
            "description": "Best sneaker",
            "timestamp": 1_800_000_000,
            "view_count": 500,
            "like_count": 50,
            "comment_count": 5,
            "repost_count": 2,
            "uploader_id": "creator",
            "uploader": "Creator",
            "tags": ["sneaker"],
            "duration": 12,
            "formats": [{"vcodec": "h264"}],
            "webpage_url": "https://www.tiktok.com/@creator/video/123",
        }
    )

    assert item.item_id == "123"
    assert item.media_type == "video"
    assert item.view_count == 500
    assert item.hashtags == ["sneaker"]


def test_normalize_slideshow():
    item = TikTokExtractor.normalize(
        {
            "id": "456",
            "title": "Leather shoes",
            "_slideshow_entries": [
                {"url": "https://cdn.test/1.jpg"},
                {"url": "https://cdn.test/2.jpg"},
            ],
        },
        source_url="https://www.tiktok.com/@creator/photo/456",
    )

    assert item.media_type == "photo"
    assert item.image_urls == [
        "https://cdn.test/1.jpg",
        "https://cdn.test/2.jpg",
    ]


def test_quality_selector():
    assert TikTokExtractor(video_quality="highest")._format_selector().startswith(
        "bestvideo"
    )
    assert "height<=720" in TikTokExtractor(
        video_quality="720p"
    )._format_selector()


def test_normalize_browser_payload():
    item = TikTokExtractor.from_web_payload(
        {
            "id": "789",
            "desc": "Giày da nam",
            "createTime": "1800000000",
            "author": {
                "id": "author-id",
                "uniqueId": "leather_shop",
                "nickname": "Leather Shop",
            },
            "stats": {
                "playCount": "1000",
                "diggCount": 100,
                "commentCount": 20,
                "shareCount": 5,
            },
            "video": {
                "duration": 15,
                "playAddr": "https://cdn.test/video.mp4",
            },
            "challenges": [{"title": "giayda"}],
        },
        source_url="https://www.tiktok.com/@leather_shop/video/789",
    )

    assert item.view_count == 1000
    assert item.author_unique_id == "leather_shop"
    assert item.hashtags == ["giayda"]
    assert item.raw_metadata["_fallback_media_url"].endswith("video.mp4")
