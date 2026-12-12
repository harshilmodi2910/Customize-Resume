"""Matching, fit score, missing skills, and selection."""

import pytest

from tailor import ROOT
from tailor.config import load_settings
from tailor.importer.docx_import import import_docx
from tailor.models import Decision, JobRequirements, MissingSkill
from tailor.pipeline.match import Matcher, fit
from tailor.pipeline.missing import industry_key, missing_skills
from tailor.pipeline.select import orphan_issues, place_approved, select
from tailor.validate.lexicon import Lexicon
from tests.fixtures.build_docx import build


@pytest.fixture(scope="module")
def lexicon():
    return Lexicon.load(ROOT / "config" / "tech_lexicon.txt")


@pytest.fixture(scope="module")
def master(tmp_path_factory, lexicon):
    path = build(tmp_path_factory.mktemp("m") / "r.docx")
    return import_docx(path, lexicon).master


@pytest.fixture
def req():
    return JobRequirements(
        tools=["Splunk", "Python", "Kubernetes"],
        frameworks=["PCI DSS"],
        skills=["incident triage"],
        keywords=["firewall"],
        industry="fintech",
    )


@pytest.fixture
def matcher(req, lexicon):
    return Matcher.from_requirements(req, lexicon)


def test_fit_score_and_keyword_lists(master, matcher):
    result = fit(master, matcher)
    assert set(result.matched) == {"Splunk", "Python", "incident triage", "firewall"}
    assert set(result.missing) == {"Kubernetes", "PCI DSS"}
    # 3.5 of 5.5 weighted points (keywords count half).
    assert result.score == pytest.approx(63.6, abs=0.1)
    assert result.coverage == pytest.approx(4 / 6, abs=0.01)


def test_missing_lists_jd_terms_and_industry_frameworks(master, matcher):
    frameworks = load_settings().frameworks()
    result = fit(master, matcher)
    items = missing_skills(master, matcher, result, "fintech", frameworks)
    by_term = {i.term: i for i in items}
    assert by_term["Kubernetes"].suggested_by == "jd" and by_term["Kubernetes"].kind == "tool"
    assert by_term["PCI DSS"].suggested_by == "jd"
    assert by_term["SOX"].suggested_by == "industry" and by_term["SOX"].kind == "framework"
    assert all(i.decision == Decision.pending for i in items)
    assert len([i for i in items if i.term == "PCI DSS"]) == 1  # not suggested twice


@pytest.mark.parametrize("word,key", [("Fintech", "finance"), ("hospital network", "healthcare"),
                                      ("federal agency", "government"), ("bakery", None)])
def test_industry_words_map_to_framework_sets(word, key):
    assert industry_key(word, load_settings().frameworks()) == key


def test_bullets_ordered_by_relevance_roles_by_date(master, matcher):
    sel = select(master, matcher, [])
    assert sel.role_ids == [r.source_id for r in master.roles]
    first_role = [b for b in sel.bullets if b.parent_id == master.roles[0].source_id]
    # The Splunk bullet and the Python + firewall bullet outrank the Nessus one.
    assert first_role[-1].original_text.startswith("Ran monthly Nessus")
    assert all(b.final_text == b.original_text for b in sel.bullets)


def test_skill_lines_ordered_with_soft_skills_last(master, matcher):
    sel = select(master, matcher, [])
    assert sel.skill_category_order[-1] == "Soft Skills"
    names = {s.source_id: s.name for s in master.skills}
    security = [names[i] for i in sel.skill_ids if i.startswith("skill.") and
                next(s for s in master.skills if s.source_id == i).category == "Security"]
    assert security[0] in ("Splunk", "SIEM & Log Analysis (Splunk, Wazuh)")


def test_skills_deduplicated_across_lines(tmp_path, lexicon):
    from tests.fixtures.build_docx import default_resume

    fake = default_resume()
    fake.skills.append(("Tools", "Splunk, Git"))
    m = import_docx(build(tmp_path / "r.docx", fake), lexicon).master
    sel = select(m, Matcher.from_requirements(JobRequirements(tools=["Splunk"]), lexicon), [])
    names = [next(s.name for s in m.skills if s.source_id == i) for i in sel.skill_ids]
    assert names.count("Splunk") == 1 and names.count("Git") == 1


def test_approved_items_get_a_category_pending_ones_do_not(master, matcher):
    reviews = [
        MissingSkill(term="PCI DSS", kind="framework", decision=Decision.approved),
        MissingSkill(term="Kubernetes", kind="tool", decision=Decision.pending),
    ]
    sel = select(master, matcher, reviews)
    assert reviews[0].category is not None
    assert reviews[1].category is None
    assert "PCI DSS" in sel.ranked_terms and "Kubernetes" not in sel.ranked_terms


def test_framework_goes_to_compliance_line_when_one_exists(master):
    m = master.model_copy(deep=True)
    m.order.skill_categories.insert(1, "Governance, Risk & Compliance")
    item = MissingSkill(term="SOX", kind="framework", decision=Decision.approved)
    assert place_approved(item, m) == "Governance, Risk & Compliance"


def test_orphan_skills_are_caught(master):
    reviews = [MissingSkill(term="Kubernetes", decision=Decision.rejected)]
    issues = orphan_issues(master, [master.skills[0].source_id, "skill.made-up"], reviews, ["Kubernetes"])
    assert len(issues) == 2 and all(i.code == "orphan_skill" for i in issues)
    assert orphan_issues(master, [master.skills[0].source_id], [], []) == []
