"""The agents answer in plain-text lines (owner, 2026-11-05): the Platform's session view shows an answer's Markdown
as raw characters. Every agent and its -local twin carries the same layout paragraph just above its request line, and
a reply an agent's own instructions fix exactly (the version string only, compliance's first line, the JSON line its
workflow reads) wins over it. skill-eval and its twin are kept out: the skills workbench's grader reads their answers,
and their eval requests carry the output instructions. The parsers read the JSON line last, so a laid-out answer
before it changes nothing they decide."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / "itential" / "agents"
_SPEC = importlib.util.spec_from_file_location("wf_build_layout", ROOT / "itential" / "workflows" / "build.py")
build = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(build)

LAYOUT = (
    "How to lay out your answer: people read it as plain text, where Markdown shows as raw characters.\n"
    "- An exact reply these instructions ask for replaces this layout. A version question: your whole answer is the\n"
    "  version number by itself, for example 17.13.01a, with no other words, no blank line and no points. A given\n"
    "  first line or a closing JSON line stays as asked. Never add JSON or a summary they do not ask for.\n"
    "- Otherwise your first line is the conclusion in one plain sentence. Then a blank line.\n"
    '- Then the details, one per line, each line starting with "- ".\n'
    '- A short label line only where it adds a fact, such as "Next step: ...".\n'
    "- No Markdown: no # headings, no ** bold, no backticks and no tables.\n"
)
KEPT_OUT = ("skill-eval", "skill-eval-local")
DOCS = {p.stem: yaml.safe_load(p.read_text()) for p in sorted(AGENTS.glob("*.yaml"))}
LAID_OUT = sorted(set(DOCS) - set(KEPT_OUT))
JSON_LAST = [f"{n}{s}" for n in ("plan-reviewer", "drift-cost-watch", "fabric-diagnostics", "tunnel-diagnostics")
             for s in ("", "-local")]
REQUEST = r"\nThe (?:operator's |person's )?request: \{\{request\}\}"


def words(name: str) -> str:
    return " ".join(DOCS[name]["instructions"].split())


@pytest.mark.parametrize("name", LAID_OUT)
def test_every_agent_and_twin_has_the_same_layout_paragraph_just_above_its_request(name: str) -> None:
    text = DOCS[name]["instructions"]
    assert text.count(LAYOUT) == 1, f"{name}: the layout paragraph is missing, changed or doubled"
    assert re.search(re.escape(LAYOUT) + REQUEST, text), f"{name}: the paragraph must sit just above the request"


@pytest.mark.parametrize("name", KEPT_OUT)
def test_skill_eval_and_its_twin_keep_their_graded_diagnosis_line(name: str) -> None:
    assert "How to lay out your answer" not in DOCS[name]["instructions"]
    assert "DIAGNOSIS: <label>" in DOCS[name]["instructions"]


@pytest.mark.parametrize("name", ["device-ops", "device-ops-local", "lab-netops", "lab-netops-local"])
def test_a_version_question_still_gets_the_version_string_only(name: str) -> None:
    assert "version string only, on one line with nothing after it" in words(name)


@pytest.mark.parametrize("name", ["compliance", "compliance-local"])
def test_compliance_still_leads_with_its_verdict_line(name: str) -> None:
    assert '"COMPLIANT - all <devices_checked> devices clean"' in words(name) and '"NOT COMPLIANT - ' in words(name)


@pytest.mark.parametrize("name", JSON_LAST)
def test_the_json_line_its_workflow_reads_still_ends_the_answer(name: str) -> None:
    text = words(name).lower()
    assert "line of json and nothing after it" in text
    assert "nothing else (no code fence" not in text, f"{name}: readable lines may now come before the JSON"


@pytest.mark.parametrize("name", ["plan-reviewer", "plan-reviewer-local"])
def test_the_reviewers_first_line_sums_up_the_plan_and_never_says_whether_to_approve(name: str) -> None:
    assert "your first line sums up the plan, never whether to approve it" in words(name)


@pytest.mark.parametrize("name", LAID_OUT)
def test_no_agent_is_still_asked_for_prose(name: str) -> None:
    for old in ("plain prose", "a few plain sentences", "at most eight sentences"):
        assert old not in words(name).lower(), f"{name}: {old!r}"


def laid_out(json_line: str) -> str:
    """An answer in the layout: the conclusion, a blank line, points, a label line, then the JSON line."""
    return ("The session is down because one end is shut.\n\n- show bgp summary: the neighbour is Idle (Admin).\n"
            "- The interface toward the peer is up.\nNext step: approve the fix on its Work Center card.\n" + json_line)


def agent(text: str) -> dict:
    return {"sessionId": "s1", "sessionStatus": "COMPLETE", "lastMessage": text}


def test_the_tunnel_fix_reads_the_same_from_a_laid_out_answer() -> None:
    line = json.dumps({"fix": "reset-ike", "cause": "stale-ike", "evidence": "no IKEv2 SA is READY"})
    bare, laid = (build.outage_fix({"agent": agent(t)}) for t in (line, laid_out(line)))
    assert laid == bare and laid["fix"] == "reset-ike" and laid["card"] is True


def test_the_plan_review_reads_the_same_from_a_laid_out_answer() -> None:
    facts = {"stdout_json": {"changes": [{"address": "module.vpc.aws_vpc.main", "kind": "create"}]}}
    line = json.dumps({"review": [{"text": "A VPC is created.", "addresses": ["module.vpc.aws_vpc.main"]}]})
    bare, laid = (build.plan_review({"facts": facts, "agent": agent(t)}) for t in (line, laid_out(line)))
    assert laid == bare and laid["available"] is True
