"""Auto-reply writes one reply for the case an email falls into, never the owner's rules restated."""
from agentsmind.assistant import autoreply as A

RULES = ("Thank the sender, and if irrelevant say this is irrelevant, and if the sender asked something related "
         "to office or sent a CV, welcome them and say we will reach you later")


class FakeLLM:
    simulated = False

    def __init__(self, *bodies):
        self.bodies = list(bodies)
        self.calls = []

    def complete_json(self, *, system, user, schema, temperature=0.0):
        self.calls.append((system, user))
        cat, body = self.bodies.pop(0)
        return schema(category=cat, reason="", subject="Re: Hello", body=body)


def test_keywords_sort_emails_into_cases():
    assert A.classify({"subject": "Application for Python Developer", "body": "Please find my CV attached"}) == \
        "job_application"
    assert A.classify({"subject": "Meeting", "body": "Can we visit your office on Monday?"}) == "office_query"
    assert A.classify({"subject": "hey", "body": "lol random stuff"}) == "irrelevant"


def test_without_model_template_for_the_case_and_company_signature():
    d, sim = A.compose(None, {"id": "1", "subject": "CV for internship", "body": "Attached is my resume"}, RULES,
                       "Faiz Ahmed", "Acme Team")
    assert sim and d.category == "job_application"
    assert d.body.startswith("Dear Faiz,") and d.body.endswith("Best regards,\nAcme Team")
    assert not A.CONDITIONAL.search(d.body) and "Administrator" not in d.body


def test_a_reply_that_restates_the_rules_is_rewritten():
    bad = ("Dear Faiz, Thank you for your email. If your inquiry is related to office matters or if you have "
           "submitted a CV, we will reach out. If your question is not relevant, please let us know. Best regards, "
           "Administrator")
    good = "Dear Faiz,\n\nThank you for your email. This message is not relevant to our office.\n\nBest regards,\nAdministrator"
    llm = FakeLLM(("irrelevant", bad), ("irrelevant", good))
    d, sim = A.compose(llm, {"id": "2", "subject": "Hello", "body": "How are you buddy"}, RULES, "Faiz Ahmed",
                       "Acme Team")
    assert not sim and len(llm.calls) == 2 and "restated the rules" in llm.calls[1][1]
    assert d.category == "irrelevant" and "not relevant" in d.body
    assert d.body.endswith("Best regards,\nAcme Team") and "Administrator" not in d.body
    assert "Acme Team" in llm.calls[0][0] and RULES in llm.calls[0][1]


def test_model_that_keeps_restating_falls_back_to_the_template():
    bad = "Thank you. If your email is about a job we will reply; if it is irrelevant we will not."
    d, sim = A.compose(FakeLLM(("other", bad), ("other", bad)), {"id": "3", "subject": "Quote", "body": "price?"},
                       RULES, "", "HR Team")
    assert sim and d.category == "office_query" and d.body.startswith("Hello,")


def test_signature_defaults_to_company_name(client):
    from agentsmind.db.session import SessionLocal

    with SessionLocal() as db:
        assert A.signature_of(db, {"signature": "Recruitment Desk"}) == "Recruitment Desk"
        assert A.signature_of(db, {"signature": ""}).endswith("Team")
