from __future__ import annotations

import asyncio
import glob
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import aiofiles
import aiohttp

from core.tiktok_models import TikTokItem
from utils.logger import setup_logger

logger = setup_logger("TikTokExtractor")


_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/139.0.0.0 Safari/537.36"
)


def _as_int(value: Any, default: Optional[int] = 0) -> Optional[int]:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _first_url_from_value(value: Any) -> str:
    if isinstance(value, str) and value:
        return value
    if isinstance(value, dict):
        urls = value.get("urlList") or value.get("url_list") or value.get("urls")
        if isinstance(urls, list) and urls:
            return str(urls[0])
        for key in ("url", "uri", "src"):
            if isinstance(value.get(key), str) and value.get(key):
                return str(value[key])
    return ""


def _urls_from_value(value: Any) -> List[str]:
    urls: List[str] = []
    if isinstance(value, str) and value:
        urls.append(value)
    elif isinstance(value, dict):
        raw_urls = value.get("urlList") or value.get("url_list") or value.get("urls")
        if isinstance(raw_urls, list):
            urls.extend(str(url) for url in raw_urls if str(url or "").strip())
        for key in ("url", "uri", "src"):
            if isinstance(value.get(key), str) and value.get(key):
                urls.append(str(value[key]))
    return list(dict.fromkeys(urls))


def _load_cookie_header(cookie_file: str) -> str:
    if not str(cookie_file or "").strip():
        return ""
    path = Path(str(cookie_file)).expanduser()
    if not path.is_file():
        return ""
    pairs: List[str] = []
    seen = set()
    for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") and not line.startswith("#HttpOnly_"):
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_") :]
        parts = line.split("\t")
        if len(parts) != 7:
            continue
        _domain, _include_subdomains, _path, _secure, _expires, name, value = parts
        name = name.strip()
        if not name or name in seen:
            continue
        seen.add(name)
        pairs.append(f"{name}={value}")
    return "; ".join(pairs)


def _merge_urls(*groups: Iterable[str]) -> List[str]:
    merged: List[str] = []
    for group in groups:
        for url in group:
            value = str(url or "").strip()
            if value and value not in merged:
                merged.append(value)
    return merged


