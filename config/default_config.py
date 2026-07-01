DEFAULT_CONFIG: dict[str, object] = {
    "path": "./Downloaded/",
    "database_path": "tiktok_downloader.db",
    "cookie_file": "config/tiktok.cookies.txt",
    "proxy": "",
    "thread": 8,
    "retry_times": 3,
    "video_quality": "highest",
    "crawl": {
        "limit": 100,
        "days": 0,
        "candidate_limit": 1000,
        "region": "VN",
        "language": "vi",
    },
    "topics": [],
    "browser_fallback": {
        "enabled": True,
        "headless": True,
        "max_scrolls": 120,
        "idle_rounds": 10,
        "wait_timeout_seconds": 120,
    },
    "server": {
        "max_concurrent_jobs": 3,
        "max_jobs": 500,
        "job_ttl_seconds": 86400,
    },
}
