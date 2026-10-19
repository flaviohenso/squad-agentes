"""Artefatos tipados trocados entre os agentes da squad (contratos de entrada/saída)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


# ---------------- Demanda (entrada; pode vir do Jira) ----------------
class Demand(BaseModel):
    key: str = "LOCAL-1"
    title: str = Field(min_length=3)
    description: str = Field(min_length=10)
    issue_type: str = "Story"
    priority: str = "Medium"
    reporter: str = ""
    labels: list[str] = []
    acceptance_criteria: list[str] = []  # critérios já informados no Jira (se houver)
    comments: list[str] = []
    links: list[str] = []

    @classmethod
    def from_jira(cls, issue: dict[str, Any]) -> "Demand":
        """Aceita o JSON cru da API REST do Jira (GET /issue/{key}) ou o formato simplificado da Demand."""
        if "fields" not in issue:
            return cls.model_validate(issue)
        f = issue["fields"]
        comments = [adf_to_text(c.get("body")) for c in (f.get("comment") or {}).get("comments", [])]
        return cls(
            key=issue.get("key", "JIRA-?"),
            title=f.get("summary") or "",
            description=adf_to_text(f.get("description")),
            issue_type=(f.get("issuetype") or {}).get("name", "Story"),
            priority=(f.get("priority") or {}).get("name", "Medium"),
            reporter=(f.get("reporter") or {}).get("displayName", ""),
            labels=f.get("labels") or [],
            comments=[c for c in comments if c],
        )


def adf_to_text(node: Any) -> str:
    """Converte o Atlassian Document Format (ou string) em texto simples."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(adf_to_text(n) for n in node)
    text = node.get("text", "") if node.get("type") == "text" else adf_to_text(node.get("content"))
    return text + ("\n" if node.get("type") in ("paragraph", "heading", "listItem", "codeBlock") else "")


# ---------------- PO → saída do refinamento ----------------
class UserStory(BaseModel):
    persona: str
    want: str
    benefit: str


class AcceptanceCriterion(BaseModel):
    id: str
    given: str
    when: str
    then: str


class RefinedStory(BaseModel):
    demand_key: str
    summary: str
    business_goal: str
    user_stories: list[UserStory]
    acceptance_criteria: list[AcceptanceCriterion] = Field(min_length=1)
    business_rules: list[str] = []
    out_of_scope: list[str] = []
    non_functional: list[str] = []
    assumptions: list[str] = []
    open_questions: list[str] = []  # bloqueantes para o Tech Lead se não vazias


# ---------------- Tech Lead → desenho técnico ----------------
class TechLeadInput(BaseModel):
    """Entrada do Tech Lead: a história refinada pelo PO (+ contexto da demanda)."""
    story: RefinedStory
    priority: str = "Medium"


class Component(BaseModel):
    name: str
    layer: Literal["controller", "service", "repository", "entity", "dto", "config", "migration", "other"]
    change: Literal["new", "modify"]
    description: str


class ApiEndpoint(BaseModel):
    method: str
    path: str
    summary: str
    request: str = ""
    response: str = ""
    status_codes: list[str] = []


class DevTask(BaseModel):
    id: str
    title: str
    description: str
    layer: str = "other"
    depends_on: list[str] = []
    parallelizable: bool = True
    covers_criteria: list[str] = []  # ids de AC cobertos
    files_hint: list[str] = []


class Adr(BaseModel):
    title: str
    context: str = ""
    decision: str
    alternatives: str = ""
    consequences: str = ""


class QaHandoff(BaseModel):
    """O que os QAs precisam para explorar/criar cenários em paralelo ao desenvolvimento."""
    scope: str
    risks: list[str] = []
    test_focus: list[str] = []
    contract_notes: str = ""


class TechDesign(BaseModel):
    demand_key: str
    summary: str
    approach: str
    components: list[Component]
    api_contract: list[ApiEndpoint] = []
    data_model_changes: list[str] = []
    tasks: list[DevTask] = Field(min_length=1)
    qa_handoff: QaHandoff
    breaking_changes: list[str] = []
    risks: list[str] = []
    adrs: list[Adr] = []
    open_questions: list[str] = []


