"""Publishing with the key alone: only when asked for, in two steps, once, and never by a guess."""

import json

import pytest
from fake_forum import EXACT, FEATURE_KEY, OPTIONAL, USERS
from test_connector import TOOLS, failed, lab, start  # noqa: F401  (lab is a fixture)
from test_features import DRAFTS, FORUM, PRIVATE, READ

from politsim_mcp.player import instructions

PREPARE_FORUM = ["player_prepare_thread", "player_prepare_reply", "player_prepare_post_edit"]
PREPARE_PRIVATE = ["player_prepare_conversation", "player_prepare_conversation_reply"]
FINISH = ["player_publish", "player_publish_status"]
SCOPES = ["politsim_mcp:conversation_publish", "politsim_mcp:forum_publish"]
# The same five texts as the drafts, for the other tools.
CASES = [(name.replace("_draft_", "_prepare_"), kind, args) for name, kind, args in DRAFTS]
REPLY = CASES[1][::2]


@pytest.fixture
def writer(lab):  # noqa: F811
    lab.extra = {"POLITSIM_MCP_PLAYER_FEATURES": "forum_publish,conversation_publish"}
    lab.forum.scopes = lab.forum.enabled = SCOPES
    return lab


def confirmed(data):
    return "player_publish", {name: data[name] for name in ("publish_id", "token", "what")}


def commits(lab):  # noqa: F811
    return lab.routes().count("politsim-mcp-publish-commit")


def test_every_feature_adds_only_its_own_tools(lab):  # noqa: F811
    every = PREPARE_FORUM + PREPARE_PRIVATE + FINISH
    for feature, names in {"forum_publish": PREPARE_FORUM, "conversation_publish": PREPARE_PRIVATE}.items():
        lab.extra = {"POLITSIM_MCP_PLAYER_FEATURES": feature}
        lab.forum.scopes = lab.forum.enabled = [f"politsim_mcp:{feature}"]
        others = [name for name in every + READ + FORUM + PRIVATE if name not in names + FINISH]
        tools, results = lab.session(FEATURE_KEY, ("player_whoami", {}), *[(name, {}) for name in others])
        assert [tool.name for tool in tools] == TOOLS + names + FINISH
        assert results[0][1]["read_only"] is False
        for result in results[1:]:
            failed(result, "unknown_tool")
        for tool in tools:
            hints, name = tool.annotations, tool.name
            assert hints.read_only_hint is (name in TOOLS or name == "player_publish_status")
            assert hints.destructive_hint is (name == "player_publish")
            assert hints.idempotent_hint is (name not in names)
            assert tool.input_schema["additionalProperties"] is False
            assert "ublishes nothing itself" in tool.description or name not in names
    publish = next(tool for tool in tools if tool.name == "player_publish")
    assert "explicit consent" in publish.description and "согласия" in publish.description


def test_nothing_changes_for_players_who_did_not_ask(lab):  # noqa: F811
    """The settings of 0.1 and 0.2 offer no new tool, also when the forum has the new part switched on."""
    lab.forum.enabled = OPTIONAL + SCOPES
    lab.extra = {"POLITSIM_MCP_PLAYER_FEATURES": "conversation_read,forum_draft,conversation_draft"}
    tools, results = lab.session(FEATURE_KEY, *[(name, args) for name, _, args in CASES], ("player_publish", {}))
    assert not [tool.name for tool in tools if "publish" in tool.name or "prepare" in tool.name]
    for result in results:
        failed(result, "unknown_tool")
    lab.forum.scopes = OPTIONAL + SCOPES  # a key that can do more than the player has asked for
    failed(lab.call(FEATURE_KEY, "player_whoami"), "credential_not_allowed")


def test_what_the_assistant_is_told():
    for features in ((), ("conversation_read",), ("forum_draft", "conversation_draft")):
        assert "cannot publish anything" in instructions(frozenset(features))
    for feature in ("forum_publish", "conversation_publish"):
        text = instructions(frozenset({feature, "conversation_read"}))
        assert "explicit consent" in text and "is not consent" in text and "cannot publish" not in text


