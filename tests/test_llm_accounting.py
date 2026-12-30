"""LLM calls are counted, failures are visible, and the answer key never reaches the LLM."""
import json
from pathlib import Path

import httpx
import pytest

from sentinelqa.llm import providers
from sentinelqa.llm.providers import LLMProvider, OfflineProvider, OpenAIProvider, extract_json
from sentinelqa.pipeline import run_pipeline
from sentinelqa.report import to_markdown
from sentinelqa.sandbox import ExecutionPermit, LocalSandbox


def _openai(monkeypatch, *responses):
    """An OpenAI-compatible provider whose HTTP layer replays `responses`."""
    queue, sent = list(responses), []

    def post(url, headers, json, timeout):
        sent.append(json)
        r = queue.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setattr(providers.httpx, "post", post)
    monkeypatch.setattr(providers.time, "sleep", lambda s: None)
    return OpenAIProvider("m"), sent


def _reply(content, finish="stop"):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": finish}],
                                     "usage": {"prompt_tokens": 10, "completion_tokens": 5}})


def test_counts_ok_unusable_and_failed(monkeypatch):
    p, _ = _openai(monkeypatch, _reply('{"a": 1}'), _reply("sorry"), _reply("", "length"),
                   httpx.Response(401, text="bad key"))
    assert [p.complete_json("s", "u", purpose="fix") for _ in range(4)] == [{"a": 1}, None, None, None]
    s = p.stats.summary()
    assert (s["calls"], s["successful"], s["failed"], s["unusable_replies"]) == (4, 3, 1, 2)
    assert s["by_purpose"]["fix"] == {"calls": 4, "ok": 1, "unusable": 2, "failed": 1}
    assert (s["input_tokens"], s["output_tokens"]) == (30, 15)
    assert any("401" in e for e in s["errors"]) and any("token limit" in e for e in s["errors"])


def test_rate_limit_is_retried_but_daily_quota_is_reported(monkeypatch):
    p, sent = _openai(monkeypatch, httpx.Response(429, headers={"retry-after": "2"}), httpx.ConnectError("down"),
                      _reply("[]"), httpx.Response(429, headers={"retry-after": "3600"}, text="daily limit"))
    assert p.complete_json("s", "u") == []
    assert p.stats.retries == 2 and len(sent) == 3
    assert p.complete_json("s", "u") is None
    assert len(sent) == 4 and p.stats.summary()["failed"] == 1


def test_malformed_response_is_a_failure_not_a_crash(monkeypatch):
    p, _ = _openai(monkeypatch, httpx.Response(200, json={"error": "?"}), httpx.Response(200, text="<html>"))
    assert p.complete_json("s", "u") is None and p.complete_json("s", "u") is None
    assert p.stats.summary()["failed"] == 2


@pytest.mark.parametrize("text, expected", [
    ('Here: [{"line": 1}]', [{"line": 1}]),                                    # one-item list stays a list
    ('Two: [{"a": 1}, {"a": 2}] done', [{"a": 1}, {"a": 2}]),
    ('```json\n{"code": "x = \\"```\\""}\n```', {"code": 'x = "```"'}),        # fence inside a string
    ('<think>maybe {}</think>{"a": 1}', {"a": 1}),
    ("no json", None),
])
def test_extract_json(text, expected):
    assert extract_json(text) == expected


class RecordingLLM(LLMProvider):
    """Proposes a wrong fix for restock and a syntax error for shipping_cost."""
    name, model = "fake", "fake-1"

    def complete(self, system, user, max_tokens=2000):
        if "repair Python functions" in system:
            if "def restock" in user:
                return json.dumps({"fixed_function": "def restock(stock, sku, qty):\n    return {}"})
            return json.dumps({"fixed_function": "def shipping_cost(:"})
        if "pytest unit tests" in system:
            return json.dumps({"code": "import subprocess\ndef test_x(): pass"})
        return "[]"


@pytest.fixture(scope="module")
def llm_run(tmp_path_factory):
    from sentinelqa.learning import KnowledgeBase
    tmp = tmp_path_factory.mktemp("llm")
    out = tmp / "out"
    result = run_pipeline(Path(__file__).resolve().parents[1] / "demo_project", out, provider=RecordingLLM(), permit=ExecutionPermit("d", "t"),
                          sandbox=LocalSandbox(), kb=KnowledgeBase(tmp / "kb.json"))
    return result, out


def test_report_has_counts_and_rejected_suggestions(llm_run):
    result, out = llm_run
    llm = result["llm"]
    trace = [json.loads(line) for line in (out / "llm_trace.jsonl").read_text().splitlines()]
    assert llm["calls"] == llm["successful"] == len(trace) > 0 and llm["failed"] == 0
    reasons = {(s["kind"], s["symbol"].split("::")[1]): s["reason"] for s in llm["suggestions"] if not s["accepted"]}
    assert "test_restock_existing" in reasons[("fix", "restock")]  # rejected because it broke a passing test
    assert "not valid Python" in reasons[("fix", "shipping_cost")]
    assert "forbidden API: subprocess" in reasons[("tests", "add_tax")]
    md = to_markdown(result)
    assert f"**LLM calls:** {llm['calls']}" in md and "Rejected LLM suggestions" in md


def test_answer_key_is_never_sent_or_reachable(llm_run, demo_root):
    _, out = llm_run
    assert (demo_root / "KNOWN_DEFECTS.md").exists()
    assert not list(out.rglob("KNOWN_DEFECTS.md"))  # the tests the LLM writes cannot open it either
    trace = (out / "llm_trace.jsonl").read_text()
    assert "KNOWN_DEFECTS" not in trace and "Answer key" not in trace
    for row in (demo_root / "KNOWN_DEFECTS.md").read_text().splitlines():
        if row.startswith("| ") and row.split("|")[1].strip().isdigit():
            assert row.split("|")[4].strip() not in trace


def test_offline_run_reports_zero_calls(demo_root, tmp_path):
    r = run_pipeline(demo_root, tmp_path / "out", provider=OfflineProvider())
    assert r["llm"]["calls"] == 0 and "LLM calls:** 0" in to_markdown(r)


def test_cli_refuses_to_fall_back_silently(monkeypatch, demo_root, tmp_path):
    from sentinelqa.cli import main
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="not configured"):
        main(["analyze", str(demo_root), "--llm", "openai", "--out", str(tmp_path / "o")])
