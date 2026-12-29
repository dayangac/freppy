import json
import os
import stat

import pytest

from freppy.features.workers.answers import NotStrict, strict, without_nulls
from freppy.features.workers.codex import CodexCliWorker
from freppy.interfaces import WorkerError
from freppy.review.schema import errors

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "integer"}, "note": {"type": "string", "default": ""}},
    "required": ["answer"],
    "additionalProperties": False,
}


def events(text='{"answer": 5, "note": null}', *more):
    done = {"type": "agent_message", "text": text}
    used = {"input_tokens": 50, "cached_input_tokens": 9, "output_tokens": 7}
    found = [
        *more,
        {"type": "item.completed", "item": done},
        {"type": "turn.completed", "usage": used},
    ]
    return "\n".join(json.dumps(e) for e in found)


@pytest.fixture
def cli(tmp_path):
    def build(out, code=0):
        exe = tmp_path / "codex"
        exe.write_text(
            f"""#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
shape = open(argv[argv.index("--output-schema") + 1]).read() if "--output-schema" in argv else None
with open({str(tmp_path / "log")!r}, "a") as f:
    f.write(json.dumps(dict(argv=argv, stdin=sys.stdin.read(), env=sorted(os.environ),
                            files=os.listdir(), shape=shape)) + "\\n")
print({out!r})
sys.exit({code})
"""
        )
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        return str(exe)

    build.calls = lambda: [json.loads(x) for x in (tmp_path / "log").read_text().splitlines()]
    return build


async def test_the_call_has_no_tools_no_writing_and_no_foreign_settings(cli, monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "x")
    monkeypatch.setenv("CODEX_API_KEY", "y")
    reply = await CodexCliWorker("m", executable=cli(events())).run("the $(prompt)", SCHEMA)
    assert reply.data == {"answer": 5}
    assert reply.usage.model_dump() == {
        "input_tokens": 50, "output_tokens": 7, "cost_usd": 0, "calls": 1, "unpriced": 1,
    }  # fmt: skip
    [call] = cli.calls()
    argv = call["argv"]
    assert call["stdin"] == "the $(prompt)"
    assert not any("$(prompt)" in a for a in argv)
    assert {"--ephemeral", "--ignore-user-config", "--ignore-rules"} <= set(argv)
    off = {argv[i + 1] for i, a in enumerate(argv) if a == "--disable"}
    assert {"shell_tool", "unified_exec", "apps", "plugins", "hooks", "view_image"} <= off
    given = {argv[i + 1] for i, a in enumerate(argv) if a == "-c"}
    assert {'approval_policy="never"', 'web_search="disabled"', "project_doc_max_bytes=0"} <= given
    assert not any("dangerously" in a or "full-access" in a or "workspace-write" in a for a in argv)
    assert "AWS_SECRET_ACCESS_KEY" not in call["env"]
    assert "CODEX_API_KEY" in call["env"]
    assert call["files"] == []


async def test_a_used_tool_spoils_the_answer(cli):
    for kind in ("command_execution", "file_change", "mcp_tool_call", "web_search", "new_thing"):
        used = {"type": "item.started", "item": {"type": kind}}
        with pytest.raises(WorkerError, match="used a tool") as e:
            await CodexCliWorker("m", executable=cli(events("{}", used))).run("p", SCHEMA)
        assert e.value.usage.input_tokens == 50


async def test_a_wrong_answer_is_asked_for_again_once(cli):
    with pytest.raises(WorkerError, match="must be integer") as e:
        await CodexCliWorker("m", executable=cli(events('{"answer": "x"}'))).run("p", SCHEMA)
    assert e.value.usage.calls == e.value.usage.unpriced == 2
    assert "must be integer" in cli.calls()[1]["stdin"]


async def test_its_own_error_is_told_and_not_repeated(cli):
    out = json.dumps({"type": "turn.failed", "error": {"message": "usage limit reached"}})
    with pytest.raises(WorkerError, match="usage limit reached"):
        await CodexCliWorker("m", executable=cli(out, 1)).run("p", SCHEMA)
    assert len(cli.calls()) == 1
    with pytest.raises(WorkerError, match="not installed"):
        await CodexCliWorker("m", executable="no-such-program").run("p", SCHEMA)


async def test_a_free_map_goes_into_the_text_instead_of_the_strict_schema(cli):
    schema = {
        "type": "object",
        "properties": {"m": {"type": "object", "additionalProperties": {"type": "integer"}}},
        "required": ["m"],
    }
    reply = await CodexCliWorker("m", executable=cli(events('{"m": {"a": 1}}'))).run("p", schema)
    assert reply.data == {"m": {"a": 1}}
    [call] = cli.calls()
    assert call["shape"] is None
    assert any("JSON schema" in a for a in call["argv"])


def test_strict_schema_and_the_way_back():
    schema = {
        "$defs": {"P": {"type": "object", "properties": {"x": {"type": "number", "minimum": 3}}}},
        "type": "object",
        "properties": {
            "p": {"$ref": "#/$defs/P"},
            "l": {"type": "array", "items": {"$ref": "#/$defs/P"}},
            "n": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
        },
        "required": ["p"],
        "additionalProperties": False,
    }
    made = strict(schema)
    assert made["required"] == ["p", "l", "n"]
    assert made["$defs"]["P"]["required"] == ["x"]
    assert "minimum" not in json.dumps(made)
    back = without_nulls({"p": {"x": None}, "l": [{"x": None}], "n": None}, schema)
    assert back == {"p": {}, "l": [{}], "n": None}
    assert errors(back, schema) == []
    with pytest.raises(NotStrict):
        strict({"type": "object", "properties": {"a": {}}})


def test_every_form_that_freppy_asks_for_can_be_sent():
    from pydantic import BaseModel

    from freppy.author import schemas
    from freppy.review import facts

    forms = [v for m in (schemas, facts) for v in vars(m).values()
             if isinstance(v, type) and issubclass(v, BaseModel) and v is not BaseModel]  # fmt: skip
    assert forms
    for form in forms:
        try:
            strict(form.model_json_schema())
        except NotStrict:
            pass


@pytest.mark.live
@pytest.mark.skipif("FREPPY_LIVE_CODEX" not in os.environ, reason="costs a call")
async def test_a_real_call():
    reply = await CodexCliWorker("gpt-5.6-luna").run("What is 2 + 3?", SCHEMA)
    assert reply.data["answer"] == 5