class TikTokExtractor:
    """Thin async wrapper around yt-dlp's maintained TikTok extractor."""

    def __init__(
        self,
        *,
        cookie_file: str = "",
        proxy: str = "",
        video_quality: str = "highest",
        retry_times: int = 3,
    ):
        self.cookie_file = str(cookie_file or "").strip()
        self.proxy = str(proxy or "").strip()
        self.video_quality = str(video_quality or "highest").strip().lower()
        self.retry_times = max(0, int(retry_times))

    @staticmethod
    def _youtube_dl():
        try:
            from yt_dlp import YoutubeDL
        except ImportError as exc:
            raise RuntimeError(
                "yt-dlp is required. Install dependencies with: "
                "python -m pip install -r requirements.txt"
            ) from exc
        return YoutubeDL

    def _base_options(self) -> Dict[str, Any]:
        options: Dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "ignoreconfig": True,
            "socket_timeout": 30,
            "retries": self.retry_times,
            "fragment_retries": self.retry_times,
            "http_headers": {
                "User-Agent": _BROWSER_UA,
                "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
                "Referer": "https://www.tiktok.com/",
            },
        }
        try:
            import imageio_ffmpeg

            options["ffmpeg_location"] = imageio_ffmpeg.get_ffmpeg_exe()
        except ImportError:
            pass
        if self.cookie_file:
            cookie_path = Path(self.cookie_file).expanduser()
            if cookie_path.exists():
                options["cookiefile"] = str(cookie_path)
        if self.proxy:
            options["proxy"] = self.proxy
        return options

    async def extract(self, url: str) -> TikTokItem:
        return await asyncio.to_thread(self._extract_sync, url)

    @staticmethod
    def from_web_payload(payload: Dict[str, Any], *, source_url: str) -> TikTokItem:
        item_id = str(
            payload.get("id") or payload.get("itemId") or payload.get("aweme_id") or ""
        )
        if not item_id:
            raise ValueError("TikTok web payload is missing item id")
        author = payload.get("author") or payload.get("authorInfo") or {}
        if not isinstance(author, dict):
            author = {"uniqueId": str(author or "")}
        stats = payload.get("stats") or payload.get("statsV2") or {}
        if not isinstance(stats, dict):
            stats = {}
        video = payload.get("video") or {}
        if not isinstance(video, dict):
            video = {}
        image_post = payload.get("imagePost") or payload.get("image_post") or {}
        if not isinstance(image_post, dict):
            image_post = {}

        image_urls: List[str] = []
        for image in image_post.get("images") or []:
            if not isinstance(image, dict):
                continue
            source = image.get("imageURL") or image.get("imageUrl") or image
            urls = source.get("urlList") or source.get("url_list") or [] if isinstance(source, dict) else []
            if isinstance(urls, list) and urls:
                image_urls.append(str(urls[0]))

        media_urls = _merge_urls(
            _urls_from_value(video.get("playAddr")),
            _urls_from_value(video.get("play_addr")),
            _urls_from_value(video.get("downloadAddr")),
            _urls_from_value(video.get("download_addr")),
            _urls_from_value(video.get("playApi")),
            _urls_from_value(video.get("play_api")),
        )
        for bit_rate in video.get("bitRate") or video.get("bit_rate") or []:
            if not isinstance(bit_rate, dict):
                continue
            media_urls = _merge_urls(
                media_urls,
                _urls_from_value(bit_rate.get("playAddr")),
                _urls_from_value(bit_rate.get("play_addr")),
            )
        play_url = media_urls[0] if media_urls else ""
        description = str(payload.get("desc") or payload.get("description") or "")
        challenges = payload.get("challenges") or payload.get("textExtra") or []
        hashtags: List[str] = []
        for challenge in challenges:
            if isinstance(challenge, dict):
                value = (
                    challenge.get("title")
                    or challenge.get("hashtagName")
                    or challenge.get("hashtag_name")
                )
                if value:
                    hashtags.append(str(value).lstrip("#"))

        raw = dict(payload)
        raw["_fallback_media_url"] = play_url
        raw["_fallback_media_urls"] = media_urls
        raw["_fallback_image_urls"] = image_urls
        return TikTokItem(
            item_id=item_id,
            source_url=source_url,
            webpage_url=source_url,
            media_type="photo" if image_urls else "video",
            title=description or item_id,
            description=description,
            author_id=str(author.get("id") or author.get("uid") or ""),
            author_unique_id=str(
                author.get("uniqueId") or author.get("unique_id") or ""
            ),
            author_name=str(
                author.get("nickname")
                or author.get("displayName")
                or author.get("uniqueId")
                or "unknown"
            ),
            create_time=_as_int(
                payload.get("createTime") or payload.get("create_time"),
                None,
            ),
            view_count=_as_int(
                stats.get("playCount")
                or stats.get("play_count")
                or stats.get("viewCount"),
                None,
            ),
            like_count=_as_int(
                stats.get("diggCount") or stats.get("likeCount"), 0
            )
            or 0,
            comment_count=_as_int(stats.get("commentCount"), 0) or 0,
            share_count=_as_int(stats.get("shareCount"), 0) or 0,
            duration=float(video["duration"]) if video.get("duration") else None,
            hashtags=hashtags,
            image_urls=image_urls,
            thumbnail=_first_url_from_value(video.get("cover"))
            or _first_url_from_value(video.get("originCover")),
            raw_metadata=raw,
        )

    def _extract_sync(self, url: str) -> TikTokItem:
        YoutubeDL = self._youtube_dl()
        with YoutubeDL(self._base_options()) as ydl:
            info = ydl.extract_info(url, download=False)
        if not isinstance(info, dict):
            raise RuntimeError(f"yt-dlp returned no metadata for {url}")
        if info.get("_type") in {"playlist", "multi_video"}:
            entries = [entry for entry in info.get("entries") or [] if isinstance(entry, dict)]
            if not entries:
                raise RuntimeError(f"yt-dlp returned an empty result for {url}")
            if not info.get("id"):
                match = re.search(r"/(?:video|photo)/(\d+)", url)
                info["id"] = match.group(1) if match else entries[0].get("id")
            info["_slideshow_entries"] = entries
        return self.normalize(info, source_url=url)

    @staticmethod
    def normalize(info: Dict[str, Any], *, source_url: str = "") -> TikTokItem:
        item_id = str(info.get("id") or "").strip()
        if not item_id:
            raise ValueError("TikTok metadata is missing video id")

        tags = info.get("tags") or []
        if not isinstance(tags, list):
            tags = []
        hashtags = [str(tag).lstrip("#") for tag in tags if str(tag or "").strip()]

        slideshow_entries = info.get("_slideshow_entries") or []
        image_urls = [
            str(entry.get("url") or entry.get("thumbnail") or "")
            for entry in slideshow_entries
            if isinstance(entry, dict)
            and (entry.get("url") or entry.get("thumbnail"))
        ]
        formats = info.get("formats") or []
        has_video = any(
            isinstance(fmt, dict) and fmt.get("vcodec") not in (None, "none")
            for fmt in formats
        )
        media_type = "photo" if image_urls else (
            "video" if has_video or info.get("duration") else "photo"
        )
        description = str(info.get("description") or info.get("title") or "")
        title = str(info.get("title") or description or item_id)
        webpage_url = str(info.get("webpage_url") or source_url)

        return TikTokItem(
            item_id=item_id,
            source_url=source_url or webpage_url,
            webpage_url=webpage_url,
            media_type=media_type,
            title=title,
            description=description,
            author_id=str(info.get("channel_id") or info.get("uploader_id") or ""),
            author_unique_id=str(info.get("uploader_id") or info.get("channel") or ""),
            author_name=str(info.get("uploader") or info.get("channel") or "unknown"),
            create_time=_as_int(info.get("timestamp"), None),
            view_count=_as_int(info.get("view_count"), None),
            like_count=_as_int(info.get("like_count"), 0) or 0,
            comment_count=_as_int(info.get("comment_count"), 0) or 0,
            share_count=_as_int(info.get("repost_count"), 0) or 0,
            duration=float(info["duration"]) if info.get("duration") is not None else None,
            hashtags=hashtags,
            image_urls=image_urls,
            thumbnail=str(info.get("thumbnail") or ""),
            http_headers={
                str(key): str(value)
                for key, value in (info.get("http_headers") or {}).items()
                if key and value is not None
            },
            raw_metadata=info,
        )

    async def download(self, item: TikTokItem, output_stem: Path) -> Path:
        has_browser_media = bool(
            item.raw_metadata.get("_fallback_media_url")
            or item.raw_metadata.get("_fallback_media_urls")
            or item.raw_metadata.get("_fallback_image_urls")
        )
        if has_browser_media:
            try:
                return await self._download_direct(item, output_stem)
            except Exception as direct_error:
                logger.warning(
                    "Browser media URL failed for %s, trying yt-dlp: %s",
                    item.item_id,
                    direct_error,
                )
                try:
                    return await asyncio.to_thread(
                        self._download_sync,
                        item,
                        output_stem,
                    )
                except Exception as ytdlp_error:
                    raise RuntimeError(
                        f"direct fallback failed: {direct_error}; "
                        f"yt-dlp failed: {ytdlp_error}"
                    ) from ytdlp_error
        try:
            return await asyncio.to_thread(self._download_sync, item, output_stem)
        except Exception as primary_error:
            logger.warning(
                "yt-dlp download failed for %s, trying browser payload URL: %s",
                item.item_id,
                primary_error,
            )
            try:
                return await self._download_direct(item, output_stem)
            except Exception as fallback_error:
                raise RuntimeError(
                    f"yt-dlp failed: {primary_error}; direct fallback failed: "
                    f"{fallback_error}"
                ) from fallback_error

    async def _download_direct(self, item: TikTokItem, output_stem: Path) -> Path:
        headers = {
            "User-Agent": _BROWSER_UA,
            "Accept": "*/*",
            "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
            "Origin": "https://www.tiktok.com",
            "Referer": item.webpage_url or "https://www.tiktok.com/",
            **item.http_headers,
        }
        cookie_header = _load_cookie_header(self.cookie_file)
        if cookie_header:
            headers["Cookie"] = cookie_header
        timeout = aiohttp.ClientTimeout(total=300)
        async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
            if item.media_type == "photo":
                urls = item.image_urls or item.raw_metadata.get("_fallback_image_urls") or []
                if not urls:
                    raise RuntimeError("browser payload contains no slideshow image URLs")
                output_stem.mkdir(parents=True, exist_ok=True)
                saved = 0
                for index, url in enumerate(urls, 1):
                    path = output_stem / f"{index:03d}.jpg"
                    ok, _error = await self._download_direct_url(session, str(url), path)
                    if ok:
                        saved += 1
                if not saved:
                    raise RuntimeError("all slideshow image downloads failed")
                return output_stem

            urls = _merge_urls(
                item.raw_metadata.get("_fallback_media_urls") or [],
                [str(item.raw_metadata.get("_fallback_media_url") or "")],
            )
            if not urls:
                raise RuntimeError("browser payload contains no media URL")
            path = output_stem.with_suffix(".mp4")
            errors: List[str] = []
            for url in urls:
                ok, error = await self._download_direct_url(session, url, path)
                if ok:
                    return path
                if error:
                    errors.append(error)
            detail = "; ".join(errors[-3:]) if errors else "all URLs failed"
            raise RuntimeError(f"direct media request failed: {detail}")

    async def _download_direct_url(
        self,
        session: aiohttp.ClientSession,
        url: str,
        path: Path,
    ) -> tuple[bool, str]:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        try:
            async with session.get(url, proxy=self.proxy or None) as response:
                if response.status != 200:
                    return False, f"HTTP {response.status}"
                async with aiofiles.open(tmp, "wb") as handle:
                    async for chunk in response.content.iter_chunked(64 * 1024):
                        await handle.write(chunk)
            tmp.replace(path)
            if path.exists() and path.stat().st_size > 0:
                return True, ""
            return False, "empty file"
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"
        finally:
            if tmp.exists():
                tmp.unlink()

    def _download_sync(self, item: TikTokItem, output_stem: Path) -> Path:
        output_stem.parent.mkdir(parents=True, exist_ok=True)
        options = self._base_options()
        if item.media_type == "photo":
            output_dir = output_stem
            output_dir.mkdir(parents=True, exist_ok=True)
            options.update(
                {
                    "noplaylist": False,
                    "outtmpl": str(output_dir / "%(playlist_index)03d.%(ext)s"),
                    "overwrites": False,
                    "continuedl": True,
                }
            )
            YoutubeDL = self._youtube_dl()
            with YoutubeDL(options) as ydl:
                ydl.extract_info(item.webpage_url or item.source_url, download=True)
            files = [
                path
                for path in output_dir.iterdir()
                if path.is_file() and not path.name.endswith((".part", ".ytdl", ".tmp"))
            ]
            if not files:
                raise RuntimeError(f"yt-dlp produced no slideshow files for {item.item_id}")
            return output_dir

        options.update(
            {
                "outtmpl": str(output_stem) + ".%(ext)s",
                "format": self._format_selector(),
                "merge_output_format": "mp4",
                "overwrites": False,
                "continuedl": True,
            }
        )
        YoutubeDL = self._youtube_dl()
        with YoutubeDL(options) as ydl:
            info = ydl.extract_info(item.webpage_url or item.source_url, download=True)
            prepared = Path(ydl.prepare_filename(info))

        candidates: List[Path] = []
        if prepared.exists():
            candidates.append(prepared)
        merged = prepared.with_suffix(".mp4")
        if merged.exists():
            candidates.append(merged)
        candidates.extend(Path(path) for path in glob.glob(str(output_stem) + ".*"))
        files = [
            path
            for path in candidates
            if path.exists()
            and path.is_file()
            and not path.name.endswith((".part", ".ytdl", ".tmp", ".json"))
        ]
        if not files:
            raise RuntimeError(f"yt-dlp produced no media file for {item.item_id}")
        files.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        return files[0]

    def _format_selector(self) -> str:
        quality = self.video_quality
        if quality in {"", "highest", "best"}:
            return "bestvideo*+bestaudio/best"
        if quality in {"lowest", "worst"}:
            return "worstvideo*+worstaudio/worst"
        if quality.endswith("p") and quality[:-1].isdigit():
            height = int(quality[:-1])
            return (
                f"bestvideo*[height<={height}]+bestaudio/"
                f"best[height<={height}]/best"
            )
        return "bestvideo*+bestaudio/best"
