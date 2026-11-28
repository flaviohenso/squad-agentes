"""Testes para ingestão offline do Jira (Fase A): .txt, .md, .xml, ADF aprimorado e alertas."""
from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

import squad.cli.main as cli_main
from squad.core.approval import AutoApprover
from squad.core.llm import LLMProvider, LLMResponse
from squad.models import Demand, adf_to_text
from squad.workflow.intake import clean_jira_wiki_markup, load_demand_file

from conftest import create_sample_java_repo

READY = json.dumps({"ready": True, "gaps": []})
PRESENT = json.dumps({"understanding": "u", "plan": ["p"], "deliverables": ["d"]})


def test_adf_to_text_and_from_jira_rich_fields():
    issue = {
        "key": "CLI-110",
        "fields": {
            "summary": "Consultar resumo de clientes",
            "issuetype": {"name": "Story"},
            "priority": {"name": "High"},
            "reporter": {"displayName": "Ana"},
            "labels": ["api"],
            "components": [{"name": "clientes-api"}],
            "attachment": [{"filename": "contrato-api.yaml"}],
            "parent": {"key": "CLI-100", "fields": {"summary": "Épico Cadastro"}},
            "description": {
                "type": "doc",
                "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": "Resumo para dashboard."}]},
                    {
                        "type": "bulletList",
                        "content": [
                            {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Retornar total"}]}]},
                            {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Retornar ativos"}]}]},
                        ],
                    },
                    {
                        "type": "codeBlock",
                        "attrs": {"language": "json"},
                        "content": [{"type": "text", "text": '{"total": 10}'}],
                    },
                ],
            },
            "comment": {
                "comments": [
                    {
                        "author": {"displayName": "Carlos TechLead"},
                        "created": "2026-11-28T10:00:00.000-0300",
                        "body": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Usar GET /resumo"}]}]},
                    }
                ]
            },
        },
    }
    d = Demand.from_jira(issue)
    assert d.key == "CLI-110"
    assert d.labels == ["api", "clientes-api"]
    assert "- Retornar total" in d.description and "- Retornar ativos" in d.description
    assert "```json" in d.description and '{"total": 10}' in d.description
    assert d.attachments == ["contrato-api.yaml"]
    assert any("parent:CLI-100" in lk for lk in d.links)
    assert any("[Carlos TechLead | 2026-11-28] Usar GET /resumo" in c for c in d.comments)


def test_clean_jira_wiki_markup_and_load_txt_export(tmp_path: Path):
    txt_file = tmp_path / "PROJ-401-resumo.txt"
    txt_file.write_text(
        """Chave: PROJ-401
Título: Endpoint de resumo de clientes
Tipo: Story
Prioridade: High
Relator: Tech Lead Corporativo
Componentes: clientes-api, metricas

h2. Descrição
Como consumidor da API, preciso de um endpoint GET /api/v1/clientes/resumo para obter totais.
{code:json}
{"total": 10, "ativos": 7, "inativos": 3}
{code}

Critérios de Aceite:
* AC-1: Dado clientes cadastrados; Quando chamar GET /api/v1/clientes/resumo; Então retorna HTTP 200 OK com totais.
* AC-2: Deve incluir clientes ativos e inativos separadamente.

Regras de Negócio:
- Somente leitura sem alteração de schema.

Especificação Técnica:
- Criar record ClienteResumoResponse e método @Transactional(readOnly = true) no ClienteService.

Comentários:
- [TechLead] Reutilizar ClienteRepository.countByAtivo(true).
""",
        encoding="utf-8",
    )

    loaded = load_demand_file(txt_file)
    d = loaded.demand
    assert loaded.source_format == "text"
    assert d.key == "PROJ-401"
    assert d.title == "Endpoint de resumo de clientes"
    assert d.priority == "High"
    assert "clientes-api" in d.labels and "metricas" in d.labels
    assert "## Descrição" not in d.description and "```json" in d.description
    assert len(d.acceptance_criteria) == 2
    assert d.business_rules == ["Somente leitura sem alteração de schema."]
    assert isinstance(d.technical_spec, str) and "ClienteResumoResponse" in d.technical_spec
    assert any("countByAtivo" in c for c in d.comments)
    assert loaded.warnings == []

    # Wiki markup inline
    cleaned = clean_jira_wiki_markup("h3. Contrato\n[Docs|https://example.com/api]\n{noformat}ok{noformat}")
    assert "### Contrato" in cleaned and "[Docs](https://example.com/api)" in cleaned and "```ok```" in cleaned


def test_load_txt_with_cp1252_free_format_and_warnings(tmp_path: Path):
    p = tmp_path / "CLI-402.txt"
    raw = (
        "CLI-402 - Validar bloqueio de cliente\n"
        "Necessário validar situação cadastral conforme print em anexo (!tela.png!) e link https://empresa.atlassian.net/wiki/spaces/API\n\n"
        "Critérios de aceite:\n"
        "- Retornar 422 se bloqueado\n"
    )
    p.write_bytes(raw.encode("cp1252"))
    loaded = load_demand_file(p)
    assert loaded.demand.key == "CLI-402"
    assert loaded.demand.title == "Validar bloqueio de cliente"
    assert loaded.demand.acceptance_criteria == ["Retornar 422 se bloqueado"]
    assert any("tela.png" in w for w in loaded.warnings)
    assert any("confluence" in w.lower() or "wiki" in w.lower() for w in loaded.warnings)


