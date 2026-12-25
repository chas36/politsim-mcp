"""Optional features: off by default, exact scopes, and drafts that nothing here can publish."""

import json

import pytest
from fake_forum import ALICE, EXACT, FEATURE_KEY, OPTIONAL, USERS
from test_connector import TOOLS, failed, lab, start  # noqa: F401  (lab is a fixture)

READ = ["player_list_conversations", "player_read_conversation"]
FORUM = ["player_draft_thread", "player_draft_reply", "player_draft_post_edit"]
PRIVATE = ["player_draft_conversation", "player_draft_conversation_reply"]
STATUS = ["player_draft_status"]
FEATURES = {"conversation_read": READ, "forum_draft": FORUM + STATUS, "conversation_draft": PRIVATE + STATUS}
DRAFTS = [
    ("player_draft_thread", "thread", {"node_id": 10, "title": "Закон & <b>", "message": "Текст\nс [B]кодом[/B]"}),
    ("player_draft_reply", "thread_reply", {"thread_id": 100, "message": "Ответ"}),
    ("player_draft_post_edit", "post_edit", {"post_id": 1000, "message": "Новый текст"}),
    ("player_draft_conversation", "conversation", {"recipient_user_id": 2, "title": "Привет", "message": "Личное"}),
    ("player_draft_conversation_reply", "conversation_reply", {"conversation_id": 500, "message": "Да"}),
]


@pytest.fixture
def extended(lab):  # noqa: F811
    lab.extra = {"POLITSIM_MCP_PLAYER_FEATURES": ",".join(FEATURES)}
    return lab


def test_every_feature_adds_only_its_own_tools(lab):  # noqa: F811
    for feature, names in FEATURES.items():
        lab.extra = {"POLITSIM_MCP_PLAYER_FEATURES": feature}
        lab.forum.scopes = [f"politsim_mcp:{feature}"]
        others = sorted({name for tools in FEATURES.values() for name in tools} - set(names))
        tools, results = lab.session(FEATURE_KEY, ("player_whoami", {}), *[(name, {}) for name in others])
        assert [tool.name for tool in tools] == TOOLS + names
        assert results[0][1]["read_only"] is (feature == "conversation_read")
        for result in results[1:]:
            failed(result, "unknown_tool")
        for tool in tools:
            writes = tool.name.startswith("player_draft_") and tool.name != "player_draft_status"
            assert tool.annotations.read_only_hint is not writes and tool.annotations.destructive_hint is False
            assert "ublishes nothing" in tool.description or not writes
            assert not {"approve", "publish", "send", "confirm"} & set(tool.name.split("_"))


def test_scopes_must_match_the_setting_exactly(extended):
    for scopes in ([], OPTIONAL[:1], OPTIONAL[:2], [*OPTIONAL, "thread:write"], [*OPTIONAL, "conversation:write"]):
        extended.forum.scopes = scopes
        failed(extended.call(FEATURE_KEY, "player_list_nodes"), "credential_not_allowed")
    failed(extended.call(ALICE, "player_list_nodes"), "credential_not_allowed")  # a plain key with the setting
    extended.forum.scopes = OPTIONAL
    key = {"type": "user", "user_id": 1, "allow_all_scopes": False, "scopes": sorted([*EXACT, *OPTIONAL])}
    about = {"key": key, "me": USERS[1], "enabled": OPTIONAL}
    changes = [("me", {"is_admin": True}), ("me", {"is_super_admin": True}), ("me", {"is_banned": True})]
    changes += [("key", {"type": "super"}), ("key", {"allow_all_scopes": True}), ("key", {"user_id": 2})]
    steps = []
    for part, change in changes:
        answer = about | {part: about[part] | change}
        steps += [lambda answer=answer: setattr(extended.forum, "identity", answer), DRAFTS[1][::2]]
    for result in extended.session(FEATURE_KEY, *steps)[1]:
        failed(result, "credential_not_allowed")
    extended.forum.identity = about | {"enabled": None}
    failed(extended.call(FEATURE_KEY, "player_whoami"), "upstream_error")
    extended.forum.identity, extended.forum.installed = None, False
    failed(extended.call(FEATURE_KEY, "player_whoami"), "not_ready")
    assert set(extended.routes()) == {"politsim-mcp-player"} and extended.forum.drafts == {}


def test_feature_switched_off_on_the_forum(extended):
    extended.forum.enabled = []
    steps = [(READ[0], {}), (READ[1], {"conversation_id": 500}), *[draft[::2] for draft in DRAFTS]]
    results = extended.session(FEATURE_KEY, ("player_list_nodes", {}), *steps)[1]
    assert results[0][0] is False
    for result in results[1:]:
        failed(result, "feature_off")
    assert set(extended.routes()) == {"politsim-mcp-player", "nodes"}