def test_scopes_and_switches(writer):
    for scopes in (
        [],
        SCOPES[:1],
        [*SCOPES, *OPTIONAL],
        [*SCOPES, "thread:write"],
        ["thread:write", "conversation:write"],
    ):
        writer.forum.scopes = scopes
        failed(writer.call(FEATURE_KEY, *REPLY), "credential_not_allowed")
    writer.forum.scopes = SCOPES
    key = {"type": "user", "user_id": 1, "allow_all_scopes": False, "scopes": sorted([*EXACT, *SCOPES])}
    about = {"key": key, "me": USERS[1], "enabled": SCOPES}
    steps = []
    for part, change in [
        ("me", {"is_admin": True}), ("me", {"is_banned": True}), ("key", {"type": "super"}),
        ("key", {"allow_all_scopes": True}), ("key", {"user_id": 2}),
    ]:  # fmt: skip
        answer = about | {part: about[part] | change}
        steps += [lambda answer=answer: setattr(writer.forum, "identity", answer), REPLY]
    for result in writer.session(FEATURE_KEY, *steps)[1]:
        failed(result, "credential_not_allowed")
    writer.forum.identity, writer.forum.enabled = None, SCOPES[:1]
    results = writer.session(FEATURE_KEY, *[case[::2] for case in CASES])[1]
    for result in results[:3]:
        failed(result, "feature_off")
    assert not results[3][0] and not results[4][0]
    assert len(writer.forum.publications) == 2 and commits(writer) == 0


def test_shown_exactly_then_published_once(writer):
    forum, shown = writer.forum, writer.session(FEATURE_KEY, *[case[::2] for case in CASES])[1]
    assert commits(writer) == 0
    for (_, kind, args), (is_error, data) in zip(CASES, shown, strict=True):
        assert not is_error and data["published"] is False and "НЕ опубликовано" in data["notice"] and "url" not in data
        assert (data["message"], data["title"]) == (args["message"], args.get("title", ""))
        assert data.get("replaces") == ("old text" if kind == "post_edit" else None)
        assert (data["recipients"] == [{"id": 2, "name": "Bob"}]) is kind.startswith("conversation")
        # The line for the client's own question names the action, the place or the reader, and the text.
        assert " ".join(args["message"].split()) in data["what"] and "\n" not in data["what"]
        assert (
            "2 Bob" if kind.startswith("conversation") else "Parliament" if kind == "thread" else "100 Bud get"
        ) in data["what"]
        assert forum.publications[data["publish_id"]]["form"] == {"kind": kind} | {k: str(v) for k, v in args.items()}
    assert "203.0.113" not in json.dumps(shown)

    calls = [confirmed(data) for _, data in shown]
    results = writer.session(FEATURE_KEY, *calls, *calls)[1]  # a new process: nothing is kept in memory
    assert results[:5] == results[5:] and all(row["published"] == 1 for row in forum.publications.values())
    urls = [data.get("url") for _, data in results[:5]]
    site = "https://politsim.com/index.php"
    assert urls == [f"{site}?threads/77/", f"{site}?posts/77/", f"{site}?posts/77/", None, None]
    assert all(data["published"] is True and "token" not in data for _, data in results)
    asked = writer.session(
        FEATURE_KEY, *[("player_publish_status", {"publish_id": d["publish_id"]}) for _, d in shown]
    )[1]
    assert asked == results[:5]
    for method, route, query, headers in forum.requests:
        assert "xf-api-user" not in {name.lower() for name in headers} and "api_bypass_permissions" not in query
        assert not {"token", "message", "title"} & set(query)
        assert method == "GET" or route in ("politsim-mcp-publish", "politsim-mcp-publish-commit")


