"""Testes de paralelismo em git worktrees, remoção de gates e fluxo de escalonamento de impedimentos."""
from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path

from typer.testing import CliRunner

from squad.cli.main import app
from squad.core.approval import ApprovalResult, AutoApprover, Decision, Presentation
from squad.core.gitflow import GitFlowManager
from squad.core.llm import LLMProvider, LLMResponse
from squad.core.sandbox import BuildResult, BuildRunner
from squad.models import Demand
from squad.workflow.orchestrator import run_squad_workflow
from squad.workflow.report import format_terminal_summary

from conftest import create_sample_java_repo

READY = json.dumps({"ready": True, "gaps": []})
PRESENT = json.dumps({"understanding": "u", "plan": ["p"], "deliverables": ["d"]})


def _init_git_with_develop(repo: Path) -> GitFlowManager:
    gf = GitFlowManager(repo, init_if_missing=True)
    assert gf.ensure_repo() is True
    subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=str(repo)).returncode != 0:
        subprocess.run(["git", "commit", "-m", "chore: seed project"], cwd=str(repo), check=True)
    subprocess.run(["git", "branch", "develop", "main"], cwd=str(repo), check=True)
    return gf


class OkBuilder(BuildRunner):
    def __init__(self):
        super().__init__()
        self.runs = 0
        self._lock = threading.Lock()

    def run(self, repo: Path) -> BuildResult:
        with self._lock:
            self.runs += 1
        return BuildResult(True, 0, "BUILD SUCCESS")


class GateRecordingApprover(AutoApprover):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.requested_agents: list[str] = []
        self._lock = threading.Lock()

    def request(self, presentation: Presentation) -> ApprovalResult:
        with self._lock:
            self.requested_agents.append(presentation.agent)
        return super().request(presentation)


def _story(key: str, summary: str = "Atualizar e-mail", rule: str = "") -> str:
    rules = [rule] if rule else []
    return json.dumps({
        "demand_key": key,
        "summary": summary,
        "business_goal": "Permitir atualizar e-mail de cliente",
        "user_stories": [{"persona": "Consumidor", "want": "atualizar e-mail", "benefit": "manter cadastro"}],
        "acceptance_criteria": [{"id": "AC-1", "given": "cliente existe", "when": "PATCH /email", "then": "200 OK"}],
        "business_rules": rules,
    })


def _design(key: str, tasks: list[dict], summary: str = "Design") -> str:
    return json.dumps({
        "demand_key": key,
        "summary": summary,
        "approach": "Spring Boot",
        "components": [{"name": "ClienteService", "layer": "service", "change": "modify", "description": "d"}],
        "tasks": tasks,
        "qa_handoff": {"scope": "atualizar email"},
    })


def _plan(key: str) -> str:
    return json.dumps({
        "demand_key": key,
        "exploration_summary": "ok",
        "scenarios": [{
            "id": "SC-1",
            "title": "Atualizar email",
            "category": "positive",
            "covers_criteria": ["AC-1"],
            "given": "g",
            "when": "w",
            "then": "t",
            "request_example": "PATCH /api/v1/clientes/1/email",
            "expected_status": 200,
        }],
    })


def _qa_ok(key: str) -> str:
    return json.dumps({
        "demand_key": key,
        "verdict": "approved",
        "summary": "Tudo ok",
        "build_passed": True,
        "scenario_results": [{"scenario_id": "SC-1", "status": "passed", "evidence": "ok"}],
        "criteria_covered": ["AC-1"],
    })


def _po_acc(key: str) -> str:
    return json.dumps({
        "demand_key": key,
        "decision": "accepted",
        "summary": "Aceito",
        "criteria_evaluation": [{"criterion_id": "AC-1", "met": True, "evidence": "SC-1"}],
        "release_notes": f"Entrega {key}",
    })


