"""Small standard-library HTTP helper used by provider adapters."""

from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class ProviderError(RuntimeError):
    """Raised when an external provider cannot return usable data."""


def get_json(
    url: str,
    params: dict[str, str | int] | None = None,
    *,
    method: str = "GET",
    json_body: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
) -> object:
    query = f"?{urlencode(params)}" if params else ""
    body = None
    request_headers = {"Accept": "application/json"}
    if headers:
        request_headers.update(headers)
    if json_body is not None:
        body = json.dumps(json_body).encode("utf-8")
        request_headers["Content-Type"] = "application/json"

    request = Request(url + query, data=body, headers=request_headers, method=method)
    try:
        with urlopen(request, timeout=20) as response:
            content_type = response.headers.get("Content-Type", "unknown")
            raw = response.read()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ProviderError(
                    f"Provider response was not UTF-8 ({content_type})"
                ) from exc
            try:
                return json.loads(text)
            except json.JSONDecodeError as exc:
                preview = " ".join(text[:160].split())
                raise ProviderError(
                    "Provider response was not valid JSON "
                    f"({content_type}): {exc}; body preview={preview!r}"
                ) from exc
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise ProviderError(f"Provider HTTP {exc.code}: {detail[:500]}") from exc
    except (URLError, TimeoutError) as exc:
        raise ProviderError(f"Provider request failed: {exc}") from exc
