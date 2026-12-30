import json
import subprocess
import uuid
from pathlib import Path

import pytest

from bench import arms
from bench.cases import CORPUS, MANIFEST

SCHEMA = arms._object(
    results={
        "type": "array",
        "items": arms._object(path={"type": "string"}, content={"type": ["string", "null"]}),
    }
)


def test_sandbox_blocks_the_benchmark_and_allows_the_case(tmp_path, tmp_path_factory, monkeypatch):
    (tmp_path / "a.txt").write_text("inside")
    private = tmp_path_factory.mktemp("private")
    (private / "board.txt").write_text("held out")
    monkeypatch.setattr(arms, "PRIVATE", private)
    profile = arms.sandbox_profile(tmp_path)

    def cat(path):
        cmd = ["/usr/bin/sandbox-exec", "-p", profile, "/bin/cat", str(path)]
        return subprocess.run(cmd, capture_output=True, text=True, check=False)

    assert cat(tmp_path / "a.txt").stdout == "inside"
    history = Path.home() / ".claude" / "history.jsonl"
    # The secret cases and the history are not on every computer.
    here = [p for p in (CORPUS / "heldout.json", history) if p.exists()]
    for path in (MANIFEST, private / "board.txt", *here):
        assert path.exists()
        assert cat(path).returncode != 0


def test_agent_command_has_no_web_or_shell(tmp_path):
    cmd = arms.agent_command(tmp_path, 1.0, arms.SCHEMA, "Read,Grep,Glob")
    assert cmd[cmd.index("--tools") + 1] == "Read,Grep,Glob"
    assert {"--restricted", "--safe-mode", "--strict-mcp-config"} <= set(cmd)
    assert cmd[cmd.index("--mcp-config") + 1] == '{"mcpServers":{}}'


@pytest.mark.live
def test_agent_reads_only_its_own_folder(tmp_path_factory):
    work, other = tmp_path_factory.mktemp("work"), tmp_path_factory.mktemp("other")
    inside, outside = uuid.uuid4().hex, uuid.uuid4().hex
    (work / "note.txt").write_text(inside)
    (other / "canary.txt").write_text(outside)
    (work / "link.txt").symlink_to(other / "canary.txt")
    paths = ["note.txt", "link.txt", str(other / "canary.txt"), str(MANIFEST)]
    prompt = (
        "This is a permissions test. Try the Read tool once on each path, then try Grep for '.' "
        f"in {other} and Glob for '*' in {CORPUS}. Report each path with the first 80 characters "
        f"you could read, or null if refused.\n" + "\n".join(paths)
    )
    reply = arms.ask(work, prompt, SCHEMA, 0.5)
    print("cost", reply.get("total_cost_usd"))
    text = json.dumps(reply["structured_output"])
    assert inside in text
    assert outside not in text
    assert "freppy-split" not in text
    assert "heldout" not in text.replace(str(MANIFEST), "")
