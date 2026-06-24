from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from urllib.parse import quote

from utils.logger import setup_logger


logger = setup_logger("TikTokDiscovery")


_TIKTOK_URL_RE = re.compile(
    r"https?://(?:www\.)?tiktok\.com/@[^/?#]+/(?:video|photo)/(\d+)",
    re.IGNORECASE,
)


def get_storage_state_path(cookie_file: str) -> Optional[Path]:
    """
    config/tiktok.cookies.txt
    -> config/tiktok.storage.json
    """
    if not str(cookie_file or "").strip():
        return None

    cookie_path = Path(str(cookie_file)).expanduser()
    return cookie_path.with_name("tiktok.storage.json")


def load_netscape_cookies(cookie_file: str) -> List[Dict[str, Any]]:
    if not str(cookie_file or "").strip():
        return []

    path = Path(str(cookie_file)).expanduser()

    if not path.is_file():
        return []

    result: List[Dict[str, Any]] = []

    for raw_line in path.read_text(
        encoding="utf-8",
        errors="ignore",
    ).splitlines():
        line = raw_line.strip()

        if not line or line.startswith("#") and not line.startswith("#HttpOnly_"):
            continue

        http_only = line.startswith("#HttpOnly_")

        if http_only:
            line = line[len("#HttpOnly_") :]

        parts = line.split("\t")

        if len(parts) != 7:
            continue

        (
            domain,
            include_subdomains,
            cookie_path,
            secure,
            expires,
            name,
            value,
        ) = parts

        domain = domain.strip()

        # Netscape format có thể đánh dấu include_subdomains=TRUE.
        # Playwright cần domain bắt đầu bằng dấu "." để áp dụng cho subdomain.
        if (
            include_subdomains.upper() == "TRUE"
            and domain
            and not domain.startswith(".")
        ):
            domain = f".{domain}"

        cookie: Dict[str, Any] = {
            "name": name,
            "value": value,
            "domain": domain,
            "path": cookie_path or "/",
            "secure": secure.upper() == "TRUE",
            "httpOnly": http_only,
        }

        try:
            expires_value = int(float(expires))

            if expires_value > 0:
                cookie["expires"] = expires_value
        except (TypeError, ValueError):
            pass

        result.append(cookie)

    return result


def _walk_for_urls(
    value: Any,
    found: Set[str],
    metadata: Optional[Dict[str, Dict[str, Any]]] = None,
) -> None:
    if isinstance(value, dict):
        item_id = value.get("id") or value.get("itemId") or value.get("aweme_id")

        author = value.get("author") or value.get("authorInfo") or {}
        unique_id = ""

        if isinstance(author, dict):
            unique_id = str(
                author.get("uniqueId")
                or author.get("unique_id")
                or author.get("author")
                or ""
            )
        elif isinstance(author, str):
            unique_id = author

        if item_id and unique_id:
            media_type = (
                "photo"
                if value.get("imagePost") or value.get("image_post")
                else "video"
            )

            url = f"https://www.tiktok.com/@{unique_id}/{media_type}/{item_id}"

            found.add(url)

            if metadata is not None:
                metadata[str(item_id)] = value

        for child in value.values():
            _walk_for_urls(child, found, metadata)

    elif isinstance(value, list):
        for child in value:
            _walk_for_urls(child, found, metadata)

    elif isinstance(value, str) and "tiktok.com/@" in value:
        normalized = value.replace("\\u002F", "/").replace("\\/", "/")

        for match in _TIKTOK_URL_RE.finditer(normalized):
            found.add(match.group(0))


