"""Bounded access to a fixed set of endpoints of one forum.

There is deliberately no public method taking a path or URL and no way to act as another user: the forum itself
decides what the key's owner sees. Three requests are not a GET: storing a draft and preparing a text publish nothing,
and `commit` publishes one prepared text. A draft cannot be approved from here: the forum has no such request for a key.
"""

import re
import time
from typing import Any

import anyio
import httpx2

from . import __version__, strict_json
from .errors import Failure

API_ROOT = "https://politsim.com/api"  # not configurable: the key is never sent anywhere else
MAX_BODY_BYTES = 5 * 1024 * 1024
MIN_INTERVAL_SECONDS = 0.1
CODE = r"[0-9a-f]{32}"
# The forum's own reasons for refusing to publish. The code is compared with this list, never repeated.
REASONS = {
    "disabled": "feature_off",
    "forbidden": "credential_not_allowed",
    "invalid": "invalid_arguments",
    "not_available": "not_available",
    "limit": "publish_limit",
    "flood": "publish_wait",
    "duplicate": "publish_duplicate",
    "rejected": "publish_rejected",
}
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

    async def _get(self, path: str, refusals: dict[int, str] = HIDDEN, **params: int | str) -> dict[str, Any]:
        return await self._request("GET", path, refusals, params=params)

    async def _request(
        self,
        method: str,
        path: str,
        refusals: dict[int, str],
        form: dict[str, str] | None = None,
        reasons: dict[str, str] | None = None,
        *,
        params: dict[str, int | str] | None = None,
    ) -> dict[str, Any]:
        # Only internal route segments. Query values and form data cannot supply a URL or change the origin.
        if not re.fullmatch(r"[a-z0-9-]+(?:/[a-z0-9-]+)*/?", path):
            raise Failure("internal_error")
        async with self._pace:
            await anyio.sleep(max(0.0, self._next_at - time.monotonic()))
            self._next_at = time.monotonic() + MIN_INTERVAL_SECONDS
        body = bytearray()
        try:
            async with self._http.stream(method, f"{API_ROOT}/{path}", params=params, data=form) as response:
                status = response.status_code
                if status == 200 or reasons and status in (400, 403, 404, 409, 429):
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_BODY_BYTES:
                            raise Failure("upstream_error")
        except httpx2.HTTPError:
            raise Failure("upstream_error") from None
        if status == 401:
            raise Failure("credential_rejected")
        reason = reason_of(body) if reasons and status != 200 else None
        if reasons and reason in reasons:
            raise Failure(reasons[reason])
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

    async def identity(self, extended: bool = False) -> tuple[dict[str, Any], dict[str, Any], frozenset[str]]:
        """(key, user, features the forum has switched on) as the forum's own server-side part reports them.

        A plain key has one route and a key with optional scopes another; neither is tried instead of the other.
        """
        path = "politsim-mcp-player/" if extended else "politsim-mcp-identity/"
        data = await self._get(path, {403: "credential_not_allowed", 404: "not_ready"})
        key, me, enabled = data.get("key"), data.get("me"), data.get("enabled") if extended else []
        if not isinstance(key, dict) or not isinstance(me, dict) or not isinstance(enabled, list):
            raise Failure("upstream_error")
        if not all(isinstance(scope, str) for scope in enabled):
            raise Failure("upstream_error")
        return key, me, frozenset(enabled)

    async def conversations(self, page: int) -> dict[str, Any]:
        return await self._get("politsim-mcp-conversations/", page=page)

    async def conversation(self, conversation_id: int, page: int) -> dict[str, Any]:
        return await self._get("politsim-mcp-conversation/", conversation_id=int(conversation_id), page=page)

    async def draft(self, draft_id: str) -> dict[str, Any]:
        return draft_of(await self._get("politsim-mcp-drafts/", draft_id=draft_id), draft_id)

    async def create_draft(self, kind: str, fields: dict[str, int | str]) -> dict[str, Any]:
        """Store a draft. Sent once: after an unclear answer it is not repeated."""
        refusals = {400: "invalid_arguments", 403: "credential_not_allowed", 404: "not_available", 429: "draft_limit"}
        form = {"kind": kind} | {name: str(value) for name, value in fields.items()}
        try:
            draft = draft_of(await self._request("POST", "politsim-mcp-drafts/", refusals, form))
        except Failure as error:
            raise Failure("draft_uncertain" if error.code == "upstream_error" else error.code) from None
        if draft["kind"] != kind or draft["state"] != "pending":
            raise Failure("draft_uncertain")
        return draft

    async def _publication(self, method: str, route: str, form: dict[str, str]) -> dict[str, Any]:
        refusals = {403: "credential_not_allowed", 404: "not_available"}
        return publication_of(
            await self._request(
                method, route, refusals, form if method == "POST" else None, REASONS,
                params=form if method == "GET" else None,
            ),
            form.get("publish_id"),
        )

    async def prepare(self, kind: str, fields: dict[str, int | str]) -> dict[str, Any]:
        """Ask what would be published. Changes nothing on the forum, so an unclear answer means just that."""
        form = {"kind": kind} | {name: str(value) for name, value in fields.items()}
        made = await self._publication("POST", "politsim-mcp-publish/", form)
        token, title, message, before = (made.get(name) for name in ("token", "title", "message", "before"))
        if (
            made["kind"] != kind
            or made["state"] != "pending"
            or not isinstance(token, str)
            or not re.fullmatch(CODE, token)
            or not isinstance(title, str)
            or not isinstance(message, str)
            or not (isinstance(before, str) if kind == "post_edit" else before is None)
            or not all(is_line(row, "what") for row in rows(made, "place"))
            or not all(is_line(row) for row in rows(made, "recipients"))
        ):
            raise Failure("upstream_error")
        return made

    async def commit(self, publish_id: str, token: str) -> dict[str, Any]:
        """Publish what was prepared. Sent once; the token is in the body, never in the address."""
        try:
            return await self._publication(
                "POST", "politsim-mcp-publish-commit/", {"publish_id": publish_id, "token": token}
            )
        except Failure as error:
            raise Failure("publish_uncertain" if error.code == "upstream_error" else error.code) from None

    async def publication(self, publish_id: str) -> dict[str, Any]:
        return await self._publication("GET", "politsim-mcp-publish/", {"publish_id": publish_id})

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


