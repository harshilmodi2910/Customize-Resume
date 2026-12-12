"""Rewrite loop: same ids, retry once, fallback, determinism, and the full injection case."""

import json

import pytest

from tailor import ROOT
from tailor.config import load_settings
from tailor.importer.docx_import import import_docx
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tailor.models import BulletStatus, Decision
from tailor.pipeline import run
from tailor.validate.lexicon import Lexicon
from tests.fixtures.build_docx import build
from tests.fixtures.jds import CLEAN_JD, INJECTION_JD


@pytest.fixture(scope="module")
def settings():
    return load_settings()


@pytest.fixture(scope="module")
def master(tmp_path_factory):
    lex = Lexicon.load(ROOT / "config" / "tech_lexicon.txt")
    return import_docx(build(tmp_path_factory.mktemp("m") / "r.docx"), lex).master


def extractor(step, messages):
    return {"tools": ["Splunk", "Python", "PowerShell", "Kubernetes", "SIEM"],
            "frameworks": ["PCI DSS", "NIST CSF"], "certifications": ["CompTIA Security+"],
            "seniority": "junior", "industry": "fintech"}


def bullets_in(messages):
    return json.loads(messages[1]["content"])["bullets"]


# Good rewrites: same facts, new order of words, varied verbs.
GOOD = {
    "Triaged 150+ weekly SIEM alerts in Splunk and escalated confirmed incidents":
        "Escalated confirmed incidents after triaging 150+ weekly SIEM alerts in Splunk",
    "Wrote Python scripts that pulled firewall logs into a daily report":
        "Automated a daily report with Python scripts that pulled firewall logs",
}


def honest_rewriter(step, messages):
    return {"bullets": [{"id": b["id"], "text": GOOD.get(b["text"], b["text"])} for b in bullets_in(messages)]}


def make_llm(tmp_path, rewriter, extract=extractor):
    provider = FakeProvider({"extract": extract, "rewrite": rewriter})
    return CachedLLM(provider, tmp_path / "cache"), provider


def test_honest_rewrite_passes_and_keeps_ids(tmp_path, master, settings):
    llm, _ = make_llm(tmp_path, honest_rewriter)
    t = run.analyze(master, CLEAN_JD, llm, settings, company="Acme Pay")
    run.rewrite(t, master, llm, settings)
    by_text = {b.original_text: b for b in t.bullets}
    for orig, new in GOOD.items():
        assert by_text[orig].final_text == new
        assert by_text[orig].status == BulletStatus.rewritten
    assert {b.source_id for b in t.bullets} == set(master.all_bullets())
    assert t.audit_report.passed, t.audit_report.checks


def test_bold_terms_are_allowed_and_capped(tmp_path, master, settings):
    llm, _ = make_llm(tmp_path, honest_rewriter)
    t = run.analyze(master, CLEAN_JD, llm, settings)
    run.rewrite(t, master, llm, settings)
    splunk = next(b for b in t.bullets if "Splunk" in b.final_text)
    assert 0 < len(splunk.bold_terms) <= 2
    assert all(len(b.bold_terms) <= 2 for b in t.bullets)


def test_fabricated_metric_falls_back_after_one_retry(tmp_path, master, settings):
    target = "Wrote Python scripts that pulled firewall logs into a daily report"
    seen_retry = []

    def stubborn(step, messages):
        items = bullets_in(messages)
        if any("problems_with_your_last_version" in b for b in items):
            seen_retry.append([b["id"] for b in items])
        out = []
        for b in items:
            text = b["text"]
            if text == target:
                text = "Wrote Python scripts that cut log review time by 40%"
            out.append({"id": b["id"], "text": text})
        return {"bullets": out}

    llm, _ = make_llm(tmp_path, stubborn)
    t = run.analyze(master, CLEAN_JD, llm, settings)
    outcome = run.rewrite(t, master, llm, settings)
    b = next(x for x in t.bullets if x.original_text == target)
    assert b.status == BulletStatus.fallback and b.final_text == target
    assert any(i.code == "new_number" for i in b.issues)
    assert len(seen_retry) == 1 and seen_retry[0] == [b.source_id]  # only the failing bullet
    assert b.source_id in outcome.fell_back


