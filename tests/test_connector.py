"""Everything here talks to the installed console command through the official MCP SDK client."""

import json
import os
import re
import shutil
import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path

import anyio
import httpx2
import pytest
from fake_forum import ALICE, BOB, FEATURE_KEY, KEYS, POSTS, USERS, WRONG_KEYS, FakeForum
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

COMMAND = str(Path(sys.executable).parent / "politsim-mcp-player")
SHIM = str(Path(__file__).with_name("shim"))
TOOLS = [
    "player_whoami", "player_list_nodes", "player_list_threads",
    "player_read_thread", "player_read_post", "player_search_threads",
]  # fmt: skip


class Lab:
    def __init__(self, forum, tmp_path):
        self.forum, self.tmp, self.stderr = forum, tmp_path, tmp_path / "stderr.txt"
        self.file, self.extra = tmp_path / "player.key", {}

    def env(self, key):
        self.file.write_text(key + "\n")
        self.file.chmod(0o600)
        return {"POLITSIM_MCP_PLAYER_KEY_FILE": str(self.file)} | self.extra

    def session(self, key, *steps, mode="auto", root=None):
        """Run steps (tool, args) in one MCP session; return (tools, [(is_error, data or text)])."""

        async def go():
            env = self.env(key) | {"PYTHONPATH": SHIM, "TEST_API_ROOT": root or self.forum.root}
            with self.stderr.open("a") as errlog:
                transport = stdio_client(StdioServerParameters(command=COMMAND, env=env), errlog=errlog)
                async with Client(transport, mode=mode) as client:
                    tools, results = (await client.list_tools()).tools, []
                    for step in steps:
                        if callable(step):
                            step()
                            continue
                        result = await client.call_tool(*step)
                        text = result.content[0].text
                        results.append((result.is_error, text if result.is_error else result.structured_content))
                        assert result.is_error or json.loads(text) == result.structured_content
                    return tools, results

        return anyio.run(go)

    def call(self, key, tool, args=None, **options):
        return self.session(key, (tool, args or {}), **options)[1][0]

    def routes(self):
        return [request[1] for request in self.forum.requests]


@pytest.fixture
def lab(tmp_path):
    forum = FakeForum()
    yield Lab(forum, tmp_path)
    forum.close()


def failed(result, code):
    is_error, text = result
    assert is_error and text.startswith(code + ":"), result
    assert "forum detail" not in text


@pytest.mark.parametrize("mode", ["legacy", "auto"])  # legacy = initialize handshake
def test_happy_path_and_exact_tool_list(lab, mode):
    tools, results = lab.session(ALICE, ("player_whoami", {}), ("player_list_nodes", {}), mode=mode)
    assert [tool.name for tool in tools] == TOOLS
    assert results[0][1] == {
        "status": "ok", "user_id": 1, "username": "Alice", "read_only": True,
        "scopes": ["node:read", "politsim_mcp:identity", "thread:read"],
    }  # fmt: skip
    assert [row["node_id"] for row in results[1][1]["nodes"]] == [1, 10, 20]


def test_package_has_one_command_and_only_the_player_modules():
    package = distribution("politsim-mcp")
    assert [(entry.name, entry.value) for entry in package.entry_points] == [
        ("politsim-mcp-player", "politsim_mcp.player:main")
    ]
    import politsim_mcp

    modules = {path.stem for path in Path(politsim_mcp.__file__).parent.glob("*.py")}
    assert modules == {"__init__", "errors", "player", "server", "strict_json", "upstream"}


def test_tool_definitions_are_strict_bilingual_and_read_only(lab):
    for tool in lab.session(ALICE)[0]:
        assert tool.input_schema["additionalProperties"] is False
        assert tool.annotations.read_only_hint is True and tool.annotations.destructive_hint is False
        assert re.search("[а-я]", tool.description) and re.search("[A-Za-z]{4}", tool.description)
        words = set(re.findall(r"[a-z]+", " ".join(tool.input_schema.get("properties", {}))))
        assert not words & {"user", "admin", "key", "token", "url", "path", "sql", "command", "scope"}


