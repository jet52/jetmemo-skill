"""The table of delegated agents. Invented records in the transcript's shape."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "scripts"))
import provenance as V  # noqa: E402


def test_foreground_agents_are_listed_by_the_name_they_were_launched_with(tmp_path):
    rows = [
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Agent",
                                                       "input": {"description": "order", "prompt": "p"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1"}]},
         "toolUseResult": {"status": "completed", "agentId": "a", "agentType": "general-purpose", "prompt": "p",
                           "resolvedModel": "claude-x", "totalTokens": 1200, "totalToolUseCount": 3, "totalDurationMs": 5000}}]
    f = tmp_path / "t.jsonl"
    f.write_text("\n".join(map(json.dumps, rows)))
    got = V.collect_subagent_rows(f)
    assert [(r["pass"], r["model"], r["tokens"]) for r in got] == [("order", "claude-x", 1200)]


def test_every_way_a_background_agent_reports_back_is_read(tmp_path):
    def note(i, usage=True):
        u = "<usage><subagent_tokens>900</subagent_tokens><tool_uses>4</tool_uses><duration_ms>7000</duration_ms></usage>" if usage else ""
        return f"<task-notification>\n<task-id>{i}</task-id>\n<status>completed</status>{u}</task-notification>"
    def launch(i):
        return {"type": "user", "message": {"content": []}, "toolUseResult": {
            "isAsync": True, "status": "async_launched", "agentId": i, "description": f"job {i}", "resolvedModel": "claude-x"}}
    rows = [*map(launch, "abc"),
            {"type": "attachment", "attachment": {"prompt": note("a")}},
            {"type": "attachment", "attachment": {"prompt": note("a", usage=False)}},
            {"type": "user", "message": {"content": note("b")}},
            {"type": "queue-operation", "content": note("c")},
            {"type": "user", "message": {"content": "A file that quotes " + note("d")}}]
    f = tmp_path / "t.jsonl"
    f.write_text("\n".join(map(json.dumps, rows)))
    assert [(r["pass"], r["tokens"], r["tools"]) for r in V.collect_subagent_rows(f)] == [(f"job {i}", 900, 4) for i in "abc"]