def test_parallel_devs_use_task_branches_in_worktrees_and_merge_before_qa_tester(tmp_path):
    """Tasks paralelas rodam concorrentemente em worktrees/branches próprias da branch da demanda,
    fazem merge de volta para a branch da demanda, removem branches temporárias, e só depois o QA-Tester inicia."""
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    gf = _init_git_with_develop(repo)
    approver = GateRecordingApprover()
    builder = OkBuilder()

    rel_repo = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    rel_svc = "src/main/java/com/example/clientes/service/ClienteService.java"
    orig_repo = (repo / rel_repo).read_text(encoding="utf-8")
    orig_svc = (repo / rel_svc).read_text(encoding="utf-8")

    barrier = threading.Barrier(2, timeout=5.0)
    dev_branches_seen: dict[str, str] = {}
    qa_saw_both_merged: list[bool] = []
    lock = threading.Lock()

    class ParallelFakeLLM(LLMProvider):
        def complete(self, prompt, *, system=None, model=None):
            sys_txt = system or ""
            if "verificador de readiness" in sys_txt:
                return LLMResponse(text=READY, input_tokens=10, output_tokens=5)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text=PRESENT, input_tokens=10, output_tokens=5)
            if "agente 'po-refiner'" in sys_txt:
                return LLMResponse(text=_story("CLI-40"), input_tokens=20, output_tokens=10)
            if "agente 'tech-lead'" in sys_txt:
                tasks = [
                    {"id": "T1", "title": "Alterar repo", "description": "d1", "parallelizable": True, "covers_criteria": ["AC-1"]},
                    {"id": "T2", "title": "Alterar service", "description": "d2", "parallelizable": True, "covers_criteria": ["AC-1"]},
                ]
                return LLMResponse(text=_design("CLI-40", tasks), input_tokens=20, output_tokens=10)
            if "agente 'qa-explorer'" in sys_txt:
                return LLMResponse(text=_plan("CLI-40"), input_tokens=20, output_tokens=10)
            if "agente 'dev-t1'" in sys_txt:
                barrier.wait()
                wt_t1 = gf.worktree_path_for("CLI-40", "T1")
                br_t1 = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(wt_t1), text=True, capture_output=True, check=True).stdout.strip()
                with lock:
                    dev_branches_seen["T1"] = br_t1
                out = json.dumps({
                    "task_id": "T1",
                    "summary": "Repo ok",
                    "changes": [{"path": rel_repo, "action": "modify", "content": orig_repo + "\n// parallel-t1\n"}],
                })
                return LLMResponse(text=out, input_tokens=20, output_tokens=10)
            if "agente 'dev-t2'" in sys_txt:
                barrier.wait()
                wt_t2 = gf.worktree_path_for("CLI-40", "T2")
                br_t2 = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(wt_t2), text=True, capture_output=True, check=True).stdout.strip()
                with lock:
                    dev_branches_seen["T2"] = br_t2
                out = json.dumps({
                    "task_id": "T2",
                    "summary": "Service ok",
                    "changes": [{"path": rel_svc, "action": "modify", "content": orig_svc + "\n// parallel-t2\n"}],
                })
                return LLMResponse(text=out, input_tokens=20, output_tokens=10)
            if "agente 'qa-tester'" in sys_txt:
                # Verifica que QA-Tester só iniciou após ambas branches terem sido mergeadas na branch da demanda
                qa_saw_both_merged.append(
                    "// parallel-t1" in (repo / rel_repo).read_text(encoding="utf-8")
                    and "// parallel-t2" in (repo / rel_svc).read_text(encoding="utf-8")
                )
                return LLMResponse(text=_qa_ok("CLI-40"), input_tokens=20, output_tokens=10)
            if "agente 'po-acceptor'" in sys_txt:
                return LLMResponse(text=_po_acc("CLI-40"), input_tokens=20, output_tokens=10)
            raise AssertionError(f"Chamada inesperada: {sys_txt[:120]}")

    demand = Demand(key="CLI-40", title="Atualizar email", description="Endpoint PATCH para atualizar email de cliente.")
    wf = run_squad_workflow(demand, repo, ParallelFakeLLM(), approver, builder=builder, run_build=True, resume=False, gitflow=gf)

    assert wf.status == "done"
    assert approver.requested_agents == ["po-refiner", "tech-lead", "po-acceptor"]
    assert dev_branches_seen == {"T1": "task/CLI-40/t1", "T2": "task/CLI-40/t2"}
    assert qa_saw_both_merged == [True]
    # Branches temporárias de task removidas após merge (decisão 2)
    assert not gf.branch_exists("task/CLI-40/t1")
    assert not gf.branch_exists("task/CLI-40/t2")
    assert not (repo / ".squad" / "worktrees" / "CLI-40").exists()
    # Commits de merge preservados na branch da demanda e develop intacta
    assert wf.base_branch == "develop"
    assert wf.branch_name.startswith("feature/CLI-40-")
    log_out = subprocess.run(["git", "log", "--oneline", "-n", "10"], cwd=str(repo), text=True, capture_output=True, check=True).stdout
    assert "merge(CLI-40): integrar [T1]" in log_out and "merge(CLI-40): integrar [T2]" in log_out