def test_two_players_see_only_their_own_forum(lab):
    steps = [
        ("player_list_threads", {"node_id": 20}),
        ("player_read_thread", {"thread_id": 200}),
        ("player_read_post", {"post_id": 2000}),
        ("player_search_threads", {"query": "cabinet"}),
    ]
    alice, bob = lab.session(ALICE, *steps)[1], lab.session(BOB, *steps)[1]
    assert not any(is_error for is_error, _ in alice) and len(alice[3][1]["threads"]) == 1
    for result in bob[:3]:
        failed(result, "not_available")
    assert bob[3][1]["threads"] == [] and "abinet" not in json.dumps(bob)


def test_hidden_unlisted_and_missing_look_identical(lab):
    steps = [("player_read_thread", {"thread_id": n}) for n in (101, 102, 200, 300, 310, 999)]
    steps += [("player_read_post", {"post_id": n}) for n in (1001, 2000, 3000, 9999)]
    steps += [("player_list_threads", {"node_id": n}) for n in (20, 30, 31, 999)]
    results = lab.session(BOB, *steps)[1]
    assert len(results) == 14 and len(set(results)) == 1
    failed(results[0], "not_available")


@pytest.mark.parametrize("lenient", [False, True], ids=["refused by the forum", "refused by the connector"])
def test_wrong_keys_and_accounts_get_nothing(lab, lenient):
    """Administrators, super users, banned or unconfirmed accounts, and any missing or extra scope."""
    lab.forum.lenient = lenient
    for key in WRONG_KEYS:
        for result in lab.session(key, *[(tool, {}) for tool in TOOLS[:2]])[1]:
            failed(result, "credential_not_allowed")
    failed(lab.call("synthetic-unknown-key-99", "player_list_nodes"), "credential_rejected")
    failed(lab.call(FEATURE_KEY, "player_list_nodes"), "credential_not_allowed")  # optional scopes need the setting
    assert set(lab.routes()) == {"politsim-mcp-identity"}


def test_closed_without_the_server_side_part(lab):
    lab.forum.installed = False
    for result in lab.session(ALICE, *[(tool, {}) for tool in TOOLS[:2]])[1]:
        failed(result, "not_ready")
    assert set(lab.routes()) == {"politsim-mcp-identity"}  # nothing else is asked instead


def test_incomplete_or_malformed_identity_is_refused(lab):
    missing, cases = object(), []
    flags = [(name, value) for name in ("is_admin", "is_super_admin", "is_banned")
             for value in (missing, None, 0, 1, "", "false", True)]  # fmt: skip
    states = [("user_state", value) for value in (missing, None, "", "Valid", "disabled", ["valid"])]
    ids = [("user_id", value) for value in (missing, None, True, 1.0, "1", 0, -1, 2)]
    names = [("username", value) for value in (missing, None, "", 7)]
    cases += [("me", *case) for case in flags + states + ids + names]
    cases += [("key", *case) for case in ids]
    cases += [("key", "allow_all_scopes", value) for value in (missing, None, 0, "false", True)]
    cases += [("key", "type", value) for value in (missing, None, "super", "guest", True)]
    scopes = KEYS[ALICE]["scopes"]
    cases += [("key", "scopes", value) for value in (missing, None, [], dict.fromkeys(scopes, True), [*scopes, 1])]

    def answer(part, name, value):
        def change():
            lab.forum.identity = {"key": dict(KEYS[ALICE]), "me": dict(USERS[1])}
            if value is missing:
                del lab.forum.identity[part][name]
            else:
                lab.forum.identity[part][name] = value

        return change

    results = []
    for start in range(0, len(cases), 30):  # 30 calls a minute per process
        steps = [step for case in cases[start : start + 30] for step in (answer(*case), ("player_list_nodes", {}))]
        results += lab.session(ALICE, *steps)[1]
    for case, result in zip(cases, results, strict=True):
        assert result[0] and result[1].startswith("credential_not_allowed:"), (case, result)
    assert set(lab.routes()) == {"politsim-mcp-identity"}


