"""'find 5 best python dev from email': recognised as CV screening, searched widely enough, and followed up."""
from __future__ import annotations

import pytest
from fakectx import FakeCtx

from agentsmind.assistant.agents.hr import parse as P
from agentsmind.assistant.agents.hr.handlers import _days_window, _role_only, _top_count, looks_like_cv
from agentsmind.assistant.orchestrator import plan, run_turn

CV = ("Ayesha Siddiqui\nKarachi, Pakistan\nayesha@gmail.com\nPython Developer, 3 years experience\n"
      "Skills: Python, Django, REST APIs, Git\nEducation: BS Computer Science, FAST University\nProjects: HR portal")


@pytest.mark.parametrize("text,role,top", [
    ("find 5 best python dev from email", "Python Developer", 5),
    ("Select a 1 Python Developer for a interview screening my email", "Python Developer", 1),
    ("i want C# developer find from email and let me know", "C# Developer", None),
    ("Find any C# Developer is available or not", "C# Developer", None),
])
def test_candidate_searches_go_to_hr_screening(text, role, top):
    assert [s.agent for s in plan(text)] == ["hr"]
    assert P.strong_intent(text) == "screen"
    assert _role_only(text) == role and _top_count(text) == top


@pytest.mark.parametrize("text", ["find the IT manager's email address", "Email the office manager about the meeting"])
def test_ordinary_email_requests_are_not_cv_searches(text):
    assert not P.wants_cv_search(text)


def test_days_window_reads_how_far_back_but_not_experience():
    assert _days_window("find in 180 days") == 180
    assert _days_window("CVs from the last 6 months") == 180
    assert _days_window("Select 6 developers with 3 years experience") is None


def _ctx(tmp_path, hits_on):
    queries = []

    def find(a):
        queries.append(a["query"])
        ok = hits_on(a["query"])
        return {"items": [{"message_id": "9", "attachment": 0, "filename": "Ayesha.pdf", "mime_type": "application/pdf",
                           "size": 9, "sender": "Ayesha <ayesha@gmail.com>", "subject": "Hello", "date": "2026-06-01"}]
                if ok else [], "searched": 1 if ok else 0, "simulated": False}

    ctx = FakeCtx(tmp_path, roles=("hr",), tools={
        "gmail_find_attachments": find,
        "gmail_read_attachment": lambda a: {"text": CV, "saved_path": str(tmp_path / "Ayesha.pdf")},
        "cv_folder_list": lambda a: {"items": []},
        "drive_search": lambda a: {"items": []},
    })
    ctx.record_screening = lambda **kw: None
    return ctx, queries


def test_search_is_widened_when_the_cv_words_find_nothing(tmp_path):
    ctx, queries = _ctx(tmp_path, lambda q: q.startswith("newer_than"))  # CV with no 'CV' in the subject, old mail
    r = run_turn(ctx, "find 5 best python dev from email")
    c = r.cards[0]
    assert c.kind == "result", c.body
    assert queries[0].endswith("newer_than:90d") and '"Python Developer"' in queries[0]
    assert queries[-1] == "newer_than:365d"
    assert any("widened" in w for w in c.warnings)
    assert looks_like_cv(CV) and not looks_like_cv("Invoice 42, total PKR 9,000")


def test_find_in_180_days_retries_the_failed_search(tmp_path):
    ctx, queries = _ctx(tmp_path, lambda q: False)
    r = run_turn(ctx, "Select a 1 Python Developer for a interview screening my email")
    assert r.cards[-1].kind == "error" and r.pending and r.pending.get("retry")
    ctx2, queries2 = _ctx(tmp_path, lambda q: "newer_than:180d" in q)
    r2 = run_turn(ctx2, "find in 180 days", r.pending)
    assert r2.planner == "clarification" and r2.cards[0].kind == "result"
    assert "newer_than:180d" in queries2[0]
    # an unrelated message after the failure starts fresh
    r3 = run_turn(ctx, "Check in", r.pending)
    assert r3.planner != "clarification"



def test_find_named_cv_in_gmail_by_file_name(tmp_path):
    uz = CV.replace("Ayesha Siddiqui", "Muhammad Uzair").replace("ayesha@", "uzair@")
    ctx = FakeCtx(tmp_path, roles=("hr",), tools={
        "gmail_find_attachments": lambda a: {"items": [{"message_id": "7", "attachment": 0,
                                                         "filename": "MUHAMMAD UZAIR.pdf", "mime_type": "application/pdf",
                                                         "size": 9, "sender": "Uzair <uzair@gmail.com>",
                                                         "subject": "Job", "date": "2026-06-01"}], "searched": 1},
        "gmail_read_attachment": lambda a: {"text": uz, "saved_path": str(tmp_path / "u.pdf")},
        "cv_folder_list": lambda a: {"items": []}, "drive_search": lambda a: {"items": []},
    })
    r = run_turn(ctx, "Find Uzair's CV and summarize it")
    assert r.cards[0].kind != "error", r.cards[0].body
    assert "Uzair" in (r.cards[0].title + r.cards[0].body)