# ---------------- Dev → implementação de tarefa ----------------
class DevInput(BaseModel):
    """Entrada do engenheiro de software (Dev): tarefa atribuída + desenho técnico + critérios cobertos."""
    demand_key: str
    task: DevTask
    design_summary: str
    approach: str
    api_contract: list[ApiEndpoint] = []
    acceptance_criteria: list[AcceptanceCriterion] = []
    branch_name: str = ""


class FileChange(BaseModel):
    path: str = Field(description="Caminho relativo à raiz do repositório (ex.: src/main/java/...)")
    action: Literal["create", "modify", "delete"] = "modify"
    content: str = Field(default="", description="Conteúdo completo e compilável do arquivo (vazio se delete)")


class DevOutput(BaseModel):
    task_id: str
    summary: str
    changes: list[FileChange] = Field(min_length=1)
    tests_added_or_updated: list[str] = []
    commit_message: str = Field(
        default="",
        description="Mensagem de commit no padrão Conventional Commits (ex.: feat(CLI-25): [TASK-1] descrição curta)",
    )
    branch_name: str = ""
    commit_hash: str = ""
    notes: str = ""


# ---------------- QA Exploração (em paralelo ao Dev) ----------------
class QAExploreInput(BaseModel):
    """Entrada do QA para exploração e elaboração de cenários (independe do código dos Devs)."""
    demand_key: str
    story: RefinedStory
    api_contract: list[ApiEndpoint] = []
    qa_handoff: QaHandoff


class TestScenario(BaseModel):
    __test__ = False
    id: str = Field(description="Identificador sequencial (SC-1, SC-2...)")
    title: str
    category: Literal["positive", "negative", "boundary", "contract", "security"] = "positive"
    covers_criteria: list[str] = []
    given: str
    when: str
    then: str
    request_example: str = ""
    expected_status: int = 200


class TestPlan(BaseModel):
    __test__ = False
    demand_key: str
    exploration_summary: str
    risks_identified: list[str] = []
    scenarios: list[TestScenario] = Field(min_length=1)
    edge_cases: list[str] = []


# ---------------- QA Execução de Testes (após os Devs) ----------------
class QATestInput(BaseModel):
    """Entrada do QA Executor após os Devs disponibilizarem a implementação."""
    demand_key: str
    story: RefinedStory
    test_plan: TestPlan
    dev_outputs: list[DevOutput] = []


class ScenarioResult(BaseModel):
    scenario_id: str
    status: Literal["passed", "failed", "blocked"] = "passed"
    evidence: str = Field(description="Classe/método de teste ou evidência no código que comprova o resultado")


class BugReport(BaseModel):
    id: str
    severity: Literal["critical", "high", "medium", "low"] = "medium"
    title: str
    scenario_id: str = ""
    steps_to_reproduce: str
    expected: str
    actual: str
    file_hint: str = ""


class QAReport(BaseModel):
    demand_key: str
    verdict: Literal["approved", "rejected"]
    summary: str
    build_passed: bool = True
    scenario_results: list[ScenarioResult] = Field(min_length=1)
    criteria_covered: list[str] = []
    bugs: list[BugReport] = []
    additional_test_changes: list[FileChange] = []
    notes: str = ""


# ---------------- PO Aprovação Final (após conclusão dos QAs) ----------------
class POAcceptInput(BaseModel):
    """Entrada do PO para aceite final da demanda após conclusão dos testes pelos QAs."""
    demand_key: str
    story: RefinedStory
    qa_report: QAReport


class CriterionCheck(BaseModel):
    criterion_id: str
    met: bool
    evidence: str


class POAcceptance(BaseModel):
    demand_key: str
    decision: Literal["accepted", "rejected"]
    summary: str
    criteria_evaluation: list[CriterionCheck] = Field(min_length=1)
    rejection_reasons: list[str] = []
    release_notes: str = ""
