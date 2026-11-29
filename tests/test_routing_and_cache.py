"""Testes das Fases 1-4: ModelRouter, Prefix Caching, Sessões Persistentes de Retry e Cache SQLite."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import subprocess

from pydantic import BaseModel
import pytest
from typer.testing import CliRunner

from squad.agents.dev.agent import DevAgent
from squad.cli.main import app
from squad.core.agent import BaseAgent, Status, Usage
from squad.core.approval import AutoApprover
from squad.core.cache import LLMCache, compute_repo_fingerprint
from squad.core.config import AgentConfig, load_agent_config
from squad.core.llm import (
    AntigravityProvider,
    ClaudeCodeProvider,
    LLMError,
    LLMProvider,
    LLMResponse,
    call_llm,
)
from squad.core.routing import (
    ModelRouter,
    ModelsConfig,
    RoleOverride,
    TierSpec,
    load_models_config,
    save_default_models_config,
)
from squad.core.sandbox import BuildResult
from squad.evals.runner import EvalCaseResult, EvalRunReport, format_eval_markdown
from squad.models import DevInput, DevTask, RefinedStory, TechDesign
from squad.rag.indexer import index_repo
from squad.workflow.orchestrator import SquadWorkflowResult
from squad.workflow.report import format_terminal_summary, generate_delivery_report


# ---------------- Fase 1: ModelRouter e agent.yaml ----------------
def test_builtin_agent_yaml_tiers():
    base = Path(__file__).resolve().parents[1] / "src" / "squad" / "agents"
    expected = {
        "po": ("balanced", "fast", False),
        "techlead": ("reasoning", "fast", False),
        "dev": ("balanced", "fast", True),
        "qa_explorer": ("fast", "fast", False),
        "qa_tester": ("balanced", "fast", False),
        "po_acceptor": ("fast", "fast", False),
    }
    for folder, (tier, r_tier, esc) in expected.items():
        cfg = load_agent_config(base / folder)
        assert cfg.tier == tier
        assert cfg.readiness_tier == r_tier
        assert cfg.escalate_tier_on_retry is esc


def test_model_router_claude_defaults_profiles_and_escalation():
    router = ModelRouter("claude", ModelsConfig())
    assert router.resolve("qa-explorer", default_tier="fast").model == "haiku"
    assert router.resolve("qa-explorer", default_tier="fast").effort == "low"
    assert router.resolve("po-refiner", default_tier="balanced").model == "sonnet"
    assert router.resolve("po-refiner", default_tier="balanced").effort == "medium"
    assert router.resolve("tech-lead", default_tier="reasoning").model == "opus"
    assert router.resolve("tech-lead", default_tier="reasoning").effort == "high"
    # Retry escalation em Dev: balanced (sonnet/medium) -> reasoning (opus/high)
    r_retry = router.resolve("dev-task-1", stage="retry", default_tier="balanced", escalate_on_retry=True)
    assert r_retry.tier == "reasoning"
    assert r_retry.model == "opus"
    assert r_retry.effort == "high"
    # Review do Tech Lead sempre reasoning
    assert router.resolve("tech-lead", stage="review", default_tier="balanced").model == "opus"

    eco = ModelRouter("claude", ModelsConfig(), profile="eco")
    assert eco.resolve("tech-lead", default_tier="reasoning").model == "sonnet"
    assert eco.resolve("tech-lead", default_tier="reasoning").effort == "low"
    assert eco.resolve("dev", default_tier="balanced").model == "haiku"

    qual = ModelRouter("claude", ModelsConfig(), profile="quality")
    assert qual.resolve("dev", default_tier="balanced").model == "opus"
    assert qual.resolve("dev", default_tier="balanced").effort == "high"
    # Readiness permanece enxuto mesmo em quality
    assert qual.resolve("po-refiner", stage="readiness", default_tier="fast").model == "haiku"

    with pytest.raises(ValueError):
        ModelRouter("claude", ModelsConfig(), profile="turbo")


def test_model_router_precedence_and_models_yaml(tmp_path: Path):
    cfg_file = tmp_path / "models.yaml"
    save_default_models_config(cfg_file)
    loaded = load_models_config(cfg_file)
    assert loaded.default_profile == "balanced"
    assert loaded.providers["claude"]["reasoning"].model == "opus"
    assert loaded.providers["agy"]["fast"].effort == "low"
    assert loaded.providers["agy"]["balanced"].effort == "low"
    assert loaded.providers["agy"]["reasoning"].effort == "medium"

    agy_bal = ModelRouter("agy", ModelsConfig())
    assert agy_bal.resolve("dev", default_tier="balanced").effort == "low"
    assert agy_bal.resolve("tech-lead", default_tier="reasoning").effort == "medium"
    assert agy_bal.resolve("dev", stage="retry", default_tier="balanced", escalate_on_retry=True).effort == "medium"
    agy_qual = ModelRouter("agy", ModelsConfig(), profile="quality")
    assert agy_qual.resolve("tech-lead", default_tier="reasoning").effort == "high"

    custom = ModelsConfig(
        providers={"agy": {"balanced": TierSpec(model="gemini-3-flash", effort="medium")}},
        roles={"tech-lead": RoleOverride(model="gemini-3-pro", effort="high")},
    )
    # 1. Provider tier do models.yaml
    r1 = ModelRouter("agy", custom).resolve("dev", default_tier="balanced")
    assert r1.model == "gemini-3-flash" and r1.source == "models.yaml"
    # 2. Override do agent.yaml vence provider tier
    r2 = ModelRouter("agy", custom).resolve("dev", default_tier="balanced", agent_model="custom-dev-model")
    assert r2.model == "custom-dev-model" and r2.source == "agent.yaml"
    # 3. Override cirúrgico de papel em models.yaml vence agent.yaml
    r3 = ModelRouter("agy", custom).resolve("tech-lead", default_tier="reasoning", agent_model="ignored")
    assert r3.model == "gemini-3-pro" and r3.effort == "high" and r3.source == "models.yaml:role"
    # 4. Flags da CLI têm precedência máxima
    r4 = ModelRouter("agy", custom, cli_model="cli-forced", cli_effort="low").resolve("tech-lead", default_tier="reasoning")
    assert r4.model == "cli-forced" and r4.effort == "low" and r4.source == "cli:--model"


# ---------------- Fase 2: Prefix Caching (ordem estática -> dinâmica) ----------------
class _DummyIn(BaseModel):
    key: str


class _DummyOut(BaseModel):
    answer: str


class _DummyAgent(BaseAgent[_DummyIn, _DummyOut]):
    InputModel = _DummyIn
    OutputModel = _DummyOut

    def __init__(self, llm: LLMProvider, *, ctx: str = "STATIC_RAG_BLOCK"):
        cfg = AgentConfig(
            name="dummy",
            role="Dummy",
            description="Responder",
            max_retries=2,
            llm_readiness=False,
            require_approval=False,
            tier="balanced",
        )
        super().__init__(llm, AutoApprover(), config=cfg)
        self._ctx = ctx

    def gather_context(self, data: _DummyIn) -> str:
        return self._ctx


def test_prefix_caching_prompt_ordering():
    class _SpyLLM(LLMProvider):
        def __init__(self):
            self.prompts: list[str] = []

        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
            self.prompts.append(prompt)
            return LLMResponse(text='{"answer":"ok"}')

    spy = _SpyLLM()
    ag = _DummyAgent(spy, ctx="RAG_ESTATICO_123")
    built = ag.build_task_prompt(_DummyIn(key="D-1"))
    idx_rag = built.index("## Contexto do repositório (RAG)")
    idx_schema = built.index("## Contrato de saída (JSON Schema)")
    idx_input = built.index("## Entrada")
    assert idx_rag < idx_schema < idx_input

    out, errs = ag.run_structured_task(_DummyIn(key="D-2"), _DummyOut, "Faca X", Usage(), extra_context="CTX_AUX")
    assert out is not None and not errs
    p = spy.prompts[-1]
    assert p.index("## Contexto do repositório (RAG)") < p.index("## Contrato de saída (JSON Schema)") < p.index("## Entrada")


# ---------------- Fase 3: Sessões persistentes de retry e fallback stateless ----------------
def test_agy_and_claude_session_cli_flags(monkeypatch):
    captured: list[tuple[list[str], str]] = []

    # Mock AntigravityProvider._run_agy_process
    def fake_run_agy(self, cmd, workdir):
        captured.append((list(cmd), workdir))
        return 0, json.dumps({"status": "SUCCESS", "response": '{"ok": true}', "conversation_id": "conv-abc"}), ""

    monkeypatch.setattr(AntigravityProvider, "_run_agy_process", fake_run_agy)
    agy = AntigravityProvider()
    r1 = agy.complete("PROMPT_1", system="SYS_1", effort="medium", persist_session=True)
    assert r1.session_id == "conv-abc"
    assert "--effort" in captured[-1][0] and "medium" in captured[-1][0]
    assert "--conversation" not in captured[-1][0]
    assert "<instrucoes_do_sistema>" in captured[-1][0][-1]

    r2 = agy.complete("DELTA_FIX", system="SYS_1", effort="medium", session_id="conv-abc")
    assert "--conversation" in captured[-1][0] and "conv-abc" in captured[-1][0]
    # Delta enviado direto sem repetir bloco <instrucoes_do_sistema>
    assert captured[-1][0][-1] == "-p=DELTA_FIX"

    # Mock ClaudeCodeProvider subprocess.run
    claude_cmds: list[tuple[list[str], str]] = []

    def fake_subproc(cmd, *, input=None, **kwargs):
        claude_cmds.append((list(cmd), str(input)))
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"result": '{"ok": true}', "session_id": "sess-999", "usage": {"input_tokens": 10, "output_tokens": 5}}),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_subproc)
    cl = ClaudeCodeProvider()
    cl.complete("ONE_SHOT", system="S", persist_session=False)
    assert "--no-session-persistence" in claude_cmds[-1][0]

    cr1 = cl.complete("TRY_1", system="S", effort="high", persist_session=True)
    assert cr1.session_id == "sess-999"
    assert "--no-session-persistence" not in claude_cmds[-1][0]
    assert "--effort" in claude_cmds[-1][0] and "high" in claude_cmds[-1][0]

    cl.complete("DELTA_2", system="S", session_id="sess-999")
    assert "--resume" in claude_cmds[-1][0] and "sess-999" in claude_cmds[-1][0]
    assert "--no-session-persistence" not in claude_cmds[-1][0]
    assert claude_cmds[-1][1] == "DELTA_2"


def test_agent_retry_uses_delta_session_and_falls_back_stateless():
    class _SessionSpyLLM(LLMProvider):
        provider_name = "agy"

        def __init__(self, fail_resume: bool = False):
            self.calls: list[dict] = []
            self.fail_resume = fail_resume

        def complete(
            self,
            prompt: str,
            *,
            system: str | None = None,
            model: str | None = None,
            effort: str | None = None,
            session_id: str | None = None,
            persist_session: bool = False,
        ) -> LLMResponse:
            self.calls.append(
                {
                    "prompt": prompt,
                    "session_id": session_id,
                    "persist_session": persist_session,
                    "model": model,
                    "effort": effort,
                }
            )
            if len(self.calls) == 1:
                return LLMResponse(text='{"wrong": 1}', session_id="conv-42", input_tokens=100, output_tokens=20)
            if session_id and self.fail_resume:
                raise LLMError("conversation not found")
            return LLMResponse(text='{"answer": "fixed"}', session_id=session_id or "conv-new", input_tokens=30, output_tokens=15)

    # Caminho feliz: tentativa 2 usa session_id="conv-42" e envia apenas delta enxuto
    llm_ok = _SessionSpyLLM(fail_resume=False)
    res_ok = _DummyAgent(llm_ok).run({"key": "K-1"})
    assert res_ok.status == Status.DONE and res_ok.output.answer == "fixed"
    assert len(llm_ok.calls) == 2
    assert llm_ok.calls[0]["persist_session"] is True
    assert llm_ok.calls[1]["session_id"] == "conv-42"
    assert "## Contrato de saída (JSON Schema)" not in llm_ok.calls[1]["prompt"]

    # Fallback stateless: se --conversation falhar, reexecuta sem session_id com prompt completo
    llm_fb = _SessionSpyLLM(fail_resume=True)
    res_fb = _DummyAgent(llm_fb).run({"key": "K-2"})
    assert res_fb.status == Status.DONE and res_fb.output.answer == "fixed"
    assert len(llm_fb.calls) == 3
    assert llm_fb.calls[1]["session_id"] == "conv-42"
    assert llm_fb.calls[2]["session_id"] is None
    assert "## Contrato de saída (JSON Schema)" in llm_fb.calls[2]["prompt"]


def test_dev_agent_escalates_tier_on_final_retry(tmp_path: Path):
    repo = tmp_path / "api"
    (repo / "src" / "main" / "java" / "com" / "ex").mkdir(parents=True)
    (repo / "pom.xml").write_text("<project/>", encoding="utf-8")

    class _DevEscalationLLM(LLMProvider):
        provider_name = "claude"

        def __init__(self):
            self.router = ModelRouter("claude", ModelsConfig())
            self.calls: list[dict] = []

        def complete(
            self,
            prompt: str,
            *,
            system: str | None = None,
            model: str | None = None,
            effort: str | None = None,
            session_id: str | None = None,
            persist_session: bool = False,
        ) -> LLMResponse:
            self.calls.append({"model": model, "effort": effort, "session_id": session_id})
            return LLMResponse(
                text=json.dumps(
                    {
                        "task_id": "TASK-1",
                        "summary": "Impl",
                        "changes": [
                            {
                                "path": "src/main/java/com/ex/Foo.java",
                                "action": "create",
                                "content": "package com.ex;\npublic class Foo {}\n",
                            }
                        ],
                        "tests_added_or_updated": [],
                        "notes": "",
                    }
                ),
                session_id=f"s-{len(self.calls)}",
                model_used=model or "",
                effort_used=effort or "",
            )

    class _FlakyBuilder:
        def __init__(self):
            self.runs = 0

        def run(self, repo_path: Path, *, test_classes: list[str] | None = None) -> BuildResult:
            self.runs += 1
            if self.runs < 3:
                return BuildResult(ok=False, returncode=1, output="compilation error")
            return BuildResult(ok=True, returncode=0, output="BUILD SUCCESS")

    llm = _DevEscalationLLM()
    dev = DevAgent(llm, AutoApprover(), repo=repo, builder=_FlakyBuilder(), run_build=True)
    dev.config.llm_readiness = False
    dev.config.require_approval = False
    dev.config.max_retries = 2

    task = DevTask(
        id="TASK-1",
        title="Criar Foo",
        description="Criar classe Foo",
        files_hint=["src/main/java/com/ex/Foo.java"],
    )
    res = dev.run(
        DevInput(
            demand_key="DEV-1",
            task=task,
            design_summary="Design Foo",
            approach="Criar classe Foo",
        )
    )
    assert res.status == Status.DONE
    assert len(llm.calls) == 3
    # Tentativa 1: balanced (sonnet/medium)
    assert llm.calls[0]["model"] == "sonnet" and llm.calls[0]["effort"] == "medium"
    # Tentativa 2: balanced mantendo sessao da tentativa 1
    assert llm.calls[1]["model"] == "sonnet" and llm.calls[1]["session_id"] == "s-1"
    # Tentativa 3 (ultima): escalou para reasoning (opus/high) e resetou sessao (None)
    assert llm.calls[2]["model"] == "opus" and llm.calls[2]["effort"] == "high"
    assert llm.calls[2]["session_id"] is None
    assert "sonnet(medium)" in res.usage.models_used
    assert "opus(high)" in res.usage.models_used


# ---------------- Fase 4: Cache SQLite, Invalidação por Repo Fingerprint, Relatórios e CLI ----------------
def test_llm_cache_hit_miss_ttl_lru_and_repo_invalidation(tmp_path: Path):
    cache_db = tmp_path / "cache.db"
    cache = LLMCache(cache_db, ttl_seconds=60.0, max_entries=10)

    k1 = LLMCache.make_key(provider="claude", model="sonnet", effort="medium", repo_fp="abc", system="S", prompt="P")
    assert cache.get(k1, now=1000.0) is None
    cache.put(k1, provider="claude", model="sonnet", effort="medium", repo_fp="abc", response_text='{"ok":1}', input_tokens=500, output_tokens=100, now=1000.0)
    hit = cache.get(k1, now=1010.0)
    assert hit is not None and hit["response_text"] == '{"ok":1}'
    st = cache.stats()
    assert st["entries"] == 1 and st["total_hits"] == 1 and st["tokens_saved"] == 600

    # Expiração por TTL
    assert cache.get(k1, now=1065.0) is None
    assert cache.stats()["entries"] == 0

    # Evicção LRU acima de max_entries=10
    for i in range(12):
        ki = LLMCache.make_key(provider="agy", model="", effort="low", repo_fp="r", system="S", prompt=f"P-{i}")
        cache.put(ki, provider="agy", model="", effort="low", repo_fp="r", response_text=f"R-{i}", now=2000.0 + i)
    assert cache.stats()["entries"] == 10
    assert cache.clear() == 10
    assert cache.stats()["entries"] == 0

    # Invalidação automática via fingerprint do repositório indexado
    repo = tmp_path / "java-repo"
    java_file = repo / "src" / "main" / "java" / "com" / "ex" / "Cliente.java"
    java_file.parent.mkdir(parents=True)
    java_file.write_text("package com.ex;\npublic class Cliente { private Long id; }\n", encoding="utf-8")
    index_repo(repo)
    fp1 = compute_repo_fingerprint(repo)

    class _CountingLLM(LLMProvider):
        provider_name = "claude"

        def __init__(self, c: LLMCache):
            self.cache = c
            self.calls = 0

        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None, effort: str | None = None) -> LLMResponse:
            self.calls += 1
            return LLMResponse(text=f"resp-{self.calls}", input_tokens=200, output_tokens=50, model_used=model or "sonnet", effort_used=effort or "medium")

    llm = _CountingLLM(LLMCache(tmp_path / "e2e_cache.db"))
    r1 = call_llm(llm, "P", system="S", model="sonnet", effort="medium", repo_fingerprint=fp1)
    assert r1.cache_hit_local is False and llm.calls == 1

    r2 = call_llm(llm, "P", system="S", model="sonnet", effort="medium", repo_fingerprint=fp1)
    assert r2.cache_hit_local is True and r2.text == "resp-1" and llm.calls == 1

    # Modificar código Java + reindexar altera repo_fingerprint -> invalida cache!
    java_file.write_text("package com.ex;\npublic class Cliente { private Long id; private String nome; }\n", encoding="utf-8")
    index_repo(repo)
    fp2 = compute_repo_fingerprint(repo)
    assert fp2 != fp1

    r3 = call_llm(llm, "P", system="S", model="sonnet", effort="medium", repo_fingerprint=fp2)
    assert r3.cache_hit_local is False and r3.text == "resp-2" and llm.calls == 2

    # bypass_cache força nova chamada
    r4 = call_llm(llm, "P", system="S", model="sonnet", effort="medium", repo_fingerprint=fp2, bypass_cache=True)
    assert r4.cache_hit_local is False and llm.calls == 3


def test_reports_surface_models_used_and_local_cache_hits(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / ".squad" / "demands" / "R-1").mkdir(parents=True)
    wf = SquadWorkflowResult(
        demand_key="R-1",
        status="done",
        usage=Usage(
            input_tokens=1000,
            output_tokens=200,
            local_cache_hits=3,
            models_used=["haiku (low)", "sonnet (medium)", "opus (high)"],
        ),
    )
    rep_path = generate_delivery_report(repo, wf)
    md = rep_path.read_text(encoding="utf-8")
    assert "Local Cache Hits: `3`" in md
    assert "haiku (low), sonnet (medium), opus (high)" in md

    term = format_terminal_summary(repo, wf, rep_path)
    assert "Cache Local: 3 hit(s)" in term
    assert "haiku (low), sonnet (medium), opus (high)" in term

    ev = EvalRunReport(
        run_id="eval-test",
        timestamp="2026-11-29T12:00:00",
        suite_name="suite",
        provider="claude",
        profile="eco",
        passed_count=1,
        total_count=1,
        pass_rate=100.0,
        total_tokens=1200,
        total_local_cache_hits=2,
        results=[EvalCaseResult(case_id="c1", name="C1", demand_key="R-1", passed=True, workflow_status="done", total_tokens=1200)],
    )
    ev_md = format_eval_markdown(ev)
    assert "**Profile:** `eco`" in ev_md
    assert "Local Cache Hits: `2`" in ev_md


def test_cli_models_cache_and_flags(tmp_path: Path):
    runner = CliRunner()

    cfg_path = tmp_path / "models.yaml"
    r_init = runner.invoke(app, ["models", "init", "--path", str(cfg_path)])
    assert r_init.exit_code == 0, r_init.output
    assert cfg_path.is_file()

    # Segunda execução sem --force avisa sem erro
    r_init2 = runner.invoke(app, ["models", "init", "--path", str(cfg_path)])
    assert r_init2.exit_code == 0 and "já existe" in r_init2.output

    r_show = runner.invoke(app, ["models", "show", "--provider", "claude", "--profile", "eco", "--config", str(cfg_path)])
    assert r_show.exit_code == 0, r_show.output
    assert "haiku" in r_show.output and "sonnet" in r_show.output and "eco" in r_show.output

    db_path = tmp_path / "cli_cache.db"
    c = LLMCache(db_path)
    c.put("k1", provider="agy", model="", effort="low", repo_fp="x", response_text="ok", input_tokens=100, output_tokens=50)
    c.get("k1")

    r_stats = runner.invoke(app, ["cache", "stats", "--db", str(db_path)])
    assert r_stats.exit_code == 0, r_stats.output
    assert "Entradas" in r_stats.output and "150" in r_stats.output

    r_clear = runner.invoke(app, ["cache", "clear", "--db", str(db_path)])
    assert r_clear.exit_code == 0 and "1 entrada(s)" in r_clear.output

    r_wf_help = runner.invoke(app, ["run-workflow", "--help"])
    assert r_wf_help.exit_code == 0
    assert "--profile" in r_wf_help.output and "--cache" in r_wf_help.output and "--no-cache" in r_wf_help.output

    r_ev_help = runner.invoke(app, ["eval", "run", "--help"])
    assert r_ev_help.exit_code == 0
    assert "--profile" in r_ev_help.output and "--cache" in r_ev_help.output and "--no-cache" in r_ev_help.output
