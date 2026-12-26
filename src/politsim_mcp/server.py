"""Strict tool dispatch, authorization on every call, limits and start-up."""

import json
import logging
import os
import stat
import sys
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any

import anyio
from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from pydantic import BaseModel, ConfigDict, ValidationError

from . import __version__
from .errors import MESSAGES, Failure
from .upstream import Forum

COMMAND = "politsim-mcp-player"
KEY_FILE = "POLITSIM_MCP_PLAYER_KEY_FILE"
SCOPES = ("node:read", "politsim_mcp:identity", "thread:read")  # exactly these, no more and no fewer
FEATURES = "POLITSIM_MCP_PLAYER_FEATURES"
# each needs its own scope of the key as well
OPTIONAL = ("conversation_read", "forum_draft", "conversation_draft", "forum_publish", "conversation_publish")
# What an unclear outcome of such a tool means. Without an entry it means that nothing was changed.
UNCLEAR = {"draft": "draft_uncertain", "publish": "publish_uncertain"}

log = logging.getLogger("politsim_mcp")


class Args(BaseModel):
    """Tool arguments: unknown fields (user_id, api_key, url...) are refused."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


@dataclass(frozen=True)
class Identity:
    user_id: int
    username: str
    scopes: tuple[str, ...] = SCOPES


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    args: type[Args]
    run: Callable[[Forum, Identity, Any], Awaitable[dict[str, Any]]]
    features: tuple[str, ...] = ()  # any one of them is enough; none means a basic tool
    effect: str = ""  # draft: stores a draft; prepare: stores a text to confirm; publish: publishes. Empty: only reads


def is_id(value: Any, expected: int) -> bool:
    """Exact integer equality: in Python `True == 1` and `1.0 == 1`."""
    return type(value) is int and value == expected


def scope_of(feature: str) -> str:
    return f"politsim_mcp:{feature}"


def judge(key: dict[str, Any], me: dict[str, Any], features: Iterable[str] = ()) -> Identity:
    """The only decision about who may use the connector: an ordinary player with a dedicated key.

    Deny by default: a missing, null or mistyped value is refused, never assumed.
    """
    scopes, planned = key.get("scopes"), sorted([*SCOPES, *map(scope_of, features)])
    user_id, username = me.get("user_id"), me.get("username")
    if (
        key.get("type") != "user"  # refuses super-user and guest keys
        or key.get("allow_all_scopes") is not False
        or not isinstance(scopes, list)
        or not all(isinstance(scope, str) for scope in scopes)
        or sorted(scopes) != planned
        or type(user_id) is not int
        or user_id <= 0
        or not is_id(key.get("user_id"), user_id)
        or not isinstance(username, str)
        or not username
        or me.get("user_state") != "valid"
        or me.get("is_banned") is not False
        or me.get("is_admin") is not False
        or me.get("is_super_admin") is not False
    ):
        raise Failure("credential_not_allowed")
    return Identity(user_id, username, tuple(planned))


class RateLimit:
    def __init__(self, calls: int, seconds: float = 60.0):
        self._calls, self._seconds = calls, seconds
        self._seen: deque[float] = deque()

    def take(self) -> None:
        now = time.monotonic()
        while self._seen and self._seen[0] <= now - self._seconds:
            self._seen.popleft()
        if len(self._seen) >= self._calls:
            raise Failure("rate_limited")
        self._seen.append(now)


def build_server(
    forum: Forum,
    tools: Iterable[Tool],
    instructions: str,
    features: frozenset[str] = frozenset(),
    *,
    calls_per_minute: int = 30,
    concurrency: int = 2,
    call_seconds: float = 90,
) -> Server:
    by_name = {tool.name: tool for tool in tools if not tool.features or features & set(tool.features)}
    rate, slots = RateLimit(calls_per_minute), anyio.CapacityLimiter(concurrency)

    async def list_tools(_ctx: Any, _params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=tool.name,
                    title=tool.title,
                    description=tool.description,
                    input_schema=tool.args.model_json_schema(),
                    annotations=types.ToolAnnotations(
                        read_only_hint=not tool.effect,
                        destructive_hint=tool.effect
                        == "publish",  # an edit replaces a text; nothing sent can be recalled
                        idempotent_hint=tool.effect in ("", "publish"),
                        open_world_hint=True,
                    ),
                )
                for tool in by_name.values()
            ]
        )

    async def execute(params: types.CallToolRequestParams) -> str:
        rate.take()
        tool = by_name.get(params.name)
        if tool is None:
            raise Failure("unknown_tool")
        try:
            args = tool.args.model_validate(params.arguments or {})
        except ValidationError:
            raise Failure("invalid_arguments") from None
        with anyio.fail_after(call_seconds):  # includes waiting for a free slot
            async with slots:
                key, me, enabled = await forum.identity(bool(features))  # on every call, so revocation is immediate
                identity = judge(key, me, features)
                if tool.features and not enabled & {scope_of(name) for name in features & set(tool.features)}:
                    raise Failure("feature_off")
                result = await tool.run(forum, identity, args)
        forum.refuse_reflected_key(result)
        return json.dumps(result, ensure_ascii=False)

    async def call_tool(_ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        try:
            text = await execute(params)
        except Failure as error:
            code = error.code
        except TimeoutError:
            code = (
                UNCLEAR.get(by_name[params.name].effect, "upstream_error")
                if params.name in by_name
                else "upstream_error"
            )
        except Exception as error:  # no traceback: it could carry forum content
            log.error("unexpected %s", type(error).__name__)
            code = "internal_error"
        else:
            return types.CallToolResult(content=[types.TextContent(text=text)], structured_content=json.loads(text))
        return types.CallToolResult(content=[types.TextContent(text=f"{code}: {MESSAGES[code]}")], is_error=True)

    return Server(
        "politsim-player",
        version=__version__,
        instructions=instructions,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def read_key(path: str) -> str:
    """One key from a regular file that only its owner can read. Errors never quote the content."""
    fd = os.open(os.path.expanduser(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("the key file must be a regular file owned by you with no access for others (chmod 600)")
        data = handle.read(4097)
    key = data.strip().decode("latin-1")
    if not 16 <= len(key) <= 1024 or not all("\x21" <= char <= "\x7e" for char in key):
        raise ValueError("the key file must contain exactly one API key")
    return key


def read_features(text: str) -> frozenset[str]:
    """Optional features the player has asked for. The key must have exactly their scopes, or everything is refused."""
    names = [name.strip() for name in text.split(",")] if text.strip() else []
    if len(set(names)) != len(names) or not set(names) <= set(OPTIONAL):
        raise ValueError(f"{FEATURES} may list only: {', '.join(OPTIONAL)}")
    return frozenset(names)


def run_stdio(tools: Iterable[Tool], instructions: Callable[[frozenset[str]], str]) -> None:
    """Start the connector. The settings are the path of the key file and the list of optional features."""
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(name)s: %(levelname)s: %(message)s")
    try:
        if os.name != "posix":
            raise ValueError("only macOS and Linux are supported")
        if len(sys.argv) > 1:
            raise ValueError("arguments are not accepted; never put a key on the command line")
        if not os.environ.get(KEY_FILE):
            raise ValueError(f"{KEY_FILE} is required")
        features = read_features(os.environ.get(FEATURES, ""))
        key = read_key(os.environ[KEY_FILE])
    except ValueError as error:
        sys.exit(f"{COMMAND}: {error}")
    except OSError as error:
        sys.exit(f"{COMMAND}: cannot open the key file ({error.strerror})")

    async def serve() -> None:
        forum = Forum(key)
        server = build_server(forum, tools, instructions(features), features)
        try:
            async with stdio_server() as (read, write):
                await server.run(read, write, server.create_initialization_options())
        finally:
            await forum.aclose()

    anyio.run(serve)