def test_parallel_merge_conflict_retries_on_updated_demand_branch(tmp_path):
    """Quando duas tasks paralelas da mesma onda geram conflito de merge no mesmo arquivo,
    a segunda task é reexecutada sobre a branch da demanda já atualizada e mergeia sem erro."""
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    gf = _init_git_with_develop(repo)
    approver = AutoApprover()
    builder = OkBuilder()

    rel_repo = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    orig_repo = (repo / rel_repo).read_text(encoding="utf-8")
    t2_attempts = 0
    lock = threading.Lock()

    class ConflictLLM(LLMProvider):
        def complete(self, prompt, *, system=None, model=None):
            nonlocal t2_attempts
            sys_txt = system or ""
            if "verificador de readiness" in sys_txt:
                return LLMResponse(text=READY)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text=PRESENT)
            if "agente 'po-refiner'" in sys_txt:
                return LLMResponse(text=_story("CLI-41"))
            if "agente 'tech-lead'" in sys_txt:
                tasks = [
                    {"id": "T1", "title": "Metodo 1", "description": "d1", "parallelizable": True, "covers_criteria": ["AC-1"], "files_hint": [rel_repo]},
                    {"id": "T2", "title": "Metodo 2", "description": "d2", "parallelizable": True, "covers_criteria": ["AC-1"], "files_hint": [rel_repo]},
                ]
                return LLMResponse(text=_design("CLI-41", tasks))
            if "agente 'qa-explorer'" in sys_txt:
                return LLMResponse(text=_plan("CLI-41"))
            if "agente 'dev-t1'" in sys_txt:
                return LLMResponse(text=json.dumps({
                    "task_id": "T1",
                    "summary": "T1",
                    "changes": [{"path": rel_repo, "action": "modify", "content": orig_repo.replace("}", "    void m1();\n}")}],
                }))
            if "agente 'dev-t2'" in sys_txt:
                with lock:
                    t2_attempts += 1
                    attempt = t2_attempts
                if attempt == 1 and "Conflito" not in prompt:
                    # Primeira tentativa paralela conflita nas mesmas linhas que T1
                    return LLMResponse(text=json.dumps({
                        "task_id": "T2",
                        "summary": "T2",
                        "changes": [{"path": rel_repo, "action": "modify", "content": orig_repo.replace("}", "    void m2();\n}")}],
                    }))
                # Segunda tentativa já lê o arquivo atualizado com m1() e preserva ambos
                assert "void m1();" in prompt
                merged_content = orig_repo.replace("}", "    void m1();\n    void m2();\n}")
                return LLMResponse(text=json.dumps({
                    "task_id": "T2",
                    "summary": "T2 reconciliado",
                    "changes": [{"path": rel_repo, "action": "modify", "content": merged_content}],
                }))
            if "agente 'qa-tester'" in sys_txt:
                return LLMResponse(text=_qa_ok("CLI-41"))
            if "agente 'po-acceptor'" in sys_txt:
                return LLMResponse(text=_po_acc("CLI-41"))
            raise AssertionError(f"Chamada inesperada: {sys_txt[:120]}")

    demand = Demand(key="CLI-41", title="Conflito paralelo", description="Duas tasks editam ClienteRepository em paralelo.")
    wf = run_squad_workflow(demand, repo, ConflictLLM(), approver, builder=builder, run_build=True, resume=False, gitflow=gf)

    assert wf.status == "done"
    assert t2_attempts == 2
    final_repo = (repo / rel_repo).read_text(encoding="utf-8")
    assert "void m1();" in final_repo and "void m2();" in final_repo


