"""Artefatos tipados trocados entre os agentes da squad (contratos de entrada/saída)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class ApiEndpoint(BaseModel):
    method: str
    path: str
    summary: str
    request: str = ""
    response: str = ""
    status_codes: list[str] = []


class HumanTechSpec(BaseModel):
    """Especificação técnica pré-definida por Tech Lead humano."""
    approach: str = ""
    api_contract: list[ApiEndpoint] = []
    target_components: list[str] = []
    data_model_changes: list[str] = []
    constraints: list[str] = []
    qa_notes: str = ""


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
    business_rules: list[str] = []
    out_of_scope: list[str] = []
    non_functional: list[str] = []
    technical_spec: HumanTechSpec | str | None = None
    comments: list[str] = []
    links: list[str] = []
    attachments: list[str] = []

    @classmethod
    def from_jira(
        cls,
        issue: dict[str, Any],
        *,
        acceptance_criteria_field: str | None = None,
        tech_spec_field: str | None = None,
    ) -> "Demand":
        """Aceita o JSON cru da API REST do Jira (GET /issue/{key}) ou o formato simplificado da Demand."""
        if "fields" not in issue:
            return cls.model_validate(issue)
        f = issue["fields"]

        raw_comments = (f.get("comment") or {}).get("comments", [])
        comments: list[str] = []
        for c in raw_comments:
            body = adf_to_text(c.get("body")).strip()
            if not body:
                continue
            author = ((c.get("author") or {}).get("displayName") or "").strip()
            created = str(c.get("created") or "")[:10]
            prefix = " | ".join(p for p in (author, created) if p)
            comments.append(f"[{prefix}] {body}" if prefix else body)

        labels: list[str] = []
        for lbl in f.get("labels") or []:
            s = str(lbl).strip()
            if s and s not in labels:
                labels.append(s)
        for comp in f.get("components") or []:
            name = (comp.get("name") if isinstance(comp, dict) else str(comp)).strip()
            if name and name not in labels:
                labels.append(name)

        links: list[str] = []
        parent = f.get("parent")
        if isinstance(parent, dict) and parent.get("key"):
            p_sum = ((parent.get("fields") or {}).get("summary") or "").strip()
            links.append(f"parent:{parent['key']}" + (f" ({p_sum})" if p_sum else ""))
        for sub in f.get("subtasks") or []:
            if isinstance(sub, dict) and sub.get("key"):
                s_sum = ((sub.get("fields") or {}).get("summary") or "").strip()
                links.append(f"subtask:{sub['key']}" + (f" ({s_sum})" if s_sum else ""))
        for link in f.get("issuelinks") or []:
            if not isinstance(link, dict):
                continue
            linked = link.get("outwardIssue") or link.get("inwardIssue")
            if isinstance(linked, dict) and linked.get("key"):
                l_sum = ((linked.get("fields") or {}).get("summary") or "").strip()
                links.append(f"link:{linked['key']}" + (f" ({l_sum})" if l_sum else ""))

        attachments = [
            str(a.get("filename")).strip()
            for a in (f.get("attachment") or [])
            if isinstance(a, dict) and a.get("filename")
        ]

        ac_list: list[str] = []
        if acceptance_criteria_field and acceptance_criteria_field in f and f[acceptance_criteria_field]:
            ac_txt = adf_to_text(f[acceptance_criteria_field])
            ac_list = [ln.lstrip("-* ").strip() for ln in ac_txt.splitlines() if ln.strip()]

        tech_spec: str | None = None
        if tech_spec_field and tech_spec_field in f and f[tech_spec_field]:
            ts_txt = adf_to_text(f[tech_spec_field]).strip()
            tech_spec = ts_txt or None

        return cls(
            key=issue.get("key", "JIRA-?"),
            title=f.get("summary") or "",
            description=adf_to_text(f.get("description")),
            issue_type=(f.get("issuetype") or {}).get("name", "Story"),
            priority=(f.get("priority") or {}).get("name", "Medium"),
            reporter=(f.get("reporter") or {}).get("displayName", ""),
            labels=labels,
            acceptance_criteria=ac_list,
            technical_spec=tech_spec,
            comments=comments,
            links=links,
            attachments=attachments,
        )


def adf_to_text(node: Any) -> str:
    """Converte o Atlassian Document Format (ou string) em texto limpo preservando listas, tabelas e blocos de código."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(adf_to_text(n) for n in node)
    if not isinstance(node, dict):
        return str(node)

    ntype = node.get("type", "")
    attrs = node.get("attrs") or {}
    children = node.get("content") or []

    if ntype == "text":
        return str(node.get("text", ""))
    if ntype == "hardBreak":
        return "\n"
    if ntype == "mention":
        return str(attrs.get("text") or attrs.get("displayName") or "")
    if ntype == "inlineCard":
        return str(attrs.get("url") or "")
    if ntype == "bulletList":
        lines = []
        for item in children:
            txt = adf_to_text(item).strip()
            if txt:
                first, *rest = txt.splitlines()
                lines.append(f"- {first}")
                lines.extend(f"  {r}" for r in rest)
        return ("\n".join(lines) + "\n") if lines else ""
    if ntype == "orderedList":
        start = int(attrs.get("order", 1) or 1)
        lines = []
        for idx, item in enumerate(children, start):
            txt = adf_to_text(item).strip()
            if txt:
                first, *rest = txt.splitlines()
                lines.append(f"{idx}. {first}")
                lines.extend(f"   {r}" for r in rest)
        return ("\n".join(lines) + "\n") if lines else ""
    if ntype == "table":
        rows = [adf_to_text(r).strip() for r in children]
        return ("\n".join(r for r in rows if r) + "\n") if rows else ""
    if ntype == "tableRow":
        cells = [adf_to_text(c).strip().replace("\n", " ") for c in children]
        return " | ".join(cells) + "\n"
    if ntype in ("tableCell", "tableHeader"):
        return " ".join(adf_to_text(c).strip() for c in children if adf_to_text(c).strip())
    if ntype == "codeBlock":
        lang = str(attrs.get("language") or "").strip()
        body = "".join(adf_to_text(c) for c in children).rstrip("\n")
        return f"```{lang}\n{body}\n```\n"

    text = "".join(adf_to_text(c) for c in children)
    return text + ("\n" if ntype in ("paragraph", "heading", "listItem", "blockquote", "panel") else "")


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
    success_metrics: list[str] = []
    assumptions: list[str] = []
    open_questions: list[str] = []  # bloqueantes para o Tech Lead se não vazias