def draft_of(data: dict[str, Any], draft_id: str | None = None) -> dict[str, Any]:
    draft = data.get("draft")
    if not isinstance(draft, dict):
        raise Failure("upstream_error")
    found, states = draft.get("draft_id"), ("pending", "done", "cancelled", "expired", "refused")
    if (
        not isinstance(found, str)
        or not re.fullmatch(r"[0-9a-f]{32}", found)
        or found != (draft_id or found)
        or draft.get("state") not in states
        or draft.get("result_type") not in ("", "thread", "post")
        or not isinstance(draft.get("kind"), str)
        or type(draft.get("expires_at")) is not int
        or type(draft.get("result_id")) is not int
    ):
        raise Failure("upstream_error")
    return draft


def reason_of(body: bytes | bytearray) -> str | None:
    """The code of one refusal of the forum's own part, without its prefix; None for anything else."""
    try:
        errors = strict_json.loads(body).get("errors")
        code = errors[0]["code"]
    except (ValueError, AttributeError, LookupError, TypeError):
        return None
    return code.removeprefix("mcp_player_") if isinstance(code, str) and code.startswith("mcp_player_") else None


def is_line(row: dict[str, Any], *names: str) -> bool:
    return type(row.get("id")) is int and all(isinstance(row.get(name), str) for name in ("name", *names))


def publication_of(data: dict[str, Any], publish_id: str | None = None) -> dict[str, Any]:
    made = data.get("publication")
    if not isinstance(made, dict):
        raise Failure("upstream_error")
    found, states = made.get("publish_id"), ("pending", "done", "cancelled", "expired", "refused")
    if (
        not isinstance(found, str)
        or not re.fullmatch(CODE, found)
        or found != (publish_id or found)
        or made.get("state") not in states
        or made.get("result_type") not in ("", "thread", "post")
        or not isinstance(made.get("kind"), str)
        or not isinstance(made.get("reason"), str)
        or type(made.get("expires_at")) is not int
        or type(made.get("result_id")) is not int
    ):
        raise Failure("upstream_error")
    return made


def rows(data: dict[str, Any], field: str) -> list[dict[str, Any]]:
    value = data.get(field)
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise Failure("upstream_error")
    return value