def test_impediment_in_dev_resolved_by_techlead_without_po(tmp_path):
    """Quando Dev encontra impedimento técnico e TechLead resolve, atualiza TechDesign e reexecuta só a task afetada."""
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    gf = _init_git_with_develop(repo)
    approver = GateRecordingApprover()
    builder = OkBuilder()

    rel_repo = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    rel_svc = "src/main/java/com/example/clientes/service/ClienteService.java"
    orig_repo = (repo / rel_repo).read_text(encoding="utf-8")
    orig_svc = (repo / rel_svc).read_text(encoding="utf-8")

    t1_calls = 0
    t2_calls = 0
    tl_imp_calls = 0

    class TLResolvesLLM(LLMProvider):
        def complete(self, prompt, *, system=None, model=None):
            nonlocal t1_calls, t2_calls, tl_imp_calls
            sys_txt = system or ""
            if "verificador de readiness" in sys_txt:
                return LLMResponse(text=READY)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text=PRESENT)
            if "agente 'po-refiner'" in sys_txt:
                assert "human_resolution" not in prompt
                return LLMResponse(text=_story("CLI-42"))
            if "agente 'tech-lead'" in sys_txt:
                if "TechLeadImpedimentInput" in prompt or "paralisaram a execução devido a impedimentos" in prompt:
                    tl_imp_calls += 1
                    updated = json.loads(_design("CLI-42", [
                        {"id": "T1", "title": "Repo", "description": "d1", "parallelizable": True, "covers_criteria": ["AC-1"]},
                        {"id": "T2", "title": "Service ajustado", "description": "Usar método existente", "parallelizable": True, "covers_criteria": ["AC-1"]},
                    ], summary="Design corrigido pelo TL"))
                    return LLMResponse(text=json.dumps({
                        "demand_key": "CLI-42",
                        "outcome": "resolved",
                        "analysis": "Ajustada a task T2 para usar assinatura existente.",
                        "updated_design": updated,
                        "tasks_to_rerun": ["T2"],
                        "rerun_qa_explorer": False,
                    }))
                return LLMResponse(text=_design("CLI-42", [
                    {"id": "T1", "title": "Repo", "description": "d1", "parallelizable": True, "covers_criteria": ["AC-1"]},
                    {"id": "T2", "title": "Service", "description": "d2", "parallelizable": True, "covers_criteria": ["AC-1"]},
                ]))
            if "agente 'qa-explorer'" in sys_txt:
                return LLMResponse(text=_plan("CLI-42"))
            if "agente 'dev-t1'" in sys_txt:
                t1_calls += 1
                return LLMResponse(text=json.dumps({
                    "task_id": "T1",
                    "summary": "T1 ok",
                    "changes": [{"path": rel_repo, "action": "modify", "content": orig_repo + "\n// t1\n"}],
                }))
            if "agente 'dev-t2'" in sys_txt:
                t2_calls += 1
                if t2_calls == 1:
                    return LLMResponse(text=json.dumps({
                        "task_id": "T2",
                        "summary": "Impedido em T2",
                        "execution_status": "impeded",
                        "impediment": {
                            "category": "technical",
                            "summary": "Assinatura ausente no ClienteRepository",
                            "details": "Falta definir método no contrato",
                            "blocking_questions": ["Qual assinatura usar?"],
                        },
                    }))
                return LLMResponse(text=json.dumps({
                    "task_id": "T2",
                    "summary": "T2 ok",
                    "changes": [{"path": rel_svc, "action": "modify", "content": orig_svc + "\n// t2-ok\n"}],
                }))
            if "agente 'qa-tester'" in sys_txt:
                return LLMResponse(text=_qa_ok("CLI-42"))
            if "agente 'po-acceptor'" in sys_txt:
                return LLMResponse(text=_po_acc("CLI-42"))
            raise AssertionError(f"Chamada inesperada: {sys_txt[:120]}")

    demand = Demand(key="CLI-42", title="Impedimento técnico", description="Testar resolução de impedimento pelo Tech Lead.")
    wf = run_squad_workflow(demand, repo, TLResolvesLLM(), approver, builder=builder, run_build=True, resume=False, gitflow=gf)

    assert wf.status == "done"
    assert wf.impediment_cycles == 1 and wf.po_tl_cycles == 0
    assert tl_imp_calls == 1
    assert t1_calls == 1  # T1 não reexecutou porque já estava em checkpoint/mergeada
    assert t2_calls == 2
    assert not gf.branch_exists("task/CLI-42/t2")


