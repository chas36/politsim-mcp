"""Bounded GET-only access to a fixed set of read endpoints of one forum.

There is deliberately no public method taking a path or URL, no write method and no way to act as
another user: the forum itself decides what the key's owner sees.
"""

import time
from typing import Any
from urllib.parse import urlencode

import anyio
import httpx2

from . import __version__, strict_json
from .errors import Failure

API_ROOT = "https://politsim.com/index.php?api"  # not configurable: the key is never sent anywhere else
MAX_BODY_BYTES = 5 * 1024 * 1024
MIN_INTERVAL_SECONDS = 0.1
HIDDEN = {403: "not_available", 404: "not_available"}  # one answer: do not reveal that hidden content exists


class Forum:
    def __init__(self, api_key: str):
        self._key = api_key
        self._next_at = 0.0
        self._pace = anyio.Lock()
        self._http = httpx2.AsyncClient(
            headers={
                "XF-Api-Key": api_key,
                "Accept": "application/json",
                "User-Agent": f"politsim-mcp/{__version__}",
            },
            timeout=httpx2.Timeout(20, connect=5),
            follow_redirects=False,  # never replay the key to a redirect target
            trust_env=False,  # no proxy and no extra certificates from the environment
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    def refuse_reflected_key(self, data: Any) -> None:
        """Refuse data with this credential in any string or field name, however deeply nested."""
        stack = [data]
        while stack:
            value = stack.pop()
            if isinstance(value, str):
                if self._key in value:
                    raise Failure("internal_error")
            elif isinstance(value, dict):
                stack.extend(value)
                stack.extend(value.values())
            elif isinstance(value, list):
                stack.extend(value)

    async def _get(self, path: str, refusals: dict[int, str] = HIDDEN, **params: int) -> dict[str, Any]:
        url = f"{API_ROOT}/{path}"
        if params:
            url += "&" + urlencode(params)
        async with self._pace:
            await anyio.sleep(max(0.0, self._next_at - time.monotonic()))
            self._next_at = time.monotonic() + MIN_INTERVAL_SECONDS
        body = bytearray()
        try:
            async with self._http.stream("GET", url) as response:
                status = response.status_code
                if status == 200:
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_BODY_BYTES:
                            raise Failure("upstream_error")
        except httpx2.HTTPError:
            raise Failure("upstream_error") from None
        if status == 401:
            raise Failure("credential_rejected")
        if status in refusals:
            raise Failure(refusals[status])
        if status == 429:
            raise Failure("rate_limited")
        if status != 200:  # redirects end here
            raise Failure("upstream_error")
        try:
            data = strict_json.loads(body)
        except ValueError:
            raise Failure("upstream_error") from None
        if not isinstance(data, dict):
            raise Failure("upstream_error")
        self.refuse_reflected_key(data)  # on the whole answer, before anything is cut or paged
        return data

    async def _object(self, path: str, field: str) -> dict[str, Any]:
        value = (await self._get(path)).get(field)
        if not isinstance(value, dict):
            raise Failure("upstream_error")
        return value

    async def identity(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """(key, user) as the forum's own server-side part reports them. There is no other source and no fallback."""
        data = await self._get("politsim-mcp-identity/", {403: "credential_not_allowed", 404: "not_ready"})
        key, me = data.get("key"), data.get("me")
        if not isinstance(key, dict) or not isinstance(me, dict):
            raise Failure("upstream_error")
        return key, me

    async def nodes(self) -> list[dict[str, Any]]:
        return rows(await self._get("nodes/"), "nodes")

    async def threads(self, node_id: int | None, page: int, **filters: int) -> dict[str, Any]:
        path = "threads/" if node_id is None else f"forums/{int(node_id)}/threads"
        return await self._get(path, page=page, **filters)

    async def thread(self, thread_id: int) -> dict[str, Any]:
        return await self._object(f"threads/{int(thread_id)}/", "thread")

    async def thread_posts(self, thread_id: int, page: int) -> dict[str, Any]:
        return await self._get(f"threads/{int(thread_id)}/posts", page=page)

    async def post(self, post_id: int) -> dict[str, Any]:
        return await self._object(f"posts/{int(post_id)}/", "post")


def rows(data: dict[str, Any], field: str) -> list[dict[str, Any]]:
    value = data.get(field)
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise Failure("upstream_error")
    return value
