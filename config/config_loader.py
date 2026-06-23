from __future__ import annotations

import logging
import os
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from core.tiktok_models import TopicSpec

from .default_config import DEFAULT_CONFIG

logger = logging.getLogger("ConfigLoader")


class ConfigLoader:
    def __init__(self, config_path: Optional[str] = None):
        self.config_path = config_path
        self.config = self._load_config()

    def _load_config(self) -> Dict[str, Any]:
        config = deepcopy(DEFAULT_CONFIG)
        if self.config_path and Path(self.config_path).exists():
            with open(self.config_path, "r", encoding="utf-8") as handle:
                loaded = yaml.safe_load(handle) or {}
            if not isinstance(loaded, dict):
                raise ValueError("Config root must be a YAML object")
            config = self._merge_config(config, loaded)
        return self._merge_config(config, self._load_env_config())

    def _merge_config(self, base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
        result = deepcopy(base)
        for key, value in override.items():
            if isinstance(result.get(key), dict) and isinstance(value, dict):
                result[key] = self._merge_config(result[key], value)
            else:
                result[key] = deepcopy(value)
        return result

    def _load_env_config(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        mappings = {
            "TIKTOK_PATH": "path",
            "TIKTOK_PROXY": "proxy",
            "TIKTOK_COOKIE_FILE": "cookie_file",
            "TIKTOK_DATABASE_PATH": "database_path",
        }
        for env_name, config_key in mappings.items():
            value = os.getenv(env_name)
            if value:
                result[config_key] = value
        if os.getenv("TIKTOK_THREAD"):
            try:
                result["thread"] = int(os.environ["TIKTOK_THREAD"])
            except ValueError:
                logger.warning("Invalid TIKTOK_THREAD; ignoring")
        return result

    def get(self, key: str, default: Any = None) -> Any:
        return self.config.get(key, default)

    def update(self, **kwargs: Any) -> None:
        for key, value in kwargs.items():
            if isinstance(self.config.get(key), dict) and isinstance(value, dict):
                self.config[key].update(value)
            else:
                self.config[key] = value

    def get_crawl_config(self) -> Dict[str, Any]:
        raw = self.config.get("crawl") or {}
        return dict(raw) if isinstance(raw, dict) else {}

    def get_cookie_file(self) -> str:
        value = Path(str(self.config.get("cookie_file") or "config/tiktok.cookies.txt"))
        if value.is_absolute():
            return str(value)
        base = (
            Path(self.config_path).resolve().parent
            if self.config_path
            else Path.cwd().resolve()
        )
        return str((base / value).resolve())

    def get_topics(self) -> List[TopicSpec]:
        raw_topics = self.config.get("topics") or []
        if not isinstance(raw_topics, list):
            raise ValueError("topics must be a list")
        topics: List[TopicSpec] = []
        for raw in raw_topics:
            if isinstance(raw, str):
                topics.append(TopicSpec(name=raw))
                continue
            if not isinstance(raw, dict):
                raise ValueError("Each topic must be a string or object")
            name = str(raw.get("name") or "").strip()
            if not name:
                raise ValueError("Each topic requires a non-empty name")
            topics.append(
                TopicSpec(
                    name=name,
                    queries=self._string_list(raw.get("queries")),
                    hashtags=self._string_list(raw.get("hashtags")),
                    limit=self._optional_int(raw.get("limit"), field=f"{name}.limit"),
                )
            )
        return topics

    @staticmethod
    def _string_list(value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if not isinstance(value, list):
            raise ValueError("queries/hashtags must be strings or lists")
        return [str(item).strip() for item in value if str(item or "").strip()]

    @staticmethod
    def _optional_int(value: Any, *, field: str) -> Optional[int]:
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field} must be an integer") from exc

    def resolve_topic_options(
        self,
        topic: TopicSpec,
        *,
        limit: Optional[int] = None,
        days: Optional[int] = None,
        candidate_limit: Optional[int] = None,
        region: Optional[str] = None,
        language: Optional[str] = None,
    ) -> Dict[str, Any]:
        crawl = self.get_crawl_config()
        resolved_limit = (
            limit
            if limit is not None
            else topic.limit
            if topic.limit is not None
            else int(crawl.get("limit", 100))
        )
        resolved_days = days if days is not None else int(crawl.get("days", 30))
        configured_candidates = (
            candidate_limit
            if candidate_limit is not None
            else crawl.get("candidate_limit")
        )
        resolved_candidates = (
            int(configured_candidates)
            if configured_candidates is not None
            else max(resolved_limit * 10, 500)
        )
        resolved_candidates = max(resolved_candidates, resolved_limit)
        options = {
            "limit": int(resolved_limit),
            "days": int(resolved_days),
            "candidate_limit": int(resolved_candidates),
            "region": str(region or crawl.get("region") or "VN").upper(),
            "language": str(language or crawl.get("language") or "vi").lower(),
        }
        self._validate_options(options)
        return options

    @staticmethod
    def _validate_options(options: Dict[str, Any]) -> None:
        if not 1 <= options["limit"] <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        if not 0 <= options["days"] <= 365:
            raise ValueError("days must be between 0 and 365")
        if options["candidate_limit"] < options["limit"]:
            raise ValueError("candidate_limit must be >= limit")
        if not options["region"] or not options["language"]:
            raise ValueError("region and language are required")

    def validate(self, *, require_topics: bool = True) -> bool:
        if not str(self.config.get("path") or "").strip():
            return False
        try:
            thread = int(self.config.get("thread", 5))
            if thread < 1:
                raise ValueError
            self.config["thread"] = thread
            if require_topics and not self.get_topics():
                return False
            for topic in self.get_topics():
                self.resolve_topic_options(topic)
        except (TypeError, ValueError) as exc:
            logger.warning("Invalid config: %s", exc)
            return False
        return True

    _PERSISTED_KEYS = (
        "path",
        "database_path",
        "cookie_file",
        "proxy",
        "thread",
        "retry_times",
        "video_quality",
        "crawl",
        "topics",
        "browser_fallback",
        "server",
    )

    def save(self) -> bool:
        if not self.config_path:
            return False
        target = Path(self.config_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        data = {
            key: deepcopy(self.config[key])
            for key in self._PERSISTED_KEYS
            if key in self.config
        }
        with target.open("w", encoding="utf-8") as handle:
            yaml.safe_dump(data, handle, allow_unicode=True, sort_keys=False)
        if os.name != "nt":
            os.chmod(target, 0o600)
        return True