def test_revocation_and_a_new_role_work_from_the_next_call(lab):
    def promote():
        lab.forum.identity = {"key": KEYS[ALICE], "me": USERS[1] | {"is_admin": True}}

    def revoke():
        del lab.forum.keys[ALICE]

    step = ("player_list_nodes", {})
    results = lab.session(ALICE, step, promote, step, revoke, step)[1]
    assert results[0][0] is False
    failed(results[1], "credential_not_allowed")
    failed(results[2], "credential_rejected")


def test_pagination_truncation_and_search(lab):
    _, results = lab.session(
        ALICE,
        ("player_list_threads", {"node_id": 10, "page": 6}),
        ("player_list_nodes", {"per_page": 2}),
        ("player_read_thread", {"thread_id": 100}),
        ("player_read_post", {"post_id": 1000}),
        ("player_read_post", {"post_id": 1000, "offset": 20000}),
        ("player_search_threads", {"query": "ЗАКОН о"}),
        ("player_search_threads", {"query": "debate"}),
        ("player_search_threads", {"query": "debate", "page": 4}),
    )
    data = [value for is_error, value in results if not is_error]
    assert len(data) == len(results)
    assert data[0]["pagination"] == {"current_page": 6, "last_page": 6} and data[0]["threads"][-1]["thread_id"] == 499
    assert [row["node_id"] for row in data[1]["nodes"]] == [1, 10] and data[1]["has_more"]
    [post] = data[2]["posts"]  # the deleted post is gone
    assert post["truncated"] and len(post["message"]) == 2000
    assert data[3]["next_offset"] == 10000 and data[3]["length"] == 25000
    assert data[4]["next_offset"] is None and len(data[4]["post"]["message"]) == 5000
    assert [row["thread_id"] for row in data[5]["threads"]] == [100]
    assert data[6]["next_page"] == 4 and not data[6]["complete"] and data[7]["complete"]
    assert len(data[6]["threads"]) + len(data[7]["threads"]) == 100


def test_unknown_tools_and_arguments_never_reach_the_forum(lab):
    names = ["admin", "player_write_post", "player_delete_thread", "sql", "../player_whoami"]
    for result in lab.session(ALICE, *[(name, {}) for name in names])[1]:
        failed(result, "unknown_tool")
    bad = [{name: 3} for name in ("user_id", "is_admin", "api_key", "XF-Api-User", "api_bypass_permissions", "url")]
    steps = [("player_whoami", extra) for extra in bad]
    steps += [("player_read_thread", {"thread_id": value}) for value in (0, -1, True, "100", 1.5, 2**32, "../me")]
    steps += [("player_list_nodes", {"per_page": 101}), ("player_search_threads", {"query": "  "})]
    for result in lab.session(ALICE, *steps)[1]:
        failed(result, "invalid_arguments")
    assert lab.forum.requests == []


def test_only_get_requests_as_the_key_owner(lab):
    results = lab.session(
        ALICE,
        ("player_whoami", {}),
        ("player_list_nodes", {}),
        ("player_list_threads", {"node_id": 10}),
        ("player_read_thread", {"thread_id": 100}),
        ("player_read_post", {"post_id": 1000}),
        ("player_search_threads", {"query": "law"}),
    )[1]
    assert not any(is_error for is_error, _ in results)
    assert {request[0] for request in lab.forum.requests} == {"GET"}
    for _, _, query, headers in lab.forum.requests:
        assert "xf-api-user" not in {name.lower() for name in headers} and "api_bypass_permissions" not in query
        assert ALICE not in json.dumps(query)
    shown = json.dumps(results, ensure_ascii=False) + lab.stderr.read_text()
    for private in ("private@example.test", "203.0.113.9", "tok-must-not-leak", "deleted text", ALICE):
        assert private not in shown


def broken(lab, route, answer):
    return lambda: setattr(lab.forum, "fail", {route: answer})


