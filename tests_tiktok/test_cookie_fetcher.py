from pathlib import Path

from core.tiktok_discovery import load_netscape_cookies
from tools.cookie_fetcher import write_netscape_cookie_file


def test_cookie_round_trip(tmp_path: Path):
    target = tmp_path / "cookies.txt"
    write_netscape_cookie_file(
        [
            {
                "domain": ".tiktok.com",
                "path": "/",
                "secure": True,
                "httpOnly": True,
                "expires": 1_900_000_000,
                "name": "sessionid",
                "value": "secret",
            },
            {
                "domain": ".example.com",
                "name": "ignored",
                "value": "x",
            },
        ],
        str(target),
    )

    cookies = load_netscape_cookies(str(target))

    assert len(cookies) == 1
    assert cookies[0]["name"] == "sessionid"
    assert cookies[0]["value"] == "secret"


def test_empty_cookie_path_is_allowed():
    assert load_netscape_cookies("") == []