def test_conversations(extended):
    results = extended.session(
        FEATURE_KEY,
        ("player_list_conversations", {}),
        ("player_read_conversation", {"conversation_id": 500}),
        ("player_read_conversation", {"conversation_id": 501}),
        ("player_read_conversation", {"conversation_id": 500, "user_id": 2}),
        ("player_list_conversations", {"page": 26}),
    )[1]
    fields = {"conversation_id", "title", "user_id", "username", "start_date", "reply_count", "last_message_date"}
    assert [set(row) for row in results[0][1]["conversations"]] == [fields, fields]
    assert set(results[1][1]["messages"][0]) == {
        "message_id", "message_date", "user_id", "username", "message", "truncated"
    }  # fmt: skip
    failed(results[2], "not_available")
    failed(results[3], "invalid_arguments")
    failed(results[4], "invalid_arguments")
    shown = json.dumps(results, ensure_ascii=False) + extended.stderr.read_text()
    assert not [text for text in ("private@", "203.0.113", "must-not-leak") if text in shown]
    assert {request[0] for request in extended.forum.requests} == {"GET"}
    extended.forum.dm = "я" * 10_000
    messages = extended.call(FEATURE_KEY, "player_read_conversation", {"conversation_id": 500})[1]["messages"]
    assert sum(len(row["message"]) for row in messages) == 40_000 and messages[-1]["truncated"]


def test_draft_is_sent_once_as_written_and_not_published(extended):
    results = extended.session(FEATURE_KEY, *[draft[::2] for draft in DRAFTS])[1]
    for number, ((_, kind, args), (is_error, data)) in enumerate(zip(DRAFTS, results, strict=True), 1):
        draft_id = f"{number:032x}"
        assert (
            not is_error and data["published"] is False and data["state"] == "pending" and "НЕ опубл" in data["notice"]
        )
        assert data["approval_url"] == f"https://politsim.com/index.php?mcp-drafts/view&draft_id={draft_id}"
        stored = extended.forum.drafts[draft_id]["form"]
        assert stored == {"kind": kind} | {name: str(value) for name, value in args.items()}
    posts = [request for request in extended.forum.requests if request[0] != "GET"]
    assert [request[:2] for request in posts] == [("POST", "politsim-mcp-drafts")] * 5
    for _, _, query, headers in extended.forum.requests:
        assert "xf-api-user" not in {name.lower() for name in headers} and "api_bypass_permissions" not in query

    first = extended.forum.drafts[f"{1:032x}"]["draft"]
    ask = ("player_draft_status", {"draft_id": f"{1:032x}"})
    done = lambda: first.update(state="done", result_type="thread", result_id=77)  # noqa: E731
    lost = ("player_draft_status", {"draft_id": "f" * 32})
    waiting, finished, missing = extended.session(FEATURE_KEY, ask, done, ask, lost)[1]
    assert waiting[1]["published"] is False and finished[1]["published"] is True
    assert finished[1]["url"] == "https://politsim.com/index.php?threads/77/" and "approval_url" not in finished[1]
    failed(missing, "not_available")


def test_wrong_draft_arguments_never_reach_the_forum(extended):
    steps = []
    for tool, _, args in DRAFTS:
        number = next(iter(args))
        for change in (
            {"message": ""},
            {"message": " \n"},
            {"message": "x" * 50_001},
            {number: "10"},
            {number: [2, 3]},
        ):
            steps.append((tool, args | change))
        steps += [(tool, args | {extra: "x"}) for extra in ("publish", "attachment_key", "user_id")]
    steps += [(DRAFTS[0][0], DRAFTS[0][2] | {"title": title}) for title in ("", " ", "a\nb", "x" * 151)]
    steps += [
        ("player_draft_status", {"draft_id": value}) for value in ("", "../me", "A" * 32, "0" * 33, "0" * 32 + "\n")
    ]
    results = []
    for first in range(0, len(steps), 30):
        results += extended.session(FEATURE_KEY, *steps[first : first + 30])[1]
    for step, result in zip(steps, results, strict=True):
        assert result[0] and result[1].startswith("invalid_arguments:"), step
    assert extended.forum.requests == []


def test_refusals_and_unclear_answers_are_not_repeated(extended):
    good = {"draft_id": "0" * 32, "kind": "thread_reply", "state": "pending", "expires_at": 1, "result_type": ""}
    good |= {"result_id": 0}
    cases = [(status, b"{}", code) for status, code in [
        (400, "invalid_arguments"), (403, "credential_not_allowed"), (404, "not_available"), (429, "draft_limit"),
        (401, "credential_rejected"), (500, "draft_uncertain"), (302, "draft_uncertain"),
    ]]  # fmt: skip
    for change in (
        {"draft_id": "../x"},
        {"state": "done"},
        {"kind": "thread"},
        {"expires_at": "1"},
        {"result_type": "x"},
    ):
        cases.append((200, json.dumps({"draft": good | change}).encode(), "draft_uncertain"))
    cases += [(200, b"{}", "draft_uncertain"), (200, b"garbage", "draft_uncertain")]
    steps = []
    for status, body, _ in cases:
        answer = {"politsim-mcp-drafts": (status, body, {"Location": "/index.php?api/nodes/"})}
        steps += [lambda answer=answer: setattr(extended.forum, "fail", answer), DRAFTS[1][::2]]
    for case, result in zip(cases, extended.session(FEATURE_KEY, *steps)[1], strict=True):
        assert result[0] and result[1].startswith(case[2] + ":"), (case, result)
    assert extended.routes().count("politsim-mcp-drafts") == len(cases)


def test_setting_is_strict(lab):  # noqa: F811
    good = lab.env(FEATURE_KEY)
    for value in ("all", "forum_draft,forum_draft", "conversation_read,", "Forum_draft", "thread:write"):
        result = start(good | {"POLITSIM_MCP_PLAYER_FEATURES": value})
        assert result.returncode == 1 and "POLITSIM_MCP_PLAYER_FEATURES may list only" in result.stderr
    assert start(good | {"POLITSIM_MCP_PLAYER_FEATURES": " "}).returncode == 0
