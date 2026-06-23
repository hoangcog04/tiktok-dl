from core.tiktok_models import TikTokItem
from core.topic_crawler import _eligible, rank_items


def _item(item_id: str, views: int, likes: int = 0, comments: int = 0):
    return TikTokItem(
        item_id=item_id,
        source_url=f"https://www.tiktok.com/@x/video/{item_id}",
        webpage_url=f"https://www.tiktok.com/@x/video/{item_id}",
        media_type="video",
        description="Giày thể thao sneaker",
        view_count=views,
        like_count=likes,
        comment_count=comments,
        create_time=1_900_000_000,
        hashtags=["giaythethao"],
    )


def test_ranking_is_deterministic():
    ranked = rank_items(
        [
            _item("3", 100, likes=5),
            _item("2", 100, likes=8),
            _item("1", 200),
        ]
    )

    assert [item.item_id for item in ranked] == ["1", "2", "3"]
    assert [item.rank for item in ranked] == [1, 2, 3]


def test_eligibility_requires_view_time_and_topic():
    item = _item("1", 100)

    assert _eligible(item, cutoff=1_800_000_000, terms=["giày thể thao"])
    assert item.matched_query == "giày thể thao"
    assert not _eligible(item, cutoff=2_000_000_000, terms=["giày thể thao"])
    assert not _eligible(item, cutoff=None, terms=["đồng hồ"])


def test_missing_view_count_is_rejected():
    item = _item("1", 100)
    item.view_count = None

    assert not _eligible(item, cutoff=None, terms=["sneaker"])