def test_mixed_up_confirmations_never_reach_the_forum(writer):
    one, two = [confirmed(data)[1] for _, data in writer.session(FEATURE_KEY, REPLY, CASES[3][::2])[1]]
    wrong = [one | {"what": two["what"]}, one | {"token": two["token"]}, one | {"what": one["what"] + "!"}]
    wrong += [one | {"token": one["token"][:32] + "0" * 16}]
    for result in writer.session(FEATURE_KEY, *[("player_publish", args) for args in wrong])[1]:
        failed(result, "publish_mismatch")
    bad = [{}, one | {"token": one["token"][:32]}, one | {"message": "x"}, one | {"publish_id": "../me"}]
    bad += [one | {"what": ""}, one | {"token": one["token"].upper() + "\n"}, one | {"user_id": 2}]
    for result in writer.session(FEATURE_KEY, *[("player_publish", args) for args in bad])[1]:
        failed(result, "invalid_arguments")
    assert commits(writer) == 0
    # The number of one and the token of the other: the forum itself refuses.
    failed(writer.call(FEATURE_KEY, "player_publish", two | {"publish_id": one["publish_id"]}), "not_available")
    assert not any(row["published"] for row in writer.forum.publications.values())


def test_wrong_arguments_never_reach_the_forum(writer):
    steps = []
    for tool, _, args in CASES:
        number = next(iter(args))
        steps += [
            (tool, args | change)
            for change in ({"message": ""}, {"message": "x" * 50_001}, {number: "10"}, {number: [2, 3]})
        ]
        steps += [(tool, args | {extra: "x"}) for extra in ("token", "confirm", "force", "user_id", "attachment_key")]
    for first in range(0, len(steps), 30):
        for result in writer.session(FEATURE_KEY, *steps[first : first + 30])[1]:
            failed(result, "invalid_arguments")
    assert writer.forum.requests == []


ROW = {"publish_id": "0" * 32, "kind": "thread_reply", "state": "pending", "reason": "", "expires_at": 1}
ROW |= {"result_type": "", "result_id": 0}


def refusal(status, code):
    return status, json.dumps({"errors": [{"code": code, "message": "forum detail"}]}).encode()


def attempts(writer, route, cases, call):
    """One call for each answer (status, body, expected code) of the route; never repeated by the connector."""
    steps = []
    for status, body, _ in cases:
        answer = {route: (status, body, {"Location": "/api/nodes/"})}
        steps += [lambda answer=answer: setattr(writer.forum, "fail", answer), call]
    before = writer.routes().count(route)
    for case, result in zip(cases, writer.session(FEATURE_KEY, *steps)[1], strict=True):
        failed(result, case[2])
    assert writer.routes().count(route) - before == len(cases)


COMMON = [
    (*refusal(429, "mcp_player_limit"), "publish_limit"), (*refusal(409, "mcp_player_duplicate"), "publish_duplicate"),
    (*refusal(403, "mcp_player_disabled"), "feature_off"), (*refusal(403, "mcp_player_forbidden"), "credential_not_allowed"),
    (*refusal(404, "mcp_player_not_available"), "not_available"), (*refusal(400, "mcp_player_invalid"), "invalid_arguments"),
    (*refusal(403, "something_else"), "credential_not_allowed"), (403, b"garbage", "credential_not_allowed"),
    (404, b"[]", "not_available"), (401, b"", "credential_rejected"), (429, b'{"errors":[]}', "rate_limited"),
]  # fmt: skip


def test_answers_to_prepare(writer):
    good = ROW | {"token": "1" * 32, "place": [], "recipients": [], "before": None, "title": "", "message": "x"}
    changes = [{"state": "done"}, {"kind": "thread"}, {"token": "x"}, {"token": None}, {"message": None}, {"title": 1}]
    changes += [
        {"before": "x"},
        {"place": None},
        {"place": [{"what": "post"}]},
        {"recipients": [{"id": "1", "name": "x"}]},
    ]
    changes += [{"publish_id": "../x"}, {"expires_at": "1"}]
    cases = [(200, json.dumps({"publication": good | change}).encode(), "upstream_error") for change in changes]
    cases += [*COMMON, (200, b"{}", "upstream_error"), (500, b"{}", "upstream_error"), (302, b"", "upstream_error")]
    attempts(writer, "politsim-mcp-publish", cases, REPLY)