def test_redirects_are_not_followed(lab):
    other = FakeForum()
    try:
        steps = []
        for status in (301, 302, 307, 308):
            for route in ("politsim-mcp-identity", "nodes"):
                answer = status, b"", {"Location": other.root + "/nodes/"}
                steps += [broken(lab, route, answer), ("player_list_nodes", {})]
        for result in lab.session(ALICE, *steps)[1]:
            failed(result, "upstream_error")
        assert lab.routes().count("nodes") == 4
        assert other.requests == []
    finally:
        other.close()


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
def test_untrusted_certificate_is_refused_before_the_key_is_sent(lab, tmp_path):
    pem = tmp_path / "server.pem"
    command = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1"]
    command += ["-addext", "subjectAltName=IP:127.0.0.1", "-keyout", str(pem), "-out", str(tmp_path / "cert.pem")]
    subprocess.run(command, check=True, capture_output=True, timeout=60)
    pem.write_text(pem.read_text() + (tmp_path / "cert.pem").read_text())
    forum = FakeForum(certificate=pem)
    try:
        failed(lab.call(ALICE, "player_whoami", root=forum.root), "upstream_error")
        assert forum.requests == []
    finally:
        forum.close()


def test_bad_answers_are_errors(lab):
    identity = json.dumps({"key": KEYS[ALICE], "me": USERS[1]})
    twice = identity.replace('"is_admin": false', '"is_admin": true, "is_admin": false')
    assert twice != identity
    bodies = (twice.encode(), b"[]", b"{}", b"not json", b'{"key": NaN}', b"\xff{}", identity.encode("utf-16"))
    answers = [("politsim-mcp-identity", (200, body, {}), "upstream_error") for body in bodies]
    big = b'{"nodes": [], "x": "' + b"x" * 5 * 1024 * 1024 + b'"}'
    for status, body in [(200, big), (200, b'{"nodes": [1]}'), (200, b'{"nodes": [], "nodes": []}'), (500, b"{}")]:
        answers.append(("nodes", (status, body, {}), "upstream_error"))
    answers.append(("nodes", (429, b"{}", {}), "rate_limited"))
    steps = [step for route, answer, _ in answers for step in (broken(lab, route, answer), ("player_list_nodes", {}))]
    for (_, _, code), result in zip(answers, lab.session(ALICE, *steps)[1], strict=True):
        failed(result, code)
    lab.forum.fail = {}
    lab.forum.posts[1000] = POSTS[1000] | {"message": {"nested": "text"}}
    failed(lab.call(ALICE, "player_read_post", {"post_id": 1000}), "upstream_error")


def test_reflected_key_is_blocked_before_slicing(lab):
    """The key straddles the slice boundary, so the returned slice alone would hold only a part of it."""
    half, steps = len(ALICE) // 2, []

    def put(**change):
        return lambda: lab.forum.posts.update({1000: POSTS[1000] | change})

    for position, tool, args in [
        (2_000, "player_read_thread", {"thread_id": 100}),
        (10_000, "player_read_post", {"post_id": 1000}),
        (10_000, "player_read_post", {"post_id": 1000, "offset": 10_000}),
        (25_000, "player_read_post", {"post_id": 1000}),
    ]:
        steps += [put(message="x" * (position - half) + ALICE + "y" * 30_000), (tool, args)]
    steps += [put(User={"nested": [{ALICE: 1}]}), ("player_read_post", {"post_id": 1000})]
    for result in lab.session(ALICE, *steps)[1]:
        failed(result, "internal_error")
        assert ALICE[:half] not in result[1] and ALICE[half:] not in result[1]


def test_rate_limit(lab):
    results = lab.session(ALICE, *[("no_such_tool", {})] * 30, ("player_whoami", {}))[1]
    failed(results[29], "unknown_tool")
    failed(results[30], "rate_limited")
    assert lab.forum.requests == []


