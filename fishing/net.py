"""HTTP helpers for external weather, marine, and tide requests."""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def fetch_json(
    url: str,
    params: dict[str, Any] | None = None,
    timeout: float = 10.0,
    headers: dict[str, str] | None = None,
) -> Any:
    """Fetch and parse JSON from a URL with optional query parameters."""
    full_url = f"{url}?{urlencode(params)}" if params else url
    req_headers = {"User-Agent": "MatagordaFishingIntelligence/1.0"}
    if headers:
        req_headers.update(headers)

    req = Request(full_url, headers=req_headers)
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw)
    except (HTTPError, URLError, TimeoutError, ValueError) as exc:
        raise RuntimeError(f"Failed to fetch JSON from {full_url}: {exc}") from exc
