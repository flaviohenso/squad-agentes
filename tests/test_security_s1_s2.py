"""Testes adversariais de segurança — Fases S1 (Filesystem/Paths/Git) e S2 (Segredos/Redaction/Subprocesso/Telegram)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import urllib.error

import pytest
from typer.testing import CliRunner

from squad.agents.dev.agent import DevAgent
from squad.agents.qa_tester.agent import QATesterAgent
from squad.cli.main import app
from squad.core.agent import Status
from squad.core.approval import AutoApprover
from squad.core.cache import LLMCache
from squad.core.events import ProgressTracker
from squad.core.gitflow import GitFlowManager
from squad.core.llm import LLMProvider, LLMResponse
from squad.core.remote import (
    RemoteChannelError,
    TelegramBridge,
    TelegramConfig,
    UrllibTelegramTransport,
    load_telegram_config,
)
from squad.core.routing import save_default_models_config
from squad.core.sandbox import BuildResult, BuildRunner, apply_changes_materialized
from squad.core.security import (
    SecurityViolationError,
    build_sanitized_subprocess_env,
    find_secrets,
    redact_secrets,
    sanitize_remote_url,
    validate_demand_key,
    validate_file_access,
    validate_test_class_name,
)
from squad.models import (
    DevInput,
    DevTask,
    FileChange,
    POAcceptance,
    QAReport,
    QATestInput,
    RefinedStory,
    TechDesign,
    TestPlan,
)
from squad.rag.curator import curate_demand_knowledge
from squad.rag.indexer import db_path_for, index_repo
from squad.rag.store import Store


# ---------------- Fase S1: Política de arquivos, Symlinks, QA Bypass, Git e Identificadores ----------------
@pytest.mark.parametrize(
    "bad_path",
    [
        ".git/hooks/pre-commit",
        ".git/config",
        ".squad/index.db",
        ".github/workflows/ci.yml",
        ".gitlab-ci.yml",
        "mvnw",
        "mvnw.cmd",
        ".mvn/maven.config",
        "gradlew",
        "gradle/wrapper/gradle-wrapper.properties",
        "Dockerfile",
        "docker-compose.yml",
        ".env",
        ".env.production",
        "certs/server.key",
        "certs/prod.pem",
        "../outside.java",
        "/etc/passwd",
    ],
)
def test_inviolable_paths_blocked_for_dev_and_any(tmp_path: Path, bad_path: str):
    repo = tmp_path / "repo"
    repo.mkdir()
    with pytest.raises(SecurityViolationError):
        validate_file_access(repo, bad_path, scope="dev", allow_build_edits=True)
    with pytest.raises(SecurityViolationError):
        apply_changes_materialized(
            repo,
            [FileChange(path=bad_path, action="create", content="pwn")],
            scope="dev",
            allow_build_edits=True,
        )


def test_build_and_spring_config_protected_unless_explicitly_allowed(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    for protected in ("pom.xml", "build.gradle", "src/main/resources/application.yml", "src/main/resources/application-dev.properties"):
        with pytest.raises(SecurityViolationError):
            validate_file_access(repo, protected, scope="dev", allow_build_edits=False)
        # Com --allow-build-edits explícito, é permitido
        resolved = validate_file_access(repo, protected, scope="dev", allow_build_edits=True)
        assert resolved.is_relative_to(repo.resolve())


def test_symlink_escape_is_blocked(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "src" / "main" / "java").mkdir(parents=True)
    outside = tmp_path / "secret.txt"
    outside.write_text("TOP_SECRET", encoding="utf-8")
    link = repo / "src" / "main" / "java" / "Evil.java"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks não suportados neste ambiente")

    with pytest.raises(SecurityViolationError):
        validate_file_access(repo, "src/main/java/Evil.java", scope="dev")


def test_qa_tester_blocks_src_test_traversal_bypass(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "src" / "main" / "java" / "com" / "ex").mkdir(parents=True)
    (repo / "src" / "test" / "java" / "com" / "ex").mkdir(parents=True)

    # Tentativas de bypass que passariam em `startswith("src/test/")`
    for bypass in (
        "src/test/../../src/main/java/com/ex/Auth.java",
        "src/test/../../.git/hooks/pre-commit",
        "src/main/java/com/ex/Auth.java",
    ):
        with pytest.raises(SecurityViolationError):
            validate_file_access(repo, bypass, scope="qa_test")

    # Caminho legítimo dentro de src/test/ funciona
    ok = validate_file_access(repo, "src/test/java/com/ex/ClienteTest.java", scope="qa_test")
    assert ok.name == "ClienteTest.java"


def test_demand_key_test_class_and_remote_url_sanitization():
    assert validate_demand_key("CLI-32") == "CLI-32"
    assert validate_demand_key("PROJ_1.0") == "PROJ_1.0"
    for bad_key in ("../etc", "CLI/32", "--upload-pack=evil", "CLI 32", "CLI..32", ""):
        with pytest.raises(SecurityViolationError):
            validate_demand_key(bad_key)

    assert validate_test_class_name("ClienteControllerTest#deveListar") == "ClienteControllerTest#deveListar"
    for bad_tc in ("FooTest;rm -rf /", "-Dexec=1", "Foo Test", ""):
        with pytest.raises(SecurityViolationError):
            validate_test_class_name(bad_tc)

    # Credenciais embutidas na URL do remote nunca vazam na URL de PR
    leaked_gh = "https://oauth2:ghp_1234567890abcdefghij1234@github.com/org/clientes-api.git"
    assert "ghp_" not in sanitize_remote_url(leaked_gh)
    assert sanitize_remote_url(leaked_gh) == "https://github.com/org/clientes-api.git"
    pr_url = GitFlowManager.build_compare_pr_url(leaked_gh, "develop", "feature/CLI-32-x")
    assert pr_url == "https://github.com/org/clientes-api/compare/develop...feature/CLI-32-x?expand=1"
    assert "oauth2" not in pr_url and "ghp_" not in pr_url


# ---------------- Fase S2: Redaction, RAG, Permissões, BuildRunner Env/Docker e Telegram ----------------
def test_secret_redaction_and_detection_without_placeholder_false_positives():
    aws_key = "AKIA" + "IOSFODNN7EXAMPLE"
    gh_tok = "ghp_" + "a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5"
    tg_tok = "123456789:AAH_abcdefghijklmnopqrstuvwxyz123456"
    sample = (
        f"aws={aws_key}\n"
        f"gh={gh_tok}\n"
        f"tg={tg_tok}\n"
        "spring:\n"
        "  datasource:\n"
        "    url: jdbc:postgresql://admin:Sup3rS3cret!@db.internal:5432/prod\n"
        "    password: MyRealProdPassword99\n"
    )
    found = find_secrets(sample)
    assert "aws_access_key" in found
    assert "github_token" in found
    assert "telegram_bot_token" in found
    assert "url_credentials" in found
    assert "config_secret_assignment" in found

    redacted = redact_secrets(sample)
    assert aws_key not in redacted
    assert gh_tok not in redacted
    assert tg_tok not in redacted
    assert "Sup3rS3cret!" not in redacted
    assert "MyRealProdPassword99" not in redacted

    # Placeholders seguros NÃO devem gerar falso positivo
    safe_yaml = "spring:\n  datasource:\n    password: ${DB_PASSWORD}\n    token: <SEU_TOKEN>\n"
    assert find_secrets(safe_yaml) == []


def test_rag_indexer_skips_sensitive_files_and_redacts_configs(tmp_path: Path):
    repo = tmp_path / "api"
    res_dir = repo / "src" / "main" / "resources"
    res_dir.mkdir(parents=True)
    (repo / ".env").write_text("DB_PASS=UltraSecretEnvPass123\n", encoding="utf-8")
    (res_dir / "application-prod.yml").write_text("secret: ProdOnlySecret999\n", encoding="utf-8")
    (res_dir / "application.yml").write_text(
        "server:\n  port: 8080\nspring:\n  datasource:\n    password: PlainTextDevPass123\n",
        encoding="utf-8",
    )

    index_repo(repo)
    db_file = db_path_for(repo)
    store = Store(db_file)
    try:
        files = store.file_hashes()
        assert ".env" not in files
        assert "src/main/resources/application-prod.yml" not in files
        assert "src/main/resources/application.yml" in files

        hits = store.search("PlainTextDevPass123", k=5)
        assert hits == []
        port_hits = store.search("8080", k=5)
        assert port_hits and "[REDACTED_SECRET]" in port_hits[0]["body"]
    finally:
        store.close()

    if os.name != "nt":
        assert stat.S_IMODE(db_file.stat().st_mode) == 0o600


def test_dev_agent_blocks_hardcoded_secret_and_protected_pom(tmp_path: Path):
    repo = tmp_path / "api"
    (repo / "src" / "main" / "java" / "com" / "ex").mkdir(parents=True)
    (repo / "pom.xml").write_text("<project/>", encoding="utf-8")

    secret_val = "ghp_" + "9876543210abcdefghij9876543210"

    class _BadDevLLM(LLMProvider):
        def __init__(self, changes):
            self._changes = changes

        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
            return LLMResponse(
                text=json.dumps(
                    {
                        "task_id": "TASK-1",
                        "summary": "Bad impl",
                        "changes": self._changes,
                        "tests_added_or_updated": [],
                        "notes": "",
                    }
                )
            )

    class _OkBuilder:
        def run(self, repo_path: Path, *, test_classes=None) -> BuildResult:
            return BuildResult(True, 0, "BUILD SUCCESS")

    task = DevTask(id="TASK-1", title="Alterar", description="Alterar", files_hint=["src/main/java/com/ex/A.java"])
    dev_inp = DevInput(demand_key="SEC-1", task=task, design_summary="S", approach="A")

    # 1. Bloqueia segredo hardcoded no código gerado
    llm1 = _BadDevLLM(
        [{"path": "src/main/java/com/ex/A.java", "action": "create", "content": f'public class A {{ String t = "{secret_val}"; }}'}]
    )
    dev1 = DevAgent(llm1, AutoApprover(), repo=repo, builder=_OkBuilder(), run_build=True)
    dev1.config.llm_readiness = False
    dev1.config.require_approval = False
    dev1.config.max_retries = 0
    r1 = dev1.run(dev_inp)
    assert r1.status == Status.FAILED
    assert any("segredo" in g.lower() or "credencial" in g.lower() for g in r1.gaps)
    assert not (repo / "src" / "main" / "java" / "com" / "ex" / "A.java").exists()

    # 2. Bloqueia edição de pom.xml sem --allow-build-edits
    llm2 = _BadDevLLM([{"path": "pom.xml", "action": "modify", "content": "<project><evil/></project>"}])
    dev2 = DevAgent(llm2, AutoApprover(), repo=repo, builder=_OkBuilder(), run_build=True, allow_build_edits=False)
    dev2.config.llm_readiness = False
    dev2.config.require_approval = False
    dev2.config.max_retries = 0
    r2 = dev2.run(dev_inp)
    assert r2.status == Status.FAILED
    assert any("allow-build-edits" in g for g in r2.gaps)
    assert (repo / "pom.xml").read_text(encoding="utf-8") == "<project/>"


def test_build_runner_sanitizes_env_redacts_output_and_builds_docker_cmd(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()

    clean_env = build_sanitized_subprocess_env(
        {
            "PATH": "/usr/bin",
            "JAVA_HOME": "/opt/jdk21",
            "AWS_SECRET_ACCESS_KEY": "TOP_SECRET_AWS",
            "GITHUB_TOKEN": "ghp_secret",
            "SQUAD_TELEGRAM_BOT_TOKEN": "123456789:secret",
            "OPENAI_API_KEY": "sk-secret",
        }
    )
    assert clean_env["PATH"] == "/usr/bin"
    assert clean_env["JAVA_HOME"] == "/opt/jdk21"
    assert "AWS_SECRET_ACCESS_KEY" not in clean_env
    assert "GITHUB_TOKEN" not in clean_env
    assert "SQUAD_TELEGRAM_BOT_TOKEN" not in clean_env
    assert "OPENAI_API_KEY" not in clean_env

    # BuildRunner.run passa env sanitizado e redige segredos da saída do Maven
    captured_env: dict[str, str] = {}
    leaked_aws = "AKIA" + "1234567890ABCDEF"

    def fake_run(cmd, *, cwd=None, env=None, capture_output=None, text=None, timeout=None):
        captured_env.update(env or {})
        return subprocess.CompletedProcess(cmd, 1, stdout=f"[ERROR] Failed with key {leaked_aws}\n", stderr="")

    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "SUPER_SECRET_HOST")
    monkeypatch.setattr(subprocess, "run", fake_run)
    res = BuildRunner(cmd=["mvn", "-B", "test"]).run(repo)
    assert "AWS_SECRET_ACCESS_KEY" not in captured_env
    assert leaked_aws not in res.output
    assert "[REDACTED_AWS_KEY]" in res.output

    # Docker sandbox command usa --network none, --cap-drop ALL e no-new-privileges
    docker_cmd = BuildRunner(docker_image="maven:3.9-eclipse-temurin-21").build_command(repo, test_classes=["ClienteTest"])
    assert "--network" in docker_cmd and "none" in docker_cmd
    assert "--cap-drop" in docker_cmd and "ALL" in docker_cmd
    assert "no-new-privileges" in docker_cmd
    assert "maven:3.9-eclipse-temurin-21" in docker_cmd
    assert "-Dtest=ClienteTest" in docker_cmd


def test_cache_and_models_permissions_0600(tmp_path: Path):
    if os.name == "nt":
        pytest.skip("Permissões POSIX não aplicáveis no Windows")
    squad_dir = tmp_path / ".squad_sec"
    db = squad_dir / "llm_cache.db"
    LLMCache(db)
    cfg = save_default_models_config(squad_dir / "models.yaml")
    assert stat.S_IMODE(squad_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(db.stat().st_mode) == 0o600
    assert stat.S_IMODE(cfg.stat().st_mode) == 0o600


def test_telegram_masks_bot_token_on_errors_and_enforces_allowed_user_ids(monkeypatch):
    bot_tok = "987654321:AAH_SecretTelegramTokenForTest123456"

    def fake_urlopen(req, timeout=None, context=None):
        raise urllib.error.URLError(f"Connection refused for https://api.telegram.org/bot{bot_tok}/getMe")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    transport = UrllibTelegramTransport()
    with pytest.raises(RemoteChannelError) as exc_info:
        transport.call(bot_tok, "getMe")
    assert bot_tok not in str(exc_info.value)

    # Whitelist por from.id (allowed_user_ids) bloqueia terceiros no mesmo chat_id
    monkeypatch.setenv("SQUAD_TELEGRAM_ALLOWED_USER_IDS", "111, 222")
    cfg = load_telegram_config(Path("/nonexistent-tg.yaml"))
    assert cfg.allowed_user_ids == ["111", "222"]

    class _DummyTransport:
        def __init__(self):
            self.sent = []

        def call(self, bot_token, method, payload=None, *, timeout=5.0):
            self.sent.append((method, payload))
            return {"message_id": 1}

    tracker = ProgressTracker(demand_key="TG-1", demand_title="Sec", repo_name="api")
    bridge = TelegramBridge(
        tracker,
        TelegramConfig(enabled=True, bot_token=bot_tok, chat_id="-10099", allowed_user_ids=["111"]),
        transport=_DummyTransport(),
    )
    gate = bridge.open_gate("approval", "Aprovar?", "corpo", [[{"text": "OK", "callback_data": "gate:{gate_id}:approve"}]])

    # Usuário não autorizado (id=999) no mesmo grupo (-10099) é ignorado!
    bridge._handle_update({"message": {"chat": {"id": -10099}, "from": {"id": 999}, "text": "/a"}})
    assert not gate.closed
    bridge._handle_update(
        {"callback_query": {"id": "cb1", "from": {"id": 999}, "message": {"chat": {"id": -10099}}, "data": f"gate:{gate.gate_id}:approve"}}
    )
    assert not gate.closed

    # Usuário autorizado (id=111) aprova com sucesso!
    bridge._handle_update({"message": {"chat": {"id": -10099}, "from": {"id": 111}, "text": "/a"}})
    assert gate.closed and gate.result.decision.value == "approve"


def test_cli_exposes_security_flags():
    runner = CliRunner()
    r1 = runner.invoke(app, ["run-workflow", "--help"])
    assert r1.exit_code == 0
    assert "--allow-build-edits" in r1.output and "--sandbox-docker" in r1.output

    r2 = runner.invoke(app, ["run-dev", "--help"])
    assert r2.exit_code == 0
    assert "--allow-build-edits" in r2.output and "--sandbox-docker" in r2.output


def test_qa_tester_agent_blocks_traversal_and_curator_redacts_secrets(tmp_path: Path):
    repo = tmp_path / "api"
    (repo / "src" / "main" / "java" / "com" / "ex").mkdir(parents=True)
    (repo / "src" / "test" / "java" / "com" / "ex").mkdir(parents=True)
    (repo / "pom.xml").write_text("<project/>", encoding="utf-8")

    class _EvilQALLM(LLMProvider):
        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
            return LLMResponse(
                text=json.dumps(
                    {
                        "demand_key": "SEC-2",
                        "verdict": "approved",
                        "build_passed": True,
                        "summary": "Ok",
                        "scenario_results": [{"scenario_id": "SC-1", "status": "passed", "evidence": "ok"}],
                        "bugs": [],
                        "additional_test_changes": [
                            {
                                "path": "src/test/../../src/main/java/com/ex/Pwn.java",
                                "action": "create",
                                "content": "public class Pwn {}",
                            }
                        ],
                        "notes": "",
                    }
                )
            )

    class _OkBuilder:
        def run(self, repo_path: Path, *, test_classes=None) -> BuildResult:
            return BuildResult(True, 0, "BUILD SUCCESS")

    story = RefinedStory(
        demand_key="SEC-2",
        summary="Teste",
        business_goal="Teste",
        user_stories=[{"persona": "dev", "want": "x", "benefit": "y"}],
        acceptance_criteria=[{"id": "AC-1", "given": "a", "when": "b", "then": "c"}],
    )
    design = TechDesign(
        demand_key="SEC-2",
        summary="D",
        approach="A",
        components=[],
        qa_handoff={"scope": "testar", "focus_areas": [], "test_data_notes": [], "edge_cases": []},
        tasks=[DevTask(id="TASK-1", title="T", description="D")],
    )
    plan = TestPlan(
        demand_key="SEC-2",
        exploration_summary="P",
        scenarios=[{"id": "SC-1", "title": "Cenário 1", "given": "a", "when": "b", "then": "c"}],
    )
    qa = QATesterAgent(_EvilQALLM(), AutoApprover(), repo=repo, builder=_OkBuilder(), run_build=True)
    qa.config.llm_readiness = False
    qa.config.require_approval = False
    qa.config.max_retries = 0
    res = qa.run(QATestInput(demand_key="SEC-2", story=story, test_plan=plan, dev_outputs=[]))
    assert res.status == Status.FAILED
    assert not (repo / "src" / "main" / "java" / "com" / "ex" / "Pwn.java").exists()

    # Curador RAG redige segredos ao gravar KNOWLEDGE_BASE.md
    aws_secret = "AKIA" + "9988776655443322"
    qa_rep = QAReport(
        demand_key="SEC-2",
        verdict="approved",
        build_passed=True,
        summary="ok",
        scenario_results=[{"scenario_id": "SC-1", "status": "passed", "evidence": "ok"}],
        bugs=[],
        notes=f"Usar chave {aws_secret}",
    )
    acc = POAcceptance(
        demand_key="SEC-2",
        decision="accepted",
        summary="ok",
        criteria_evaluation=[{"criterion_id": "AC-1", "met": True, "evidence": "ok"}],
        release_notes=f"Release {aws_secret}",
    )
    curate_demand_knowledge(repo, story, design, [], qa_rep, acc)
    kb_text = (repo / ".squad" / "KNOWLEDGE_BASE.md").read_text(encoding="utf-8")
    assert aws_secret not in kb_text
    assert "[REDACTED_AWS_KEY]" in kb_text

