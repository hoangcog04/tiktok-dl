import re
from urllib.parse import urlparse


def validate_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        return bool(parsed.scheme and parsed.netloc)
    except Exception:
        return False


def sanitize_filename(filename: str, max_length: int = 80) -> str:
    value = str(filename or "").replace("\n", " ").replace("\r", " ")
    value = re.sub(r'[<>:"/\\|?*#\x00-\x1f]', "_", value)
    value = re.sub(r"_+", "_", value)
    value = re.sub(r" +", " ", value)
    value = value.strip("._- ")
    if len(value) > max_length:
        value = value[:max_length].rstrip("._- ")
    return value or "untitled"
