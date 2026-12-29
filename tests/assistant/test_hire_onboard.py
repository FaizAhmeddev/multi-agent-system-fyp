"""Hire and onboard: one connected HR job (shortlist -> confirm -> terms -> one approval per person)."""
from datetime import date

import pytest

from agentsmind.assistant import orchestrator as O
from agentsmind.assistant.agents.hr import hire as H
from agentsmind.assistant.agents.hr import parse as P

PROMPT = ("Select 2 Python developers from the candidate pool and complete their onboarding end to end. Shortlist "
          "them from the recruitment records, confirm the selection, create their employee records, and send each of "
          "them the onboarding email with joining date and instructions. Once their records are created, calculate "
          "each developer's monthly pay from the offer terms and set up payroll. Create their company accounts and "
          "email IDs, and issue each a laptop from IT inventory. At the end, give me one summary.")
PEOPLE = [{"id": 1, "name": "Sara Khan"}, {"id": 2, "name": "Bilal Ahmed"}]
T = date(2026, 12, 17)


def test_the_whole_request_goes_to_hr_as_one_job():
    assert H.wants_hire_onboard(PROMPT)
    assert H.hire_count(PROMPT) == 2
    assert H._role(PROMPT) == "Python Developer"
    assert P.rule_intent(PROMPT) == "hire_onboard"
    steps = O.plan(PROMPT)
    assert [(s.agent, s.score) for s in steps] == [("hr", 10.0)]
    assert O.confident(PROMPT, steps)


@pytest.mark.parametrize("text,n", [("Hire three QA engineers and onboard them", 3), ("Pick one designer and onboard", 1),
                                    ("Shortlist the top 4 data scientists then onboarding", 4)])
def test_how_many_to_hire(text, n):
    assert H.wants_hire_onboard(text) and H.hire_count(text) == n


def test_ordinary_requests_are_not_hire_onboard():
    assert not H.wants_hire_onboard("Onboard Sara Khan as Python developer joining 4 January")
    assert not H.wants_hire_onboard("Screen CVs for the Python developer role")
    assert P.rule_intent("Show the onboarding summary for Sara Khan") == "onboarding_summary"


def test_offer_terms_per_person_and_for_everyone():
    t = H.parse_terms("Sara 250,000 joining 4 January; Bilal 180,000 joining 11 January", PEOPLE, T)
    assert t[1] == {"salary": 250000.0, "joining_date": date(2027, 1, 4)}
    assert t[2] == {"salary": 180000.0, "joining_date": date(2027, 1, 11)}
    t = H.parse_terms("200,000 each, joining 4 January", PEOPLE, T)
    assert t[1] == t[2] == {"salary": 200000.0, "joining_date": date(2027, 1, 4)}
    t = H.parse_terms("Sara Khan salary 2.5 lakh from 5 Jan\nBilal Ahmed 1.8 lac starting 12 January", PEOPLE, T)
    assert (t[1]["salary"], t[2]["salary"]) == (250000.0, 180000.0)


def test_missing_terms_are_asked_for_by_name():
    t = H.parse_terms("Sara 250000 joining 4 January", PEOPLE, T)
    assert 2 not in t
    q = H._terms_question(PEOPLE, ["salary and joining date for Bilal Ahmed"])
    assert q.startswith("I still need: salary and joining date for Bilal Ahmed")
