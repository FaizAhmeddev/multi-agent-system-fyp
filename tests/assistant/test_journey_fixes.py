"""Prompts from the testing list that had to be fixed: IT stock and accounts, bare hours, 'Email Huzaifa ...'."""
from agentsmind.agents.timeparse import parse_time
from agentsmind.assistant.agents import calendar as cal
from agentsmind.assistant.agents import it
from agentsmind.assistant.agents.email import _intent as email_intent
from agentsmind.assistant.agents.email import _to_name
from agentsmind.assistant.orchestrator import plan


class U:
    def has(self, *r):
        return "it" in r


def test_it_stock_and_account_requests():
    assert [s.agent for s in plan("How many laptops are in stock?")] == ["it"]
    assert it._intent("How many laptops are in stock?", U()) == "stock"
    assert [s.agent for s in plan("Create a company email account for Sara Khan")] == ["it"]
    assert it._intent("Create a company email account for Sara Khan", U()) == "account"
    assert it._intent("My email account is locked, please fix", U()) == "create"  # a problem is still a ticket


def test_bare_hours_are_office_hours():
    assert str(parse_time("tomorrow at 11")) == "11:00:00" and str(parse_time("tomorrow at 3")) == "15:00:00"
    assert parse_time("on 5 January") is None and parse_time("at 5 January") is None


def test_calendar_availability_and_title():
    assert cal._intent("Is Sheraz free tomorrow at 11?") == "availability"
    assert cal._title("Schedule a 30-minute meeting with Sheraz tomorrow at 11") == "Meeting with Sheraz"


def test_email_as_a_verb_sends():
    t = "Email Huzaifa that the interview is on Monday at 11"
    assert email_intent(t.lower()) == "send" and _to_name(t) == "Huzaifa"
    assert email_intent("show my latest emails") == "read"


def test_named_cv_then_email_is_hr_then_email_by_rule():
    from agentsmind.assistant.orchestrator import confident

    for t, hr_part, mail_part in [
        ("Find Azib's CV in my mailbox and summerize and email to Huzaifa", "Find Azib's CV in my mailbox and summerize",
         "email to Huzaifa"),
        ("Find Azib CV from email and send it to Huzaifa", "Find Azib CV from email", "send it to Huzaifa"),
    ]:
        s = plan(t)
        assert [(x.agent, x.text) for x in s] == [("hr", hr_part), ("email", mail_part)] and confident(t, s)


def test_cancel_messages_stop_and_never_start_an_action(tmp_path):
    from fakectx import FakeCtx

    from agentsmind.assistant.orchestrator import CANCEL, run_turn

    for t in ("Alright don't send email", "no need", "never mind", "Don't book the meeting", "cancel"):
        assert CANCEL.search(t), t
        r = run_turn(FakeCtx(tmp_path), t, {"agent": "email", "text": "send it", "ask": "to"})
        assert [c.kind for c in r.cards] == ["text"] and r.cards[0].title == "Stopped" and r.pending is None
    for t in ("Cancel the meeting with Sheraz", "Don't forget to email Huzaifa tomorrow", "Stop the VPN ticket", "no"):
        assert not CANCEL.search(t), t


def test_project_documents_are_not_screened_as_cvs():
    from agentsmind.assistant.agents.hr.handlers import looks_like_cv

    report = "SYSTEM WITH AGENT TO AGENT COMMUNICATION\nProject summary\nUniversity: KIET\nSkills used: Python"
    cv = "Ali Raza\nali@gmail.com | 0300-1234567\nSkills: Python\nExperience: 2 years\nEducation: BSCS"
    assert not looks_like_cv(report) and looks_like_cv(cv)
