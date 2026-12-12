"""Validator tests. These were written before the validator itself.

The validator is plain code with no LLM. It decides whether a rewritten bullet
may be used, so these cases are the core of the no-fabrication guarantee.
"""

import pytest

from tailor import ROOT
from tailor.validate.bold import check_bold, choose_bold
from tailor.validate.facts import check_facts
from tailor.validate.lexicon import Lexicon
from tailor.validate.lint import LintRules, lint_bullet, lint_variety


@pytest.fixture(scope="module")
def lexicon():
    return Lexicon.load(ROOT / "config" / "tech_lexicon.txt")


@pytest.fixture(scope="module")
def rules():
    return LintRules.load(ROOT / "config" / "lint.toml")


def codes(issues):
    return {i.code for i in issues}


# ---------- Facts: numbers, dates, tools, skills ----------

SOURCE = "Reduced deployment time from 2 hours to 15 minutes by moving builds to GitHub Actions"


def test_fabricated_metric_is_caught(lexicon):
    rewrite = "Cut deployment time by 87% (2 hours to 15 minutes) by moving builds to GitHub Actions"
    issues = check_facts(SOURCE, rewrite, approved=[], lexicon=lexicon)
    assert "new_number" in codes(issues)
    assert any("87%" in i.message for i in issues)


def test_fabricated_team_size_is_caught(lexicon):
    rewrite = "Led a team of 6 to cut deployment time from 2 hours to 15 minutes with GitHub Actions"
    assert "new_number" in codes(check_facts(SOURCE, rewrite, [], lexicon))


def test_same_numbers_reworded_pass(lexicon):
    rewrite = "Moved builds to GitHub Actions, cutting deployment time from 2 hours to 15 minutes"
    assert check_facts(SOURCE, rewrite, [], lexicon) == []


def test_number_words_match_digits(lexicon):
    source = "Mentored three junior analysts on incident triage"
    rewrite = "Mentored 3 junior analysts on incident triage"
    assert check_facts(source, rewrite, [], lexicon) == []


def test_number_formats_match(lexicon):
    source = "Processed 1,200 alerts per week, 40 percent fewer false positives"
    rewrite = "Cut false positives 40% while processing 1200 alerts per week"
    assert check_facts(source, rewrite, [], lexicon) == []


@pytest.mark.parametrize(
    "source,rewrite",
    [
        ("Saved $1.2 million in licensing", "Saved $1.2M in licensing"),
        ("Cut costs by 30%", "Cut costs by 30 percent"),
        ("Automated SOC 2 evidence collection", "Built SOC 2 evidence collection"),
        ("Managed AWS accounts", "Managed Amazon Web Services accounts"),
        ("Wrote the rest of the docs", "Wrote the remaining docs"),
    ],
)
def test_equivalent_rewrites_pass(lexicon, source, rewrite):
    assert check_facts(source, rewrite, [], lexicon) == []


@pytest.mark.parametrize(
    "source,rewrite",
    [
        ("Improved API throughput", "Doubled API throughput"),
        ("Cut costs by 30%", "Cut costs by 3%"),
        ("Rolled out SSO for staff", "Rolled out SSO for 400 staff"),
    ],
)
def test_changed_or_added_metrics_are_caught(lexicon, source, rewrite):
    assert "new_number" in codes(check_facts(source, rewrite, [], lexicon))


def test_changed_month_is_reported_once(lexicon):
    issues = check_facts("Joined in March 2022", "Joined in May 2022", [], lexicon)
    assert [i.code for i in issues] == ["new_date"]


def test_new_date_is_caught(lexicon):
    source = "Migrated the ticketing system to ServiceNow"
    rewrite = "Migrated the ticketing system to ServiceNow in Q3 2021"
    found = codes(check_facts(source, rewrite, [], lexicon))
    assert "new_date" in found or "new_number" in found


def test_unapproved_skill_is_caught(lexicon):
    source = "Built a log pipeline in Python that fed Splunk dashboards"
    rewrite = "Built a Kubernetes-hosted log pipeline in Python that fed Splunk dashboards"
    issues = check_facts(source, rewrite, approved=[], lexicon=lexicon)
    assert "new_term" in codes(issues)
    assert any("Kubernetes" in i.message for i in issues)


def test_approved_skill_is_allowed(lexicon):
    source = "Built a log pipeline in Python that fed Splunk dashboards"
    rewrite = "Built a Kubernetes-hosted log pipeline in Python that fed Splunk dashboards"
    assert check_facts(source, rewrite, approved=["Kubernetes"], lexicon=lexicon) == []


def test_alias_counts_as_same_term(lexicon):
    source = "Deployed services on K8s"
    rewrite = "Deployed services on Kubernetes"
    assert check_facts(source, rewrite, [], lexicon) == []


def test_new_certification_is_caught(lexicon):
    source = "Ran quarterly access reviews for 300 users"
    rewrite = "Ran CISSP-aligned quarterly access reviews for 300 users"
    assert "new_term" in codes(check_facts(source, rewrite, [], lexicon))


