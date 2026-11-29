"""Repo Map (L0) e Project Profile: visão compacta da estrutura e convenções do repositório."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

from .indexer import db_path_for, iter_files
from .java_parser import parse_java
from .store import Store

LAYER_ORDER = ["controller", "advice", "service", "repository", "entity", "record", "config", "component",
               "interface", "enum", "class"]
TEST_MARKERS = {
    "@WebMvcTest": "slice de controller (@WebMvcTest + MockMvc)",
    "@DataJpaTest": "slice de repositório (@DataJpaTest)",
    "@SpringBootTest": "teste de integração (@SpringBootTest)",
    "MockitoExtension": "unitário com Mockito (@ExtendWith(MockitoExtension))",
    "@MockitoBean": "@MockitoBean (Spring Framework 6.2+/7)",
    "Testcontainers": "Testcontainers",
    "RestAssured": "RestAssured",
    "WireMock": "WireMock",
    "ArchUnit": "ArchUnit",
}


def build_repo_map(repo: Path, max_chars: int = 6000) -> str:
    """Mapa compacto: por pacote, cada tipo de produção com estereótipo, endpoints e assinaturas públicas."""
    store = Store(db_path_for(repo))
    try:
        syms = [s for s in store.symbols() if (repo / s["path"]).is_file()]
        eps: dict[str, list] = defaultdict(list)
        for e in store.endpoints():
            if (repo / e["file"]).is_file():
                eps[e["handler_fqn"]].append(f"{e['http']} {e['path']}")
        by_pkg: dict[str, list] = defaultdict(list)
        for s in syms:
            by_pkg[s["package"] or "(default)"].append(s)
        sigs = _public_signatures(repo, {s["path"] for s in syms})
        lines: list[str] = []
        for pkg in sorted(by_pkg):
            lines.append(f"{pkg}/")
            for s in sorted(by_pkg[pkg], key=lambda x: (LAYER_ORDER.index(x["stereotype"])
                                                         if x["stereotype"] in LAYER_ORDER else 99, x["name"])):
                head = f"  [{s['stereotype']}] {s['name']}"
                if eps.get(s["fqn"]):
                    head += "  " + ", ".join(eps[s["fqn"]])
                lines.append(head)
                if s["stereotype"] in ("service", "repository", "component"):
                    lines += [f"      {sig}" for sig in sigs.get(s["fqn"], [])]
        text = "\n".join(lines)
        return text if len(text) <= max_chars else text[:max_chars].rsplit("\n", 1)[0] + "\n... (truncado)"
    finally:
        store.close()


def _public_signatures(repo: Path, paths: set[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for rel in paths:
        if not rel.endswith(".java"):
            continue
        file_path = repo / rel
        if not file_path.is_file():
            continue
        try:
            raw = file_path.read_bytes()
        except OSError:
            continue
        for t in parse_java(raw).types:
            out[t.fqn] = [re.sub(r"^public\s+", "", m.signature) for m in t.methods
                          if not m.is_ctor and (m.visibility == "public" or t.kind == "interface")]
    return out


def _pom_info(repo: Path) -> dict:
    pom = repo / "pom.xml"
    info: dict = {"build": "desconhecido", "boot": None, "java": None, "deps": []}
    if not pom.exists():
        gradle = list(repo.glob("build.gradle*"))
        info["build"] = "Gradle" if gradle else info["build"]
        return info
    info["build"] = "Maven"
    root = ET.parse(pom).getroot()
    ns = {"m": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}

    def find(path: str):
        return root.find(("m:" + path.replace("/", "/m:")) if ns else path, ns)

    parent_v = find("parent/version")
    info["boot"] = parent_v.text if parent_v is not None else None
    jv = find("properties/java.version")
    info["java"] = jv.text if jv is not None else None
    for d in root.iterfind(".//m:dependency/m:artifactId" if ns else ".//dependency/artifactId", ns):
        info["deps"].append(d.text)
    return info


def build_profile(repo: Path) -> str:
    """PROJECT_PROFILE.md determinístico (sem LLM): stack, camadas, endpoints e convenções detectadas."""
    repo = repo.resolve()
    store = Store(db_path_for(repo))
    try:
        all_syms = [s for s in store.symbols(include_tests=True) if (repo / s["path"]).is_file()]
        syms = [s for s in all_syms if not s["is_test"]]
        endpoints = [e for e in store.endpoints() if (repo / e["file"]).is_file()]
        tests = sum(1 for s in all_syms if s["is_test"])
    finally:
        store.close()
    info = _pom_info(repo)
    layers = Counter(s["stereotype"] for s in syms)
    pkgs = sorted({s["package"] for s in syms if s["package"]})
    src = {}
    for rel, path, kind in iter_files(repo):
        if kind == "java" and path.is_file():
            try:
                src[rel] = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
    main_src = "\n".join(t for r, t in src.items() if "src/test/" not in r)
    test_src = "\n".join(t for r, t in src.items() if "src/test/" in r)
    migrations = [rel for rel, _, kind in iter_files(repo) if kind == "migration"]

    L = [f"# Project Profile: {repo.name}", "", "## Stack",
         f"- Build: {info['build']}",
         f"- Spring Boot: {info['boot'] or 'n/d'} | Java: {info['java'] or 'n/d'}",
         f"- Dependências: {', '.join(sorted(d for d in info['deps'] if d)) or 'n/d'}", "",
         "## Estrutura", f"- Pacotes: {', '.join(pkgs)}",
         "- Camadas (nº de tipos): " + ", ".join(f"{k}={layers[k]}" for k in LAYER_ORDER if layers[k]),
         f"- Classes de teste: {tests}", "", "## Endpoints"]
    L += [f"- `{e['http']} {e['path']}` → {e['handler_fqn'].rsplit('.', 1)[-1]}.{e['method_name']}" for e in endpoints] \
        or ["- (nenhum)"]
    L += ["", "## Convenções detectadas"]
    conv: list[str] = []
    if "ProblemDetail" in main_src:
        conv.append("Erros de API no formato ProblemDetail (RFC 9457) via @RestControllerAdvice")
    n_rec = layers["record"]
    if n_rec:
        conv.append(f"DTOs como `record` ({n_rec} records)")
    if re.search(r"@Valid\b", main_src):
        conv.append("Validação com Bean Validation (@Valid + anotações jakarta.validation)")
    if "Pageable" in main_src:
        conv.append("Paginação com Spring Data `Pageable`/`Page`")
    if "@Transactional" in main_src:
        conv.append("Transações no service (@Transactional; readOnly por padrão na classe quando presente)")
    if "ServletUriComponentsBuilder" in main_src or "ResponseEntity.created" in main_src:
        conv.append("POST retorna 201 com header Location")
    if migrations:
        conv.append(f"Migrações de banco versionadas ({len(migrations)}) em db/migration")
    versions = sorted({m for m in re.findall(r'@RequestMapping\("(/api/v\d+)', main_src)})
    if versions:
        conv.append(f"Versionamento de API por URL: {', '.join(versions)}")
    if "Injection" not in main_src and re.search(r"private final \w+ \w+;", main_src):
        conv.append("Injeção por construtor (campos `final`)")
    L += [f"- {c}" for c in conv] or ["- (nenhuma detectada)"]
    L += ["", "## Estratégia de testes"]
    tconv = [desc for marker, desc in TEST_MARKERS.items() if marker in test_src]
    L += [f"- {c}" for c in tconv] or ["- (sem testes)"]
    return "\n".join(L) + "\n"


def write_profile(repo: Path) -> Path:
    out = repo / ".squad" / "PROJECT_PROFILE.md"
    out.write_text(build_profile(repo), encoding="utf-8")
    return out