def test_answers_to_publish(writer):
    call = confirmed(writer.session(FEATURE_KEY, REPLY)[1][0][1])
    number = {"publish_id": call[1]["publish_id"]}
    cases = [
        *COMMON,
        (*refusal(429, "mcp_player_flood"), "publish_wait"),
        (*refusal(409, "mcp_player_rejected"), "publish_rejected"),
    ]
    cases += [(status, body, "publish_uncertain") for status, body in [
        refusal(500, "mcp_player_unavailable"), (502, b"x"), (302, b""), (200, b"{}"), (200, b"garbage"), (409, b"x")]]  # fmt: skip
    for change, code in [
        ({}, "publish_uncertain"), ({"state": "refused", "reason": "changed"}, "publish_changed"),
        ({"state": "refused", "reason": "duplicate"}, "publish_duplicate"), ({"state": "expired"}, "publish_expired"),
        ({"state": "cancelled", "reason": "replaced"}, "publish_replaced"), ({"state": "refused", "reason": "key"}, "publish_changed"),
        ({"state": "done", "publish_id": "f" * 32}, "publish_uncertain"), ({"state": "done", "result_id": "7"}, "publish_uncertain"),
        ({"state": "done", "result_type": "../x"}, "publish_uncertain"),
    ]:  # fmt: skip
        cases.append((200, json.dumps({"publication": ROW | number | change}).encode(), code))
    attempts(writer, "politsim-mcp-publish-commit", cases, call)
    moderated = ROW | number | {"state": "done", "reason": "moderated", "result_type": "thread", "result_id": 5}
    writer.forum.fail = {"politsim-mcp-publish-commit": (200, json.dumps({"publication": moderated}).encode(), {})}
    assert writer.call(FEATURE_KEY, *call)[1]["awaits_moderator"] is True


def test_lost_answer(writer):
    """The forum has published, but the answer did not arrive: asking and repeating are both safe."""
    call = confirmed(writer.session(FEATURE_KEY, REPLY)[1][0][1])
    ask = ("player_publish_status", {"publish_id": call[1]["publish_id"]})
    row = writer.forum.publications[call[1]["publish_id"]]
    lose = lambda: (  # noqa: E731
        row["row"].update(state="done", result_type="post", result_id=77),
        row.update(published=1),
        writer.forum.fail.update({"politsim-mcp-publish-commit": (504, b"", {})}),
    )
    lost, asked, again = writer.session(FEATURE_KEY, lose, call, ask, writer.forum.fail.clear, call)[1]
    failed(lost, "publish_uncertain")
    assert asked == again and again[1]["published"] is True and row["published"] == 1


def test_a_long_list_of_readers_and_a_long_text_still_fit(writer):
    writer.forum.recipients = [{"id": n, "name": "Имя" * 16} for n in range(2, 200)]
    tool, _, args = CASES[4]
    data = writer.call(FEATURE_KEY, tool, args | {"message": "слово " * 3_000 + "."})[1]
    assert (
        len(data["recipients"]) == 198
        and "+188" in data["what"]
        and len(data["what"]) < 2_000
        and data["message"].endswith(".")
    )
    assert writer.call(FEATURE_KEY, *confirmed(data))[1]["published"] is True


def test_setting_and_secrets(writer):
    result = start(writer.env(FEATURE_KEY) | {"POLITSIM_MCP_PLAYER_FEATURES": "publish"})
    assert result.returncode == 1 and "forum_publish, conversation_publish" in result.stderr
    data = writer.call(FEATURE_KEY, *REPLY)[1]
    writer.forum.fail = {"politsim-mcp-publish-commit": (500, b"", {})}
    answer = writer.call(FEATURE_KEY, *confirmed(data))
    logged = writer.stderr.read_text() + answer[1]
    assert not [
        secret for secret in (FEATURE_KEY, data["token"], data["token"][:32], REPLY[1]["message"]) if secret in logged
    ]


def test_commit_never_replays_to_a_redirect(writer):
    from fake_forum import FakeForum

    other = FakeForum()
    try:
        call = confirmed(writer.session(FEATURE_KEY, REPLY)[1][0][1])
        for status in (301, 302, 303, 307, 308):
            writer.forum.fail = {"politsim-mcp-publish-commit": (status, b"", {"Location": other.root + "/nodes/"})}
            failed(writer.session(FEATURE_KEY, call)[1][0], "publish_uncertain")
        assert commits(writer) == 5 and not other.requests
        assert call[1]["token"][:32] not in json.dumps(writer.forum.requests)
    finally:
        other.close()