def test_unknown_product_name_is_caught(lexicon):
    # Not in the lexicon, but a capitalized name that was not in the source.
    source = "Scanned container images for known vulnerabilities"
    rewrite = "Scanned container images with Snyk for known vulnerabilities"
    assert "new_term" in codes(check_facts(source, rewrite, [], lexicon))


def test_short_terms_do_not_false_match(lexicon):
    # "Go" and "R" are languages, but "go" and "r" in plain words are not.
    source = "Helped the team go live on schedule"
    rewrite = "Took the team live on schedule"
    assert check_facts(source, rewrite, [], lexicon) == []


# ---------- Writing lint ----------


def test_em_dash_is_caught(rules):
    issues = lint_bullet("Automated patching — cutting manual work", rules)
    assert "banned_char" in codes(issues)


def test_en_dash_is_caught(rules):
    assert "banned_char" in codes(lint_bullet("Automated patching – cutting work", rules))


@pytest.mark.parametrize(
    "text",
    [
        "Responsible for firewall rule reviews",
        "Assisted with the SOC 2 audit",
        "Helped to migrate mail servers",
    ],
)
def test_banned_phrases_are_caught(rules, text):
    assert "banned_phrase" in codes(lint_bullet(text, rules))


@pytest.mark.parametrize(
    "text",
    [
        "Leveraged Splunk to find threats",
        "Built a robust alerting pipeline",
        "Spearheaded the move to SSO",
        "Delivered a seamless cutover",
        "Introduced cutting-edge tooling",
    ],
)
def test_buzzwords_are_caught(rules, text):
    assert "buzzword" in codes(lint_bullet(text, rules))


def test_clean_bullet_passes(rules):
    assert lint_bullet("Wrote Splunk alerts that cut triage time from 40 to 15 minutes", rules) == []


def test_buzzword_inside_other_word_is_not_caught(rules):
    # "dynamic" is a buzzword; "dynamically" in a technical sense is fine to flag
    # only as a whole word, and "aerodynamics" must never match.
    assert lint_bullet("Modeled aerodynamics data in Python", rules) == []


def test_lint_rules_are_editable(tmp_path):
    custom = tmp_path / "lint.toml"
    custom.write_text('banned_chars = []\nbanned_phrases = []\nbuzzwords = ["synergize"]\n')
    rules = LintRules.load(custom)
    assert "buzzword" in codes(lint_bullet("Synergize the teams", rules))
    assert lint_bullet("Leveraged Splunk", rules) == []


def test_repeated_first_verb_in_role_is_flagged(rules):
    groups = {
        "role.a": [
            ("b1", "Built a log pipeline"),
            ("b2", "Built dashboards for the SOC"),
            ("b3", "Wrote runbooks for phishing"),
        ]
    }
    issues = lint_variety(groups, rules)
    assert any(i.code == "repeated_verb" and i.bullet_id == "b2" for i in issues)
    assert not any(i.bullet_id == "b1" for i in issues)


def test_first_verb_overused_across_resume_is_flagged(rules):
    groups = {
        "role.a": [("a1", "Led the patch program")],
        "role.b": [("b1", "Led the SIEM rollout")],
        "role.c": [("c1", "Led tabletop exercises")],
    }
    issues = lint_variety(groups, rules)
    assert any(i.code == "overused_verb" and i.bullet_id == "c1" for i in issues)


def test_varied_verbs_pass(rules):
    groups = {
        "role.a": [
            ("b1", "Built a log pipeline in Python"),
            ("b2", "Cut false positives by tuning rules"),
            ("b3", "Wrote runbooks for phishing response"),
        ]
    }
    assert lint_variety(groups, rules) == []


def test_same_sentence_pattern_is_flagged(rules):
    groups = {
        "role.a": [
            ("b1", "Built the alert pipeline, resulting in faster triage"),
            ("b2", "Tuned the SIEM rules, resulting in fewer false positives"),
            ("b3", "Wrote the phishing runbook, resulting in quicker response"),
        ]
    }
    assert "same_pattern" in codes(lint_variety(groups, rules))


# ---------- Bolding ----------


def test_bold_picks_at_most_two_allowed_terms(lexicon):
    text = "Built Python and Splunk detections on AWS"
    chosen = choose_bold(text, ranked_terms=["AWS", "Splunk", "Python"], max_n=2, lexicon=lexicon)
    assert chosen == ["AWS", "Splunk"]


def test_bold_skips_terms_not_in_text(lexicon):
    chosen = choose_bold("Wrote runbooks", ranked_terms=["Python"], max_n=2, lexicon=lexicon)
    assert chosen == []


def test_bold_of_unapproved_term_is_caught(lexicon):
    issues = check_bold(
        "Built Python detections", bold_terms=["detections"], allowed=["Python"], max_n=2, lexicon=lexicon
    )
    assert "bold_not_allowed" in codes(issues)


def test_too_many_bold_terms_is_caught(lexicon):
    issues = check_bold(
        "Python, Splunk and AWS",
        bold_terms=["Python", "Splunk", "AWS"],
        allowed=["Python", "Splunk", "AWS"],
        max_n=2,
        lexicon=lexicon,
    )
    assert "bold_too_many" in codes(issues)