def test_qa_explorer_impediment_escalates_to_po_and_human_sync_revises_story_and_restarts(tmp_path):
    """QA-Explorer encontra impedimento de negócio -> TechLead escala ao PO -> PO gera relatório humano ->
    humano responde sincronamente -> PO revisa história -> branch da demanda reseta -> ciclo reinicia do TechLead."""
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    gf = _init_git_with_develop(repo)
    approver = GateRecordingApprover(impediment_answers=["Permitir atualizar e-mail de cliente inativo sem reativar."])
    builder = OkBuilder()

    rel_repo = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    orig_repo = (repo / rel_repo).read_text(encoding="utf-8")
    cycle_phase = {"qa_exp": 0, "tl": 0, "dev_t1": 0}

    class FullEscalationLLM(LLMProvider):
        def complete(self, prompt, *, system=None, model=None):
            sys_txt = system or ""
            if "verificador de readiness" in sys_txt:
                return LLMResponse(text=READY)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text=PRESENT)
            if "agente 'po-refiner'" in sys_txt:
                if "escalou do desenvolvimento/QA" in prompt:
                    return LLMResponse(text=json.dumps({
                        "demand_key": "CLI-45",
                        "outcome": "needs_human",
                        "analysis": "Regra sobre cliente inativo não está na demanda.",
                        "human_report": {
                            "impediment_id": "IMP-1",
                            "demand_key": "CLI-45",
                            "title": "Dúvida de negócio sobre cliente inativo",
                            "origin_summary": "QA Explorer detectou lacuna nos critérios",
                            "technical_analysis": "TechLead confirmou ausência de regra de negócio",
                            "business_impact": "Altera comportamento de PATCH /email em clientes inativos",
                            "questions_for_human": ["Cliente inativo pode atualizar e-mail?"],
                            "suggested_options": ["Permitir preservando ativo=false", "Retornar 409"],
                            "affected_criteria": ["AC-1"],
                        },
                    }))
                if "human_resolution" in prompt:
                    assert "Permitir atualizar e-mail de cliente inativo sem reativar." in prompt
                    return LLMResponse(text=_story("CLI-45", summary="Atualizar e-mail (história revisada)", rule="Cliente inativo pode atualizar e-mail mantendo ativo=false"))
                return LLMResponse(text=_story("CLI-45"))
            if "agente 'tech-lead'" in sys_txt:
                if "paralisaram a execução devido a impedimentos" in prompt:
                    return LLMResponse(text=json.dumps({
                        "demand_key": "CLI-45",
                        "outcome": "escalate_to_po",
                        "analysis": "Questão puramente de regra de negócio.",
                        "escalation_reason": "Necessário definir regra para cliente inativo.",
                        "business_questions": ["Cliente inativo pode atualizar e-mail?"],
                    }))
                cycle_phase["tl"] += 1
                return LLMResponse(text=_design("CLI-45", [
                    {"id": "T1", "title": "Implementar patch email", "description": "d1", "parallelizable": True, "covers_criteria": ["AC-1"]},
                ], summary=f"Design ciclo {cycle_phase['tl']}"))
            if "agente 'qa-explorer'" in sys_txt:
                cycle_phase["qa_exp"] += 1
                if cycle_phase["qa_exp"] == 1:
                    return LLMResponse(text=json.dumps({
                        "demand_key": "CLI-45",
                        "exploration_summary": "Impedido",
                        "execution_status": "impeded",
                        "impediment": {
                            "category": "business",
                            "summary": "Regra indefinida para cliente inativo",
                            "details": "Critérios não definem se PATCH /email funciona em cliente ativo=false",
                            "blocking_questions": ["Cliente inativo pode atualizar e-mail?"],
                            "affected_criteria": ["AC-1"],
                        },
                    }))
                return LLMResponse(text=_plan("CLI-45"))
            if "agente 'dev-t1'" in sys_txt:
                cycle_phase["dev_t1"] += 1
                marker = f"// dev-cycle-{cycle_phase['dev_t1']}"
                return LLMResponse(text=json.dumps({
                    "task_id": "T1",
                    "summary": "T1 ok",
                    "changes": [{"path": rel_repo, "action": "modify", "content": orig_repo + f"\n{marker}\n"}],
                }))
            if "agente 'qa-tester'" in sys_txt:
                return LLMResponse(text=_qa_ok("CLI-45"))
            if "agente 'po-acceptor'" in sys_txt:
                return LLMResponse(text=_po_acc("CLI-45"))
            raise AssertionError(f"Chamada inesperada: {sys_txt[:120]}")

    demand = Demand(key="CLI-45", title="Atualizar email com escalonamento", description="Endpoint PATCH para atualizar email.")
    wf = run_squad_workflow(demand, repo, FullEscalationLLM(), approver, builder=builder, run_build=True, resume=False, gitflow=gf)

    assert wf.status == "done"
    assert wf.impediment_cycles == 1 and wf.po_tl_cycles == 1
    assert cycle_phase == {"qa_exp": 2, "tl": 2, "dev_t1": 2}
    assert len(approver.impediment_reports_received) == 1
    # Verifica que no ciclo 2 a branch foi resetada para develop antes de reexecutar T1 (não sobrou // dev-cycle-1)
    final_code = (repo / rel_repo).read_text(encoding="utf-8")
    assert "// dev-cycle-2" in final_code and "// dev-cycle-1" not in final_code
    # História revisada persistida e relatório humano gerado
    story_saved = json.loads((repo / ".squad/demands/CLI-45/01_refined_story.json").read_text(encoding="utf-8"))
    assert "história revisada" in story_saved["summary"]
    assert (repo / ".squad/demands/CLI-45/impediments/IMP-1_human_report.md").is_file()