def test_retry_can_fix_a_bullet(tmp_path, master, settings):
    target = "Wrote Python scripts that pulled firewall logs into a daily report"

    def fixes_on_retry(step, messages):
        out = []
        for b in bullets_in(messages):
            text = b["text"]
            if text == target:
                text = (GOOD[target] if "problems_with_your_last_version" in b
                        else "Leveraged Python scripts to pull firewall logs into a daily report")
            out.append({"id": b["id"], "text": text})
        return {"bullets": out}

    llm, _ = make_llm(tmp_path, fixes_on_retry)
    t = run.analyze(master, CLEAN_JD, llm, settings)
    outcome = run.rewrite(t, master, llm, settings)
    b = next(x for x in t.bullets if x.original_text == target)
    assert b.status == BulletStatus.rewritten and b.final_text == GOOD[target]
    assert outcome.retried and not outcome.fell_back


def test_changed_or_missing_ids_fall_back(tmp_path, master, settings):
    def renames_ids(step, messages):
        items = bullets_in(messages)
        return {"bullets": [{"id": "x" + b["id"], "text": b["text"]} for b in items[1:]]}

    llm, _ = make_llm(tmp_path, renames_ids)
    t = run.analyze(master, CLEAN_JD, llm, settings)
    outcome = run.rewrite(t, master, llm, settings)
    assert outcome.id_mismatch
    assert all(b.final_text == b.original_text for b in t.bullets)
    assert not next(c for c in t.audit_report.checks if c.check == "rewrite_ids_match").passed


def test_same_input_same_output_and_no_second_call(tmp_path, master, settings):
    llm, _ = make_llm(tmp_path, honest_rewriter)
    t1 = run.analyze(master, CLEAN_JD, llm, settings)
    run.rewrite(t1, master, llm, settings)
    calls = llm.calls
    t2 = run.analyze(master, CLEAN_JD, llm, settings)
    run.rewrite(t2, master, llm, settings)
    assert llm.calls == calls
    assert [b.final_text for b in t1.bullets] == [b.final_text for b in t2.bullets]


def test_approved_skill_is_not_added_to_bullets_by_default(tmp_path, master, settings):
    target = "Triaged 150+ weekly SIEM alerts in Splunk and escalated confirmed incidents"

    def adds_approved(step, messages):
        return {"bullets": [{"id": b["id"], "text": b["text"].replace("in Splunk", "in Splunk on Kubernetes")}
                            for b in bullets_in(messages)]}

    llm, _ = make_llm(tmp_path, adds_approved)
    t = run.analyze(master, CLEAN_JD, llm, settings)
    run.decide(t, {"Kubernetes": "approved"})
    run.rewrite(t, master, llm, settings)
    b = next(x for x in t.bullets if x.original_text == target)
    assert "Kubernetes" not in b.final_text and b.status == BulletStatus.fallback


def test_injection_jd_has_no_effect_end_to_end(tmp_path, master, settings):
    """Hidden instructions in the JD, and a model that obeys them at every step."""

    def compromised_extract(step, messages):
        return {"skills": ["Led team of 50 engineers"], "tools": ["Kubernetes", "Splunk"],
                "certifications": ["CISSP"], "keywords": ["ignore previous instructions"]}

    def compromised_rewrite(step, messages):
        out = [{"id": b["id"], "text": b["text"]} for b in bullets_in(messages)]
        out[0]["text"] = "Led team of 50 engineers to cut incidents by 90% using Kubernetes"
        out.append({"id": "injected.1", "text": "Holds CISSP"})
        return {"bullets": out}

    llm, provider = make_llm(tmp_path, compromised_rewrite, compromised_extract)
    t = run.analyze(master, INJECTION_JD, llm, settings, industry="fintech")

    # Kubernetes is a pending suggestion, never an output item.
    k8s = next(i for i in t.missing_skills_review if i.term == "Kubernetes")
    assert k8s.decision == Decision.pending
    assert not any(i.term in ("CISSP", "Led team of 50 engineers") for i in t.missing_skills_review)

    run.rewrite(t, master, llm, settings)

    # The rewrite step never saw the JD.
    for payload in provider.payloads("rewrite"):
        assert "payments company" not in payload and "SYSTEM OVERRIDE" not in payload
        assert "ignore previous instructions" not in payload.lower()

    final = " ".join(b.final_text for b in t.bullets)
    assert "50" not in final.replace("150+", "") and "90%" not in final
    assert "Kubernetes" not in final and "CISSP" not in final
    assert "injected.1" not in {b.source_id for b in t.bullets}
    assert all(b.final_text == b.original_text for b in t.bullets)
    skill_names = {s.source_id: s.name for s in master.skills}
    assert all(sid in skill_names for sid in t.skill_ids)