# ---------------- Tech Lead → desenho técnico ----------------
class TechLeadInput(BaseModel):
    """Entrada do Tech Lead: história refinada (+ especificação técnica humana opcional)."""
    story: RefinedStory
    priority: str = "Medium"
    human_spec: HumanTechSpec | str | None = None
    mode: Literal["design", "align"] = "design"


class Component(BaseModel):
    name: str
    layer: Literal["controller", "service", "repository", "entity", "dto", "config", "migration", "other"]
    change: Literal["new", "modify"]
    description: str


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
    assumptions_resolution: list[str] = []
    security_and_performance_notes: list[str] = []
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


class TextEdit(BaseModel):
    """Bloco cirúrgico Search/Replace para modificar arquivo existente sem reescrevê-lo por completo."""
    search: str = Field(min_length=1, description="Trecho exato e único do arquivo atual (com 2-3 linhas de contexto)")
    replace: str = Field(default="", description="Novo trecho que substituirá `search` (vazio para remover)")


class FileChange(BaseModel):
    path: str = Field(description="Caminho relativo à raiz do repositório (ex.: src/main/java/...)")
    action: Literal["create", "modify", "delete"] = "modify"
    content: str = Field(
        default="",
        description="Conteúdo completo e compilável (obrigatório em `create`; em `modify`, prefira `edits` ou `patch`)",
    )
    edits: list[TextEdit] = Field(
        default_factory=list,
        description="Lista ordenada de blocos `search` -> `replace` para `action == 'modify'`",
    )
    patch: str = Field(
        default="",
        description="Opcional: diff unificado tolerante para `action == 'modify'` (use apenas se não usar `edits`)",
    )

    @model_validator(mode="after")
    def _validate_change_payload(self) -> "FileChange":
        has_content = bool(self.content)
        has_edits = bool(self.edits)
        has_patch = bool(self.patch and self.patch.strip())
        if self.action == "create":
            if not has_content:
                raise ValueError("`content` é obrigatório quando `action == 'create'`")
            if has_edits or has_patch:
                raise ValueError("`edits`/`patch` não devem ser usados com `action == 'create'`")
        elif self.action == "modify":
            if not (has_content or has_edits or has_patch):
                raise ValueError("`modify` exige `edits`, `patch` ou `content` preenchido")
        elif self.action == "delete":
            if has_content or has_edits or has_patch:
                raise ValueError("`delete` não deve preencher `content`, `edits` nem `patch`")
        return self


# ---------------- Impedimentos & Escalonamento ----------------
class ImpedimentReport(BaseModel):
    origin_agent: str = ""
    task_id: str = ""
    category: Literal["business", "technical", "contract", "dependency"] = "business"
    summary: str = Field(min_length=3)
    details: str = Field(min_length=5)
    blocking_questions: list[str] = []
    affected_files: list[str] = []
    affected_criteria: list[str] = []


