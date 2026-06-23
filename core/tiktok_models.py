from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class TopicSpec:
    name: str
    queries: List[str] = field(default_factory=list)
    hashtags: List[str] = field(default_factory=list)
    limit: Optional[int] = None

    def search_terms(self) -> List[str]:
        values = [self.name, *self.queries, *self.hashtags]
        result: List[str] = []
        seen = set()
        for value in values:
            term = str(value or "").strip().lstrip("#")
            key = term.casefold()
            if term and key not in seen:
                seen.add(key)
                result.append(term)
        return result


@dataclass
class TikTokItem:
    item_id: str
    source_url: str
    media_type: str
    title: str = ""
    description: str = ""
    author_id: str = ""
    author_unique_id: str = ""
    author_name: str = ""
    create_time: Optional[int] = None
    view_count: Optional[int] = None
    like_count: int = 0
    comment_count: int = 0
    share_count: int = 0
    duration: Optional[float] = None
    hashtags: List[str] = field(default_factory=list)
    image_urls: List[str] = field(default_factory=list)
    thumbnail: str = ""
    webpage_url: str = ""
    http_headers: Dict[str, str] = field(default_factory=dict)
    raw_metadata: Dict[str, Any] = field(default_factory=dict)
    matched_query: str = ""
    rank: Optional[int] = None
    downloaded_path: str = ""
    download_status: str = "pending"
    download_error: str = ""

    def to_dict(self, *, include_raw: bool = False) -> Dict[str, Any]:
        data = asdict(self)
        if not include_raw:
            data.pop("raw_metadata", None)
        return data


@dataclass
class TopicCrawlResult:
    run_id: str
    topic: str
    status: str
    candidate_count: int
    eligible_count: int
    selected_count: int
    success: int
    failed: int
    skipped: int
    output_dir: str
    items: List[TikTokItem] = field(default_factory=list)

    @property
    def total(self) -> int:
        return self.selected_count
