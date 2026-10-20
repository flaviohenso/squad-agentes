from __future__ import annotations

import shutil
from pathlib import Path

from typer.testing import CliRunner

from squad.cli.main import app
from squad.models import Demand
from squad.rag.workspace import (
    discover_project_dirs,
    load_workspace,
    register_project,
    remove_project,
    route_demand,
    scan_and_register,
)

from conftest import create_sample_java_repo


def _create_second_api(base: Path) -> Path:
    """Cria uma segunda API (pedidos-api) para testar roteamento multi-repositório / monorepo."""
    pedidos = base / "pedidos-api"
    pkg = pedidos / "src/main/java/com/example/pedidos"
    pkg.mkdir(parents=True)
    (pedidos / "pom.xml").write_text(
        "<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId>"
        "<artifactId>pedidos-api</artifactId><version>0.0.1</version>"
        "<description>API de pedidos e faturamento</description></project>"
    )
    (pkg / "Pedido.java").write_text("package com.example.pedidos;\nimport jakarta.persistence.Entity;\n@Entity public class Pedido { private Long id; }")
    (pkg / "PedidoController.java").write_text(
        'package com.example.pedidos;\nimport org.springframework.web.bind.annotation.*;\n'
        '@RestController @RequestMapping("/api/v1/pedidos")\n'
        'public class PedidoController { @PostMapping public void criarPedido() {} }'
    )
    return pedidos


def test_discover_and_route_between_multiple_projects(tmp_path, monkeypatch):
    ws_file = tmp_path / "workspace.json"
    monkeypatch.setenv("SQUAD_WORKSPACE_FILE", str(ws_file))

    # Copia clientes-api e cria pedidos-api dentro de um mesmo diretório raiz (simulando monorepo ou pasta de repos)
    root = tmp_path / "repos"
    create_sample_java_repo(root / "clientes-api")
    _create_second_api(root)

    found = discover_project_dirs(root)
    assert {p.name for p in found} == {"clientes-api", "pedidos-api"}

    entries = scan_and_register(root)
    assert len(entries) == 2

    # 1) Demanda exclusiva de clientes -> deve rotear apenas para clientes-api
    d_cli = Demand(
        key="CLI-25",
        title="Reativar cadastro de cliente inativo",
        description="Permitir reativar cliente e filtrar GET /api/v1/clientes por ativo.",
        labels=["clientes-api"],
    )
    m_cli = route_demand(d_cli)
    assert [m.name for m in m_cli] == ["clientes-api"]

    # 2) Demanda exclusiva de pedidos -> deve rotear apenas para pedidos-api
    d_ped = Demand(
        key="PED-01",
        title="Cancelar pedido em aberto",
        description="Endpoint em /api/v1/pedidos para cancelar um Pedido antes do faturamento.",
    )
    m_ped = route_demand(d_ped)
    assert [m.name for m in m_ped] == ["pedidos-api"]

    # 3) Demanda transversal (cross-repo) -> deve identificar ambos os projetos afetados
    d_both = Demand(
        key="CROSS-1",
        title="Bloquear criação de pedido para cliente inativo",
        description="Ao receber requisição em /api/v1/pedidos, consultar /api/v1/clientes para validar se o Cliente está ativo antes de criar o Pedido.",
    )
    m_both = route_demand(d_both)
    assert {m.name for m in m_both} == {"clientes-api", "pedidos-api"}


def test_explicit_add_and_remove_project(tmp_path, monkeypatch):
    ws_file = tmp_path / "workspace.json"
    monkeypatch.setenv("SQUAD_WORKSPACE_FILE", str(ws_file))
    pedidos = _create_second_api(tmp_path)

    entry = register_project(pedidos, tags=["checkout", "financeiro"])
    assert "checkout" in entry.tags
    assert len(load_workspace().projects) == 1

    assert remove_project("pedidos-api") is True
    assert len(load_workspace().projects) == 0


def test_cli_workspace_commands(tmp_path, monkeypatch):
    ws_file = tmp_path / "workspace.json"
    monkeypatch.setenv("SQUAD_WORKSPACE_FILE", str(ws_file))
    scan_root = tmp_path / "scan_root"
    create_sample_java_repo(scan_root / "clientes-api")
    runner = CliRunner()

    r1 = runner.invoke(app, ["workspace", "scan", str(scan_root)])
    assert r1.exit_code == 0 and "clientes-api" in r1.output

    r2 = runner.invoke(app, ["workspace", "list"])
    assert r2.exit_code == 0 and "GET /api/v1/clientes" in r2.output

    demand_file = Path(__file__).parent.parent / "examples/demands/CLI-25-reativar-e-filtrar-ativo.json"
    r3 = runner.invoke(app, ["workspace", "route", str(demand_file)])
    assert r3.exit_code == 0 and "clientes-api" in r3.output
