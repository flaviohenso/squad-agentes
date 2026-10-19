from __future__ import annotations

import json

from squad.agents.hello.agent import HelloAgent
from squad.core.agent import Status
from squad.core.approval import ApprovalResult, Approver, AutoApprover, Decision
from squad.core.llm import LLMProvider, LLMResponse


class FakeLLM(LLMProvider):
    def __init__(self, *responses: str):
        self.responses = list(responses)
        self.calls: list[str] = []

    def complete(self, prompt, *, system=None, model=None):
        self.calls.append(prompt)
        return LLMResponse(text=self.responses.pop(0), input_tokens=10, output_tokens=5)


READY = json.dumps({"ready": True, "gaps": []})
PRESENT = json.dumps({"understanding": "u", "plan": ["a"], "deliverables": ["d"]})
OUT = json.dumps({"summary": "ok", "open_questions": []})
VALID = {"title": "Criar endpoint", "description": "Endpoint GET /clientes com paginação"}


class Rejecter(Approver):
    def request(self, presentation):
        return ApprovalResult(decision=Decision.REJECT, feedback="não agora")


class Editor(Approver):
    def request(self, presentation):
        return ApprovalResult(decision=Decision.EDIT, feedback="use paginação")


def test_blocked_by_schema_no_llm_call():
    llm = FakeLLM()
    r = HelloAgent(llm, AutoApprover()).run({"title": "x"})
    assert r.status == Status.BLOCKED and llm.calls == []
    assert any("description" in g for g in r.gaps)


def test_blocked_by_semantic_readiness():
    llm = FakeLLM(json.dumps({"ready": False, "gaps": ["Qual o objetivo?"]}))
    r = HelloAgent(llm, AutoApprover()).run(VALID)
    assert r.status == Status.BLOCKED and r.gaps == ["Qual o objetivo?"] and len(llm.calls) == 1


def test_rejected_by_human_does_not_execute():
    llm = FakeLLM(READY, PRESENT)
    r = HelloAgent(llm, Rejecter()).run(VALID)
    assert r.status == Status.REJECTED and r.feedback == "não agora" and len(llm.calls) == 2


def test_happy_path_and_usage():
    llm = FakeLLM(READY, PRESENT, f"```json\n{OUT}\n```")
    r = HelloAgent(llm, AutoApprover()).run(VALID)
    assert r.status == Status.DONE and r.output.summary == "ok"
    assert r.usage.input_tokens == 30


def test_edit_feedback_reaches_prompt():
    llm = FakeLLM(READY, PRESENT, OUT)
    r = HelloAgent(llm, Editor()).run(VALID)
    assert r.status == Status.DONE and "use paginação" in llm.calls[-1]


def test_output_validation_retry_then_fail():
    llm = FakeLLM(READY, PRESENT, '{"foo": 1}', '{"foo": 2}')
    r = HelloAgent(llm, AutoApprover()).run(VALID)
    assert r.status == Status.FAILED and len(llm.calls) == 4


def test_output_validation_retry_recovers():
    llm = FakeLLM(READY, PRESENT, "sem json", OUT)
    assert HelloAgent(llm, AutoApprover()).run(VALID).status == Status.DONE


def test_skills_and_rules_in_system_prompt():
    a = HelloAgent(FakeLLM(), AutoApprover())
    sp = a.system_prompt()
    assert "português" in sp and "Resuma a demanda" in sp