def test_human_impediment_pause_cli_resolve_and_resume_restart(tmp_path):
    """Fluxo assíncrono: pausa aguardando humano -> `squad resolve` -> `run-workflow` retoma revisando história no PO e reinicia ciclo."""
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    gf = _init_git_with_develop(repo)
    approver_pause = GateRecordingApprover()  # sem resposta -> pausa
    builder = OkBuilder()

    rel_repo = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    orig_repo = (repo / rel_repo).read_text(encoding="utf-8")
    dev_t2_runs = 0

    class AsyncEscalationLLM(LLMProvider):
        def __init__(self, post_human: bool):
            self.post_human = post_human

        def complete(self, prompt, *, system=None, model=None):
            nonlocal dev_t2_runs
            sys_txt = system or ""
            if "verificador de readiness" in sys_txt:
                return LLMResponse(text=READY)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text=PRESENT)
            if "agente 'po-refiner'" in sys_txt:
                if "escalou do desenvolvimento/QA" in prompt:
                    return LLMResponse(text=json.dumps({
                        "demand_key": "CLI-46",
                        "outcome": "needs_human",
                        "analysis": "Decisão de negócio pendente.",
                        "human_report": {
                            "impediment_id": "IMP-1",
                            "demand_key": "CLI-46",
                            "title": "Regra de domínio bloqueada",
                            "origin_summary": "Dev T2 paralisou",
                            "technical_analysis": "TechLead escalou",
                            "business_impact": "Impacta validação de domínio",
                            "questions_for_human": ["Aceitar domínios corporativos apenas?"],
                            "affected_criteria": ["AC-1"],
                        },
                    }))
                if "human_resolution" in prompt:
                    assert "Aceitar todos os domínios válidos" in prompt
                    return LLMResponse(text=_story("CLI-46", summary="História pós-resolução", rule="Aceitar todos os domínios válidos"))
                return LLMResponse(text=_story("CLI-46"))
            if "agente 'tech-lead'" in sys_txt:
                if "paralisaram a execução devido a impedimentos" in prompt:
                    return LLMResponse(text=json.dumps({
                        "demand_key": "CLI-46",
                        "outcome": "escalate_to_po",
                        "analysis": "Regra de negócio ausente.",
                        "escalation_reason": "Definir restrição de domínio.",
                        "business_questions": ["Restringir domínio?"],
                    }))
                return LLMResponse(text=_design("CLI-46", [
                    {"id": "T1", "title": "Task 1", "description": "d1", "parallelizable": True, "covers_criteria": ["AC-1"]},
                    {"id": "T2", "title": "Task 2", "description": "d2", "parallelizable": True, "covers_criteria": ["AC-1"]},
                ]))
            if "agente 'qa-explorer'" in sys_txt:
                return LLMResponse(text=_plan("CLI-46"))
            if "agente 'dev-t1'" in sys_txt:
                tag = "post" if self.post_human else "pre"
                return LLMResponse(text=json.dumps({
                    "task_id": "T1",
                    "summary": f"T1-{tag}",
                    "changes": [{"path": rel_repo, "action": "modify", "content": orig_repo + f"\n// t1-{tag}\n"}],
                }))
            if "agente 'dev-t2'" in sys_txt:
                dev_t2_runs += 1
                if not self.post_human:
                    return LLMResponse(text=json.dumps({
                        "task_id": "T2",
                        "summary": "Impedido em T2",
                        "execution_status": "impeded",
                        "impediment": {
                            "category": "business",
                            "summary": "Restrição de domínio indefinida",
                            "details": "Não está claro se bloqueia domínios públicos",
                            "blocking_questions": ["Restringir domínio?"],
                        },
                    }))
                rel_svc = "src/main/java/com/example/clientes/service/ClienteService.java"
                orig_svc = (repo / rel_svc).read_text(encoding="utf-8")
                return LLMResponse(text=json.dumps({
                    "task_id": "T2",
                    "summary": "T2 ok",
                    "changes": [{"path": rel_svc, "action": "modify", "content": orig_svc + "\n// t2-post\n"}],
                }))
            if "agente 'qa-tester'" in sys_txt:
                return LLMResponse(text=_qa_ok("CLI-46"))
            if "agente 'po-acceptor'" in sys_txt:
                return LLMResponse(text=_po_acc("CLI-46"))
            raise AssertionError(f"Chamada inesperada: {sys_txt[:120]}")

    demand = Demand(key="CLI-46", title="Atualizar email pausa", description="Testar pausa e retomada de impedimento humano.")
    wf1 = run_squad_workflow(demand, repo, AsyncEscalationLLM(post_human=False), approver_pause, builder=builder, run_build=True, resume=False, gitflow=gf)

    assert wf1.status == "po:waiting_human_impediment"
    assert wf1.stopped_at == "po"
    assert (repo / ".squad/demands/CLI-46/impediments/pending_human.json").is_file()
    term = format_terminal_summary(repo, wf1, Path(wf1.report_path))
    assert "squad resolve CLI-46" in term

    # Humano lista e responde via CLI `squad resolve`
    runner = CliRunner()
    res_list = runner.invoke(app, ["resolve", "CLI-46", "--repo", str(repo)])
    assert res_list.exit_code == 0 and "Aceitar domínios corporativos apenas?" in res_list.output
    res_ans = runner.invoke(app, ["resolve", "CLI-46", "Aceitar todos os domínios válidos", "--repo", str(repo)])
    assert res_ans.exit_code == 0

    # Retoma workflow -> PO revisa história -> reseta demand branch -> reinicia no TechLead -> conclui
    approver_resume = GateRecordingApprover()
    wf2 = run_squad_workflow(demand, repo, AsyncEscalationLLM(post_human=True), approver_resume, builder=builder, run_build=True, resume=True, gitflow=gf)

    assert wf2.status == "done"
    assert approver_resume.requested_agents == ["tech-lead", "po-acceptor"]
    final_repo = (repo / rel_repo).read_text(encoding="utf-8")
    assert "// t1-post" in final_repo and "// t1-pre" not in final_repo
    assert not (repo / ".squad/demands/CLI-46/impediments/pending_human.json").exists()
    assert (repo / ".squad/demands/CLI-46/impediments/IMP-1_resolved.json").is_file()