def test_load_jira_xml_export_with_customfields_and_attachments(tmp_path: Path):
    xml_path = tmp_path / "CLI-403.xml"
    xml_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<rss version="0.92">
  <channel>
    <item>
      <title>[CLI-403] Consultar histórico de status</title>
      <key>CLI-403</key>
      <summary>Consultar histórico de status</summary>
      <type>Story</type>
      <priority>Medium</priority>
      <reporter>Maria PO</reporter>
      <description>&lt;p&gt;Expor endpoint de consulta.&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Acesso somente leitura&lt;/li&gt;&lt;/ul&gt;</description>
      <component>clientes-api</component>
      <labels><label>auditoria</label></labels>
      <parent>CLI-400</parent>
      <attachments><attachment name="diagrama.png"/></attachments>
      <comments>
        <comment author="João" created="2026-11-28 09:00">Seguir ProblemDetail RFC 9457</comment>
      </comments>
      <customfields>
        <customfield>
          <customfieldname>Critérios de Aceite</customfieldname>
          <customfieldvalues>
            <customfieldvalue>&lt;ul&gt;&lt;li&gt;GET retorna 200 OK&lt;/li&gt;&lt;li&gt;ID inexistente retorna 404&lt;/li&gt;&lt;/ul&gt;</customfieldvalue>
          </customfieldvalues>
        </customfield>
      </customfields>
    </item>
  </channel>
</rss>
""",
        encoding="utf-8",
    )
    loaded = load_demand_file(xml_path)
    d = loaded.demand
    assert loaded.source_format == "xml"
    assert d.key == "CLI-403"
    assert d.title == "Consultar histórico de status"
    assert "- Acesso somente leitura" in d.description
    assert "auditoria" in d.labels and "clientes-api" in d.labels
    assert d.acceptance_criteria == ["GET retorna 200 OK", "ID inexistente retorna 404"]
    assert d.attachments == ["diagrama.png"]
    assert any("diagrama.png" in w for w in loaded.warnings)
    assert any("parent:CLI-400" in lk for lk in d.links)
    assert any("[João | 2026-11-28 09:00] Seguir ProblemDetail RFC 9457" in c for c in d.comments)


def test_load_demand_file_optional_llm_parse_text(tmp_path: Path):
    txt = tmp_path / "RAW-50.txt"
    txt.write_text("O tech lead pediu para criar endpoint de saúde customizado na api de clientes.", encoding="utf-8")

    class ExtractorLLM(LLMProvider):
        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
            return LLMResponse(
                text=json.dumps({
                    "key": "RAW-50",
                    "title": "Endpoint de saúde customizado",
                    "description": "Criar endpoint de saúde customizado na API de clientes.",
                    "labels": ["clientes-api"],
                    "acceptance_criteria": ["GET /api/v1/clientes/health retorna 200 OK"],
                }),
                input_tokens=15,
                output_tokens=10,
            )

    loaded = load_demand_file(txt, llm=ExtractorLLM(), parse_text=True)
    assert loaded.demand.key == "RAW-50"
    assert loaded.demand.acceptance_criteria == ["GET /api/v1/clientes/health retorna 200 OK"]


def test_cli_parse_demand_workspace_route_and_run_demand_with_txt(tmp_path: Path, monkeypatch):
    repo = create_sample_java_repo(tmp_path / "clientes-api")
    ws_file = tmp_path / "workspace.json"
    monkeypatch.setenv("SQUAD_WORKSPACE_FILE", str(ws_file))

    runner = CliRunner()
    add_res = runner.invoke(cli_main.app, ["workspace", "add", str(repo), "--tag", "clientes"])
    assert add_res.exit_code == 0, add_res.output

    txt = tmp_path / "CLI-501.txt"
    txt.write_text(
        "Chave: CLI-501\n"
        "Título: Contar clientes ativos\n"
        "Labels: clientes, clientes-api\n\n"
        "Descrição:\nExpor GET /api/v1/clientes/contagem-ativos no ClienteController.\n\n"
        "Critérios de Aceite:\n- GET retorna 200 OK com total\n",
        encoding="utf-8",
    )

    out_json = tmp_path / "converted.json"
    parse_res = runner.invoke(cli_main.app, ["parse-demand", str(txt), "-o", str(out_json)])
    assert parse_res.exit_code == 0, parse_res.output
    assert Demand.model_validate_json(out_json.read_text(encoding="utf-8")).key == "CLI-501"

    route_res = runner.invoke(cli_main.app, ["workspace", "route", str(txt)])
    assert route_res.exit_code == 0 and "clientes-api" in route_res.output

    class FakeRefLLM(LLMProvider):
        def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
            if "verificador de readiness" in (system or ""):
                return LLMResponse(text=READY)
            if "Apresente-se ao time:" in prompt:
                return LLMResponse(text=PRESENT)
            return LLMResponse(
                text=json.dumps({
                    "demand_key": "CLI-501",
                    "summary": "Design CLI-501",
                    "approach": "Spring Boot",
                    "components": [{"name": "ClienteController", "layer": "controller", "change": "modify", "description": "ok"}],
                    "tasks": [{"id": "T1", "title": "t", "description": "d", "covers_criteria": ["AC-1"]}],
                    "qa_handoff": {"scope": "ok"},
                })
            )

    monkeypatch.setattr(cli_main, "create_llm_provider", lambda provider="auto", default_model=None: FakeRefLLM())
    monkeypatch.setattr(cli_main, "CLIApprover", lambda tracker=None: AutoApprover())

    run_res = runner.invoke(cli_main.app, ["run-demand", str(txt), "--skip-po", "--no-dashboard"])
    assert run_res.exit_code == 0, run_res.output
    assert (repo / ".squad" / "demands" / "CLI-501" / "02_tech_design.json").is_file()