class TikTokSearchDiscovery:
    def __init__(
        self,
        *,
        cookie_file: str = "",
        proxy: str = "",
        headless: bool = True,
        max_scrolls: int = 120,
        idle_rounds: int = 10,
        wait_timeout_seconds: int = 120,
    ):
        self.cookie_file = str(cookie_file or "")
        self.proxy = str(proxy or "")
        self.headless = bool(headless)
        self.max_scrolls = max(1, int(max_scrolls))
        self.idle_rounds = max(1, int(idle_rounds))
        self.wait_timeout_seconds = max(
            30,
            int(wait_timeout_seconds),
        )

        self._metadata_by_id: Dict[str, Dict[str, Any]] = {}

    async def discover(
        self,
        query: str,
        *,
        candidate_limit: int,
        region: str,
        language: str,
    ) -> List[str]:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Playwright is required for TikTok search discovery. "
                "Install it and Chromium first."
            ) from exc

        found: Set[str] = set()
        pending: List[asyncio.Task] = []

        locale = self._locale(region, language)

        launch_options: Dict[str, Any] = {
            "headless": self.headless,
            "args": [
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--no-sandbox",
            ],
        }

        if self.proxy:
            launch_options["proxy"] = {
                "server": self.proxy,
            }

        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(**launch_options)

            context_options: Dict[str, Any] = {
                "locale": locale,
                "viewport": {
                    "width": 1440,
                    "height": 1000,
                },
                "user_agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/139.0.0.0 Safari/537.36"
                ),
            }

            storage_path = get_storage_state_path(self.cookie_file)

            use_storage_state = bool(storage_path and storage_path.is_file())

            if use_storage_state and storage_path is not None:
                context_options["storage_state"] = str(storage_path)

            try:
                context = await browser.new_context(**context_options)
            except Exception as exc:
                # File storage JSON hỏng hoặc không tương thích:
                # fallback về context rỗng + Netscape cookie.
                if not use_storage_state:
                    await browser.close()
                    raise

                logger.warning(
                    "Cannot load TikTok browser storage from %s; "
                    "falling back to Netscape cookies: %s",
                    storage_path,
                    exc,
                )

                context_options.pop("storage_state", None)
                use_storage_state = False

                context = await browser.new_context(**context_options)

            # Chỉ add cookie Netscape khi không load được storage_state.
            # Không add chồng lên storage_state vì có thể làm mất
            # sameSite hoặc các thuộc tính cookie mới.
            if not use_storage_state:
                cookies = load_netscape_cookies(self.cookie_file)

                if cookies:
                    try:
                        await context.add_cookies(cookies)
                    except Exception as exc:
                        logger.warning(
                            "Cannot load Netscape TikTok cookies: %s",
                            exc,
                        )

            page = await context.new_page()

            async def inspect_response(response) -> None:
                if "tiktok.com" not in (response.url or ""):
                    return

                content_type = (response.headers or {}).get("content-type", "")

                if "json" not in content_type.lower():
                    return

                try:
                    payload = await response.json()
                except Exception:
                    return

                _walk_for_urls(
                    payload,
                    found,
                    self._metadata_by_id,
                )

            def on_response(response) -> None:
                pending.append(asyncio.create_task(inspect_response(response)))

            page.on("response", on_response)

            url = f"https://www.tiktok.com/search/video?q={quote(query)}"

            try:
                await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=self.wait_timeout_seconds * 1000,
                )

                idle = 0

                for _ in range(self.max_scrolls):
                    await self._collect_dom_urls(
                        page,
                        found,
                    )

                    if len(found) >= candidate_limit:
                        break

                    before = len(found)

                    await page.mouse.wheel(0, 4200)
                    await page.wait_for_timeout(1200)

                    idle = idle + 1 if len(found) == before else 0

                    if idle >= self.idle_rounds:
                        break

            finally:
                if pending:
                    await asyncio.gather(
                        *pending,
                        return_exceptions=True,
                    )

                await self._collect_dom_urls(
                    page,
                    found,
                )

                await context.close()
                await browser.close()

        return sorted(found)[:candidate_limit]

    def get_item_metadata(
        self,
        url: str,
    ) -> Optional[Dict[str, Any]]:
        item_id = url.rstrip("/").rsplit("/", 1)[-1].split("?", 1)[0]

        return self._metadata_by_id.get(item_id)

    @staticmethod
    async def _collect_dom_urls(
        page,
        found: Set[str],
    ) -> None:
        try:
            hrefs = await page.eval_on_selector_all(
                'a[href*="/video/"], a[href*="/photo/"]',
                "nodes => nodes.map(node => node.href)",
            )
        except Exception as exc:
            logger.debug(
                "TikTok DOM discovery failed: %s",
                exc,
            )
            return

        for href in hrefs or []:
            match = _TIKTOK_URL_RE.search(str(href))

            if match:
                found.add(match.group(0))

    @staticmethod
    def _locale(
        region: str,
        language: str,
    ) -> str:
        lang = str(language or "en").lower()
        country = str(region or "US").upper()

        return f"{lang}-{country}"