def test_impediment_resolved_by_po_directly_without_human(tmp_path):
    """Quando TechLead escala ao PO e o PO resolve diretamente (sem precisar de humano),
    a história é revisada, a branch da demanda é resetada e o ciclo reinicia do TechLead."""
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    gf = _init_git_with_develop(repo)
    approver = GateRecordingApprover()
    builder = OkBuilder()

    rel_repo = "src/main/java/com/example/clientes/repository/ClienteRepository.java"
    orig_repo = (repo / rel_repo).read_text(encoding="utf-8")
    cycle = {"dev": 0}

    class POResolvesDirectlyLLM(LLMProvider):
        def complete(self, prompt, *, system=None, model=None):
            sys_txt = system or ""
            if "verificador de readiness" in sys_txt:
                return LLMResponse(text=READY)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text=PRESENT)
            if "agente 'po-refiner'" in sys_txt:
                if "escalou do desenvolvimento/QA" in prompt:
                    return LLMResponse(text=json.dumps({
                        "demand_key": "CLI-47",
                        "outcome": "resolved",
                        "analysis": "Regra já constava na demanda original.",
                        "revised_story": json.loads(_story("CLI-47", summary="Atualizar e-mail (esclarecida pelo PO)", rule="Preservar ativo")),
                    }))
                return LLMResponse(text=_story("CLI-47"))
            if "agente 'tech-lead'" in sys_txt:
                if "paralisaram a execução devido a impedimentos" in prompt:
                    return LLMResponse(text=json.dumps({
                        "demand_key": "CLI-47",
                        "outcome": "escalate_to_po",
                        "analysis": "Escalar ao PO.",
                        "escalation_reason": "Confirmar regra na demanda.",
                        "business_questions": ["Preserva ativo?"],
                    }))
                return LLMResponse(text=_design("CLI-47", [
                    {"id": "T1", "title": "Atualizar email", "description": "d1", "parallelizable": True, "covers_criteria": ["AC-1"]},
                ]))
            if "agente 'qa-explorer'" in sys_txt:
                return LLMResponse(text=_plan("CLI-47"))
            if "agente 'dev-t1'" in sys_txt:
                cycle["dev"] += 1
                if cycle["dev"] == 1:
                    return LLMResponse(text=json.dumps({
                        "task_id": "T1",
                        "summary": "Impedido",
                        "execution_status": "impeded",
                        "impediment": {
                            "category": "business",
                            "summary": "Dúvida sobre campo ativo",
                            "details": "Confirmar se PATCH mantém ativo=false",
                            "blocking_questions": ["Preserva ativo?"],
                        },
                    }))
                return LLMResponse(text=json.dumps({
                    "task_id": "T1",
                    "summary": "T1 ok",
                    "changes": [{"path": rel_repo, "action": "modify", "content": orig_repo + "\n// resolved-by-po\n"}],
                }))
            if "agente 'qa-tester'" in sys_txt:
                return LLMResponse(text=_qa_ok("CLI-47"))
            if "agente 'po-acceptor'" in sys_txt:
                return LLMResponse(text=_po_acc("CLI-47"))
            raise AssertionError(f"Chamada inesperada: {sys_txt[:120]}")

    demand = Demand(key="CLI-47", title="Atualizar email PO direto", description="Endpoint PATCH preserva ativo=false.")
    wf = run_squad_workflow(demand, repo, POResolvesDirectlyLLM(), approver, builder=builder, run_build=True, resume=False, gitflow=gf)

    assert wf.status == "done"
    assert wf.impediment_cycles == 1 and wf.po_tl_cycles == 1
    assert approver.impediment_reports_received == []
    assert "// resolved-by-po" in (repo / rel_repo).read_text(encoding="utf-8")


