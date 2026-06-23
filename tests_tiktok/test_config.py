from pathlib import Path

import pytest

from config import ConfigLoader
from core.tiktok_models import TopicSpec


def test_topic_limit_precedence(tmp_path: Path):
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        """
path: ./out
crawl:
  limit: 100
  days: 30
  candidate_limit: 500
topics:
  - name: shoes
    limit: 50
""",
        encoding="utf-8",
    )
    config = ConfigLoader(str(config_path))
    topic = config.get_topics()[0]

    assert config.resolve_topic_options(topic)["limit"] == 50
    assert config.resolve_topic_options(topic, limit=20)["limit"] == 20


def test_candidate_limit_is_never_below_limit():
    config = ConfigLoader(None)
    topic = TopicSpec("shoes", limit=700)

    options = config.resolve_topic_options(topic, candidate_limit=100)

    assert options["candidate_limit"] == 700


@pytest.mark.parametrize("limit", [0, 1001])
def test_limit_validation(limit: int):
    config = ConfigLoader(None)
    with pytest.raises(ValueError, match="limit"):
        config.resolve_topic_options(TopicSpec("shoes"), limit=limit)


def test_cookie_file_is_relative_to_config(tmp_path: Path):
    config_path = tmp_path / "settings" / "config.yml"
    config_path.parent.mkdir()
    config_path.write_text("cookie_file: auth/cookies.txt\n", encoding="utf-8")

    config = ConfigLoader(str(config_path))

    assert config.get_cookie_file() == str(
        (config_path.parent / "auth" / "cookies.txt").resolve()
    )