def test_time_limit_includes_waiting_for_a_slot():
    from politsim_mcp.player import TOOLS as tools
    from politsim_mcp.server import build_server

    class SlowForum:
        async def identity(self, _extended):
            await anyio.sleep(30)

    async def go():
        server = build_server(SlowForum(), tools, "", concurrency=1, call_seconds=0.5)
        async with Client(server) as client:
            started = anyio.current_time()
            async with anyio.create_task_group() as group:
                for _ in range(4):
                    group.start_soon(client.call_tool, "player_whoami", {})
            return anyio.current_time() - started

    assert anyio.run(go) < 1.5


def start(env, *args):
    env = {"PATH": os.environ["PATH"], **env}
    options = {"stdin": subprocess.DEVNULL, "capture_output": True, "text": True, "timeout": 20}
    return subprocess.run([COMMAND, *args], env=env, **options)


def test_unsafe_start_is_refused(lab):
    good = lab.env(ALICE)
    assert start(good).returncode == 0  # clean exit on closed stdin
    link, other = lab.tmp / "link", lab.tmp / "other.key"
    link.symlink_to(lab.file)
    results = [start({}), start(good, ALICE)]
    for path in ("", str(link), str(lab.tmp), str(lab.tmp / "absent")):
        results.append(start({"POLITSIM_MCP_PLAYER_KEY_FILE": path}))
    for content in ("", "short", ALICE + "\n" + BOB, ALICE + " x", "ключ" * 8, "k" * 5000):
        other.write_text(content)
        other.chmod(0o600)
        results.append(start({"POLITSIM_MCP_PLAYER_KEY_FILE": str(other)}))
    for mode in (0o644, 0o640, 0o604):
        lab.file.chmod(mode)
        results.append(start(good))
    for result in results:
        assert result.returncode == 1 and result.stdout == "" and "Traceback" not in result.stderr
        assert result.stderr.startswith("politsim-mcp-player: ") and ALICE not in result.stderr


def test_the_address_is_fixed_and_no_setting_changes_it(lab, monkeypatch):
    """Without the test shim the command knows one address only, whatever the environment says."""
    for name in ("POLITSIM_MCP_API_URL", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, lab.forum.root)
    code = """if True:
        import anyio, httpx2
        from politsim_mcp import errors, upstream
        seen = []
        async def go():
            forum = upstream.Forum("synthetic-alice-key-0001")
            async def record(request):
                seen.append(str(request.url))
                raise httpx2.ConnectError("offline test")
            forum._http.event_hooks = {"request": [record]}
            try:
                await forum.nodes()
            except errors.Failure as error:
                seen.append(error.code)
        anyio.run(go)
        print(*seen)
    """
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20, check=True)
    url, outcome = done.stdout.split()
    assert url == "https://politsim.com/api/nodes/" and outcome == "upstream_error"
    assert lab.forum.requests == []


def test_canonical_urls_and_body_only_commit():
    from politsim_mcp import errors, upstream

    seen = []
    code = "a" * 32
    token = "b" * 32

    async def record(request):
        seen.append((request.method, str(request.url), (await request.aread()).decode()))
        raise httpx2.ConnectError("offline test")

    async def go():
        forum = upstream.Forum(ALICE)
        forum._http.event_hooks = {"request": [record]}
        try:
            for call in (
                forum.identity(), forum.thread_posts(9128, 1), forum.conversation(42, 2),
                forum.draft(code), forum.publication(code), forum.commit(code, token),
            ):
                with pytest.raises(errors.Failure):
                    await call
            for path in ("//other.test/x", "https://other.test/x", "../x", "nodes/?token=x", "x%2fy"):
                with pytest.raises(errors.Failure):
                    await forum._get(path)
        finally:
            await forum.aclose()

    anyio.run(go)
    base = "https://politsim.com/api/"
    assert seen == [
        ("GET", base + "politsim-mcp-identity/", ""),
        ("GET", base + "threads/9128/posts?page=1", ""),
        ("GET", base + "politsim-mcp-conversation/?conversation_id=42&page=2", ""),
        ("GET", base + f"politsim-mcp-drafts/?draft_id={code}", ""),
        ("GET", base + f"politsim-mcp-publish/?publish_id={code}", ""),
        ("POST", base + "politsim-mcp-publish-commit/", f"publish_id={code}&token={token}"),
    ]