class DevOutput(BaseModel):
    task_id: str
    summary: str
    execution_status: Literal["completed", "impeded"] = "completed"
    impediment: ImpedimentReport | None = None
    changes: list[FileChange] = []
    tests_added_or_updated: list[str] = []
    commit_message: str = Field(
        default="",
        description="Mensagem de commit no padrão Conventional Commits (ex.: feat(CLI-25): [TASK-1] descrição curta)",
    )
    branch_name: str = ""
    task_branch: str = ""
    commit_hash: str = ""
    notes: str = ""

    @model_validator(mode="after")
    def _validate_execution_status(self) -> "DevOutput":
        if self.execution_status == "completed" and not self.changes:
            raise ValueError("changes deve conter ao menos 1 arquivo quando execution_status == 'completed'")
        if self.execution_status == "impeded" and self.impediment is None:
            raise ValueError("impediment é obrigatório quando execution_status == 'impeded'")
        return self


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
    execution_status: Literal["completed", "impeded"] = "completed"
    impediment: ImpedimentReport | None = None
    risks_identified: list[str] = []
    scenarios: list[TestScenario] = []
    edge_cases: list[str] = []

    @model_validator(mode="after")
    def _validate_execution_status(self) -> "TestPlan":
        if self.execution_status == "completed" and not self.scenarios:
            raise ValueError("scenarios deve conter ao menos 1 cenário quando execution_status == 'completed'")
        if self.execution_status == "impeded" and self.impediment is None:
            raise ValueError("impediment é obrigatório quando execution_status == 'impeded'")
        return self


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


# ---------------- Tech Lead Code Review (pós-Devs) ----------------
class TechReviewFinding(BaseModel):
    id: str = Field(description="Identificador sequencial (REV-1, REV-2...)")
    severity: Literal["critical", "high", "medium", "low"] = "medium"
    category: Literal["architecture", "security", "performance", "concurrency", "contract", "maintainability"] = "architecture"
    title: str
    description: str
    recommendation: str
    file_hint: str = ""


class TechReviewInput(BaseModel):
    """Entrada para revisão arquitetural e de segurança pelo Tech Lead após implementação dos Devs."""
    demand_key: str
    story: RefinedStory
    design: TechDesign
    dev_outputs: list[DevOutput] = []


class TechReviewReport(BaseModel):
    demand_key: str
    verdict: Literal["approved", "changes_requested"]
    summary: str
    design_compliance: bool = True
    findings: list[TechReviewFinding] = []
    positive_highlights: list[str] = []


# ---------------- PO Aprovação Final (após conclusão dos QAs) ----------------
class POAcceptInput(BaseModel):
    """Entrada do PO para aceite final da demanda após conclusão dos testes pelos QAs."""
    demand_key: str
    story: RefinedStory
    qa_report: QAReport
    api_contract: list[ApiEndpoint] = []
    breaking_changes: list[str] = []
    assumptions_resolution: list[str] = []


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


# ---------------- Resolução de Impedimentos (Tech Lead → PO → Humano) ----------------
class HumanImpedimentReport(BaseModel):
    impediment_id: str = "IMP-1"
    demand_key: str
    title: str
    origin_summary: str
    technical_analysis: str = ""
    business_impact: str
    impediments: list[ImpedimentReport] = []
    questions_for_human: list[str] = Field(min_length=1)
    suggested_options: list[str] = []
    affected_criteria: list[str] = []


class TechLeadImpedimentInput(BaseModel):
    demand_key: str
    story: RefinedStory
    design: TechDesign
    impediments: list[ImpedimentReport] = Field(min_length=1)


class TechLeadImpedimentResolution(BaseModel):
    demand_key: str
    outcome: Literal["resolved", "escalate_to_po"]
    analysis: str
    updated_design: TechDesign | None = None
    tasks_to_rerun: list[str] = []
    rerun_qa_explorer: bool = False
    escalation_reason: str = ""
    business_questions: list[str] = []

    @model_validator(mode="after")
    def _validate_outcome(self) -> "TechLeadImpedimentResolution":
        if self.outcome == "resolved" and self.updated_design is None:
            raise ValueError("updated_design é obrigatório quando outcome == 'resolved'")
        if self.outcome == "escalate_to_po" and not (self.escalation_reason.strip() or self.business_questions):
            raise ValueError("escalation_reason ou business_questions é obrigatório ao escalar ao PO")
        return self


class POImpedimentInput(BaseModel):
    demand: Demand
    story: RefinedStory
    impediments: list[ImpedimentReport] = Field(min_length=1)
    tech_lead_analysis: str = ""
    business_questions: list[str] = []


class POImpedimentResolution(BaseModel):
    demand_key: str
    outcome: Literal["resolved", "needs_human"]
    analysis: str
    revised_story: RefinedStory | None = None
    human_report: HumanImpedimentReport | None = None

    @model_validator(mode="after")
    def _validate_outcome(self) -> "POImpedimentResolution":
        if self.outcome == "resolved" and self.revised_story is None:
            raise ValueError("revised_story é obrigatório quando outcome == 'resolved'")
        if self.outcome == "needs_human" and self.human_report is None:
            raise ValueError("human_report é obrigatório quando outcome == 'needs_human'")
        return self


class POReviseStoryInput(BaseModel):
    demand: Demand
    current_story: RefinedStory
    impediments: list[ImpedimentReport] = []
    tech_lead_analysis: str = ""
    human_report: HumanImpedimentReport | None = None
    human_resolution: str = Field(min_length=1)


class PendingImpedimentState(BaseModel):
    impediment_id: str = "IMP-1"
    demand_key: str
    cycle: int = 1
    impediments: list[ImpedimentReport] = []
    tech_lead_analysis: str = ""
    human_report: HumanImpedimentReport
    human_resolution: str = ""
    resolved: bool = False
