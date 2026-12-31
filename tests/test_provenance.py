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