def test_impediment_max_cycles_stops_cleanly(tmp_path):
    """Impedimentos recorrentes acima de max_impediment_cycles encerram o workflow sem loop infinito."""
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    gf = _init_git_with_develop(repo)
    approver = AutoApprover()
    builder = OkBuilder()

    class AlwaysImpededLLM(LLMProvider):
        def complete(self, prompt, *, system=None, model=None):
            sys_txt = system or ""
            if "verificador de readiness" in sys_txt:
                return LLMResponse(text=READY)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text=PRESENT)
            if "agente 'po-refiner'" in sys_txt:
                return LLMResponse(text=_story("CLI-48"))
            if "agente 'tech-lead'" in sys_txt:
                if "paralisaram a execução devido a impedimentos" in prompt:
                    updated = json.loads(_design("CLI-48", [
                        {"id": "T1", "title": "Task", "description": "d", "parallelizable": True, "covers_criteria": ["AC-1"]},
                    ]))
                    return LLMResponse(text=json.dumps({
                        "demand_key": "CLI-48",
                        "outcome": "resolved",
                        "analysis": "Tentativa técnica.",
                        "updated_design": updated,
                        "tasks_to_rerun": ["T1"],
                    }))
                return LLMResponse(text=_design("CLI-48", [
                    {"id": "T1", "title": "Task", "description": "d", "parallelizable": True, "covers_criteria": ["AC-1"]},
                ]))
            if "agente 'qa-explorer'" in sys_txt:
                return LLMResponse(text=_plan("CLI-48"))
            if "agente 'dev-t1'" in sys_txt:
                return LLMResponse(text=json.dumps({
                    "task_id": "T1",
                    "summary": "Sempre impedido",
                    "execution_status": "impeded",
                    "impediment": {
                        "category": "technical",
                        "summary": "Impedimento recorrente",
                        "details": "Detalhe",
                    },
                }))
            raise AssertionError(f"Chamada inesperada: {sys_txt[:120]}")

    demand = Demand(key="CLI-48", title="Loop limite", description="Garante limite de ciclos de impedimento.")
    wf = run_squad_workflow(demand, repo, AlwaysImpededLLM(), approver, builder=builder, run_build=True, resume=False, max_impediment_cycles=2, gitflow=gf)

    assert wf.status == "impediment:max_cycles"
    assert wf.impediment_cycles == 2
