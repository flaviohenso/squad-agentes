"""Conversão e ingestão universal de demandas (.json, .txt, .md, .xml do Jira) e entradas humanas."""
from __future__ import annotations

import html
from html.parser import HTMLParser
import json
import re
from pathlib import Path
from typing import Literal
import xml.etree.ElementTree as ET

from pydantic import BaseModel

from squad.core.events import ProgressTracker
from squad.core.llm import LLMProvider, extract_json
from squad.core.security import check_intake_file_size
from squad.models import (
    AcceptanceCriterion,
    Demand,
    HumanTechSpec,
    RefinedStory,
    TechDesign,
    UserStory,
)
from squad.workflow.report import generate_po_refinement_report


class LoadedDemand(BaseModel):
    demand: Demand
    source_format: Literal["json", "xml", "text", "markdown"]
    warnings: list[str] = []


_JIRA_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,15}-\d+)\b")
_IMAGE_OR_ATTACHMENT_REF_RE = re.compile(r"!([^!\n|]+\.(?:png|jpe?g|gif|webp|svg|pdf|ya?ml|json))(?:\|[^!\n]*)?!", re.IGNORECASE)
_ATTACHMENT_MENTION_RE = re.compile(
    r"\b(?:em anexo|segue anexo|ver anexo|no anexo|conforme imagem|conforme print|screenshot|wireframe)\b",
    re.IGNORECASE,
)
_EXTERNAL_LINK_RE = re.compile(r"https?://[^\s)>\]\"']+", re.IGNORECASE)

_META_KEYS: dict[str, str] = {
    "chave": "key",
    "key": "key",
    "id": "key",
    "issue": "key",
    "card": "key",
    "titulo": "title",
    "título": "title",
    "title": "title",
    "resumo": "title",
    "summary": "title",
    "tipo": "issue_type",
    "type": "issue_type",
    "issue_type": "issue_type",
    "issue type": "issue_type",
    "issuetype": "issue_type",
    "prioridade": "priority",
    "priority": "priority",
    "relator": "reporter",
    "reporter": "reporter",
    "solicitante": "reporter",
    "autor": "reporter",
    "labels": "labels",
    "rótulos": "labels",
    "rotulos": "labels",
    "tags": "labels",
    "componentes": "labels",
    "components": "labels",
    "component": "labels",
    "anexos": "attachments",
    "anexo": "attachments",
    "attachments": "attachments",
}

_SECTION_MAP: dict[str, str] = {
    "descricao": "description",
    "descrição": "description",
    "description": "description",
    "contexto": "description",
    "objetivo": "description",
    "criterios de aceite": "acceptance_criteria",
    "critérios de aceite": "acceptance_criteria",
    "criterios de aceitacao": "acceptance_criteria",
    "critérios de aceitação": "acceptance_criteria",
    "acceptance criteria": "acceptance_criteria",
    "criterios": "acceptance_criteria",
    "critérios": "acceptance_criteria",
    "regras de negocio": "business_rules",
    "regras de negócio": "business_rules",
    "business rules": "business_rules",
    "business rule": "business_rules",
    "fora de escopo": "out_of_scope",
    "out of scope": "out_of_scope",
    "nao faz parte": "out_of_scope",
    "não faz parte": "out_of_scope",
    "requisitos nao funcionais": "non_functional",
    "requisitos não funcionais": "non_functional",
    "non-functional": "non_functional",
    "non functional": "non_functional",
    "rnf": "non_functional",
    "especificacao tecnica": "technical_spec",
    "especificação técnica": "technical_spec",
    "notas tecnicas": "technical_spec",
    "notas técnicas": "technical_spec",
    "orientacoes tecnicas": "technical_spec",
    "orientações técnicas": "technical_spec",
    "abordagem tecnica": "technical_spec",
    "abordagem técnica": "technical_spec",
    "desenho tecnico": "technical_spec",
    "desenho técnico": "technical_spec",
    "tech spec": "technical_spec",
    "technical spec": "technical_spec",
    "comentarios": "comments",
    "comentários": "comments",
    "comments": "comments",
}

_GHERKIN_PT = re.compile(
    r"^\s*Dado\s+(.+?)\s*[;,]?\s*Quando\s+(.+?)\s*[;,]?\s*Ent[ãa]o\s+(.+?)\s*$",
    re.IGNORECASE | re.DOTALL,
)
_GHERKIN_EN = re.compile(
    r"^\s*Given\s+(.+?)\s*[;,]?\s*When\s+(.+?)\s*[;,]?\s*Then\s+(.+?)\s*$",
    re.IGNORECASE | re.DOTALL,
)
_AC_PREFIX = re.compile(r"^\s*(?:[-*•]\s*)?(?:\[?AC-\d+\]?\s*[:\-–]\s*|\d+[.)]\s*)?", re.IGNORECASE)
_AC_SECTION_HDR = re.compile(
    r"^\s*(?:#+\s*)?(?:crit[eé]rios\s+de\s+aceite|acceptance\s+criteria)\s*[:\-]?\s*$",
    re.IGNORECASE,
)
_RULE_SECTION_HDR = re.compile(
    r"^\s*(?:#+\s*)?(?:regras\s+de\s+neg[oó]cio(?:\s+e\s+escopo)?|business\s+rules?)\s*[:\-]?\s*$",
    re.IGNORECASE,
)
_OUT_SECTION_HDR = re.compile(
    r"^\s*(?:#+\s*)?(?:fora\s+de\s+escopo(?:\s+e\s+requisitos\s+n[ãa]o\s+funcionais)?|out\s+of\s+scope)\s*[:\-]?\s*$",
    re.IGNORECASE,
)
_NFR_SECTION_HDR = re.compile(
    r"^\s*(?:#+\s*)?(?:(?:fora\s+de\s+escopo\s+e\s+)?requisitos\s+n[ãa]o\s+funcionais|non[- ]functional)\s*[:\-]?\s*$",
    re.IGNORECASE,
)
_ANY_SECTION_HDR = re.compile(r"^\s*(?:#+\s*|[A-ZÁÉÍÓÚÂÊÔÃÕ][^:]{2,65}:\s*$)")


def _extract_section_bullets(description: str, header_re: re.Pattern[str]) -> list[str]:
    items: list[str] = []
    in_section = False
    for raw_line in description.splitlines():
        line = raw_line.strip()
        if header_re.match(line):
            in_section = True
            continue
        if in_section:
            if not line:
                continue
            if _ANY_SECTION_HDR.match(line) and not line.startswith(("-", "*", "•")) and not re.match(r"^\d+[.)]\s+", line):
                break
            cleaned = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()
            if cleaned:
                items.append(cleaned)
    return items


def _extract_ac_lines_from_description(description: str) -> list[str]:
    section_items = _extract_section_bullets(description, _AC_SECTION_HDR)
    if section_items:
        return section_items
    explicit_acs: list[str] = []
    for raw_line in description.splitlines():
        line = raw_line.strip()
        if re.match(r"^(?:[-*•]\s*)?\[?AC-\d+\]?\s*[:\-–]", line, re.IGNORECASE):
            explicit_acs.append(line)
    return explicit_acs


def _parse_criterion(idx: int, raw: str, default_when: str) -> AcceptanceCriterion:
    cleaned = _AC_PREFIX.sub("", raw).strip() or raw.strip()
    for pat in (_GHERKIN_PT, _GHERKIN_EN):
        m = pat.match(cleaned)
        if m:
            return AcceptanceCriterion(
                id=f"AC-{idx}",
                given=m.group(1).strip().rstrip(";,"),
                when=m.group(2).strip().rstrip(";,"),
                then=m.group(3).strip(),
            )
    return AcceptanceCriterion(
        id=f"AC-{idx}",
        given="Contexto da demanda e pré-condições válidas conforme especificação",
        when=default_when,
        then=cleaned,
    )


def _first_goal_paragraph(demand: Demand) -> str:
    for line in demand.description.splitlines():
        s = line.strip()
        if s and not s.startswith("#") and not _AC_SECTION_HDR.match(s):
            return s[:500]
    return demand.title


def build_story_from_demand(demand: Demand) -> tuple[RefinedStory | None, list[str]]:
    """Converte deterministicamente uma `Demand` já refinada por humanos em `RefinedStory` (0 tokens)."""
    raw_criteria = [c.strip() for c in demand.acceptance_criteria if c and c.strip()]
    if not raw_criteria:
        raw_criteria = _extract_ac_lines_from_description(demand.description)

    if not raw_criteria:
        return None, [
            "Modo `--skip-po` exige ao menos 1 critério de aceite em `acceptance_criteria` "
            "(ou seção explícita `Critérios de aceite:` / linhas `AC-1:` na descrição)."
        ]

    goal = _first_goal_paragraph(demand)
    criteria = [_parse_criterion(i, raw, demand.title) for i, raw in enumerate(raw_criteria, 1)]
    rules = [r.strip() for r in demand.business_rules if r and r.strip()]
    if not rules:
        rules = _extract_section_bullets(demand.description, _RULE_SECTION_HDR)
    if not rules:
        rules = [demand.description.strip()[:1200]]

    out_scope = [o.strip() for o in demand.out_of_scope if o and o.strip()] or _extract_section_bullets(
        demand.description, _OUT_SECTION_HDR
    )
    if not out_scope:
        out_scope = [
            "Fora de escopo: alterações não solicitadas nesta demanda (ex.: mudanças de schema/autenticação ou contratos existentes não citados)."
        ]
    nfr = [n.strip() for n in demand.non_functional if n and n.strip()] or _extract_section_bullets(
        demand.description, _NFR_SECTION_HDR
    )
    if not nfr:
        nfr = [
            "Requisitos não funcionais dispensados de alterações extras: manter os padrões atuais de segurança, validação e desempenho do repositório."
        ]

    story = RefinedStory(
        demand_key=demand.key,
        summary=demand.title,
        business_goal=goal,
        user_stories=[
            UserStory(
                persona=demand.reporter or "Consumidor / Mantenedor da API",
                want=demand.title,
                benefit=goal,
            )
        ],
        acceptance_criteria=criteria,
        business_rules=rules,
        out_of_scope=out_scope,
        non_functional=nfr,
        assumptions=["[Humano] História gerada diretamente da entrada validada por PO/Tech Lead humanos (--skip-po)."],
        open_questions=[],
    )
    return story, []


def prepare_skipped_po_story(
    demand: Demand,
    repo: Path,
    out: Path,
    tracker: ProgressTracker,
) -> tuple[RefinedStory | None, list[str], list[str]]:
    """Executa a etapa `--skip-po` salvando artefatos, relatório e atualizando o tracker."""
    story, gaps = build_story_from_demand(demand)
    out.mkdir(parents=True, exist_ok=True)
    if story is None:
        rep = generate_po_refinement_report(repo, demand.key, story=None, demand=demand, gaps=gaps, skipped_human=True)
        tracker.set_pipeline_stage("po", "blocked")
        tracker.update_agent(
            "po-refiner",
            role="Product Owner (refinamento)",
            status="blocked",
            phase="Sem critérios para --skip-po",
            percent=100,
        )
        return None, [str(rep)], gaps

    story_path = out / "01_refined_story.json"
    story_path.write_text(story.model_dump_json(indent=2), encoding="utf-8")
    rep = generate_po_refinement_report(repo, demand.key, story=story, demand=demand, skipped_human=True)
    tracker.set_pipeline_stage("po", "skipped")
    tracker.update_agent(
        "po-refiner",
        role="Product Owner (refinamento)",
        status="skipped",
        phase="Pulado (--skip-po)",
        percent=100,
    )
    tracker.add_event(
        "po-refiner",
        f"PO pulado (--skip-po): {len(story.acceptance_criteria)} critério(s) importado(s).",
        level="info",
    )
    return story, [str(story_path), str(rep)], []


def load_human_tech_spec(path: Path) -> HumanTechSpec | str:
    """Lê arquivo de especificação técnica humana (`.json` estruturado ou `.md`/`.txt` livre)."""
    check_intake_file_size(path)
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        raise ValueError(f"Arquivo de especificação técnica vazio: {path}")
    if path.suffix.lower() == ".json":
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and "technical_spec" in parsed:
            spec_val = parsed["technical_spec"]
            if isinstance(spec_val, str):
                return spec_val
            return HumanTechSpec.model_validate(spec_val)
        return HumanTechSpec.model_validate(parsed)
    return raw


def load_tech_design_file(path: Path) -> TechDesign:
    """Carrega e valida um arquivo `TechDesign` JSON pré-pronto para o modo `--tech-lead-mode skip`."""
    check_intake_file_size(path)
    return TechDesign.model_validate_json(path.read_text(encoding="utf-8"))


def resolve_effective_tech_lead_mode(
    demand: Demand,
    requested_mode: Literal["design", "align", "skip"] = "design",
    tech_design_override: TechDesign | None = None,
) -> Literal["design", "align", "skip"]:
    if requested_mode == "skip" or tech_design_override is not None:
        return "skip"
    if requested_mode == "design" and demand.technical_spec is not None:
        return "align"
    return requested_mode


# ---------------- Ingestão Universal (.json / .xml / .txt / .md) ----------------
def _read_text_with_fallback(path: Path) -> str:
    check_intake_file_size(path)
    raw_bytes = path.read_bytes()
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return raw_bytes.decode("cp1252", errors="replace")


def clean_jira_wiki_markup(text: str) -> str:
    """Converte markup clássico do Jira Server/Data Center para Markdown/texto limpo sem corromper texto comum."""
    if not text:
        return ""
    out_lines: list[str] = []
    for raw in text.replace("\r\n", "\n").splitlines():
        ln = re.sub(r"\{code:([^}\n]+)\}", lambda m: f"```{m.group(1).strip()}", raw)
        ln = ln.replace("{code}", "```").replace("{noformat}", "```").replace("{quote}", "")
        ln = re.sub(r"\{color(?::[^}]*)?\}", "", ln)
        ln = re.sub(r"^h([1-6])\.\s*", lambda m: "#" * int(m.group(1)) + " ", ln)
        ln = re.sub(r"^(\s*)\*{1,3}\s+", r"\1- ", ln)
        ln = re.sub(r"\[([^\]|]+)\|((?:https?|mailto):[^\]\s]+)\]", r"[\1](\2)", ln)
        out_lines.append(ln)
    return "\n".join(out_lines).strip()


class _JiraHtmlToText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0
        self._in_pre = False

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t in ("script", "style"):
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if t == "br":
            self._parts.append("\n")
        elif t in ("p", "div", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"):
            if self._parts and not self._parts[-1].endswith("\n"):
                self._parts.append("\n")
        elif t == "li":
            if self._parts and not self._parts[-1].endswith("\n"):
                self._parts.append("\n")
            self._parts.append("- ")
        elif t == "pre":
            self._in_pre = True
            self._parts.append("\n```\n")
        elif t in ("td", "th"):
            if self._parts and not self._parts[-1].endswith(("\n", "| ")):
                self._parts.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style"):
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if t == "pre":
            self._in_pre = False
            self._parts.append("\n```\n")
        elif t in ("p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "ul", "ol", "table"):
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        self._parts.append(data)

    def get_text(self) -> str:
        raw = html.unescape("".join(self._parts))
        return re.sub(r"\n{3,}", "\n\n", raw).strip()


def _html_to_text(raw: str) -> str:
    if not raw:
        return ""
    if "<" not in raw or ">" not in raw:
        return clean_jira_wiki_markup(raw)
    parser = _JiraHtmlToText()
    parser.feed(raw)
    parser.close()
    return clean_jira_wiki_markup(parser.get_text())


def _split_list_items(block_text: str) -> list[str]:
    items: list[str] = []
    for raw in block_text.splitlines():
        s = raw.strip()
        if not s:
            continue
        cleaned = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", s).strip()
        if cleaned:
            items.append(cleaned)
    return items


def _parse_jira_xml(raw_xml: str, filename_stem: str = "") -> Demand:
    if "<!ENTITY" in raw_xml.upper() or "<!DOCTYPE" in raw_xml.upper():
        raise ValueError("Arquivo XML recusado por conter declarações DOCTYPE/ENTITY.")
    root = ET.fromstring(raw_xml)
    item = root.find(".//item")
    if item is None:
        raise ValueError("XML não contém elemento `<item>` no formato de exportação do Jira.")

    def _txt(tag: str) -> str:
        el = item.find(tag)
        return (el.text or "").strip() if el is not None and el.text else ""

    key = _txt("key") or filename_stem or "JIRA-?"
    summary = _txt("summary")
    if not summary:
        raw_title = _txt("title")
        summary = re.sub(r"^\[[^\]]+\]\s*", "", raw_title).strip() or key

    description_raw = _txt("description")
    description = _html_to_text(description_raw)
    issue_type = _txt("type") or "Story"
    priority = _txt("priority") or "Medium"
    reporter = _txt("reporter")

    labels: list[str] = []
    for tag in ("labels/label", "component"):
        for el in item.findall(tag):
            val = (el.text or "").strip()
            if val and val not in labels:
                labels.append(val)

    comments: list[str] = []
    for c in item.findall("comments/comment"):
        body = _html_to_text(c.text or "")
        if not body:
            continue
        author = (c.attrib.get("author") or "").strip()
        created = (c.attrib.get("created") or "")[:16].strip()
        prefix = " | ".join(p for p in (author, created) if p)
        comments.append(f"[{prefix}] {body}" if prefix else body)

    attachments = [
        (a.attrib.get("name") or "").strip()
        for a in item.findall("attachments/attachment")
        if (a.attrib.get("name") or "").strip()
    ]

    links: list[str] = []
    parent_el = item.find("parent")
    if parent_el is not None and (parent_el.text or "").strip():
        links.append(f"parent:{parent_el.text.strip()}")
    for sub in item.findall("subtasks/subtask"):
        if (sub.text or "").strip():
            links.append(f"subtask:{sub.text.strip()}")
    for ik in item.findall(".//issuelink/issuekey"):
        if (ik.text or "").strip():
            links.append(f"link:{ik.text.strip()}")

    ac_list: list[str] = []
    tech_spec: str | None = None
    for cf in item.findall("customfields/customfield"):
        cname = ((cf.findtext("customfieldname") or "")).strip().lower()
        vals = [
            _html_to_text(v.text or "")
            for v in cf.findall("customfieldvalues/customfieldvalue")
            if (v.text or "").strip()
        ]
        joined = "\n".join(v for v in vals if v).strip()
        if not joined:
            continue
        if any(k in cname for k in ("critérios de aceite", "criterios de aceite", "acceptance criteria")):
            ac_list.extend(_split_list_items(joined))
        elif any(k in cname for k in ("especificação técnica", "especificacao tecnica", "tech spec", "technical")):
            tech_spec = f"{tech_spec}\n{joined}".strip() if tech_spec else joined

    if len(description) < 10:
        description = summary if len(summary) >= 10 else f"Demanda Jira {key}: {summary}"

    return Demand(
        key=key,
        title=summary if len(summary) >= 3 else key,
        description=description,
        issue_type=issue_type,
        priority=priority,
        reporter=reporter,
        labels=labels,
        acceptance_criteria=ac_list,
        technical_spec=tech_spec,
        comments=comments,
        links=links,
        attachments=attachments,
    )


def _match_section_header(line: str) -> str | None:
    s = line.strip()
    if not s:
        return None
    s_clean = re.sub(r"^(?:#{1,6}\s*|h[1-6]\.\s*)", "", s).strip()
    s_clean = s_clean.rstrip(":- ").strip().lower()
    if s_clean in _SECTION_MAP:
        if s.startswith(("#", "h1.", "h2.", "h3.", "h4.", "h5.", "h6.")) or line.rstrip().endswith(":"):
            return _SECTION_MAP[s_clean]
        # Aceita cabeçalho puro em linha própria sem ":" se for exato
        return _SECTION_MAP[s_clean]
    return None


def _parse_jira_text(raw_text: str, filename_stem: str = "") -> Demand:
    cleaned_raw = clean_jira_wiki_markup(raw_text)
    lines = cleaned_raw.splitlines()

    meta: dict[str, object] = {"labels": [], "attachments": []}
    sections: dict[str, list[str]] = {"preamble": []}
    cur_section = "preamble"
    in_code = False

    for raw_ln in lines:
        stripped = raw_ln.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            sections.setdefault(cur_section, []).append(raw_ln)
            continue

        if not in_code:
            sec = _match_section_header(raw_ln)
            if sec is not None:
                cur_section = sec
                sections.setdefault(sec, [])
                continue

            if cur_section in ("preamble", "description") and ":" in stripped and not stripped.startswith(("-", "*", "•", "http")):
                k_raw, v_raw = stripped.split(":", 1)
                k_norm = k_raw.strip().lower()
                v_clean = v_raw.strip()
                if k_norm in _META_KEYS and v_clean:
                    field = _META_KEYS[k_norm]
                    if field in ("labels", "attachments"):
                        items = [x.strip() for x in re.split(r"[,;]", v_clean) if x.strip()]
                        existing = meta[field]
                        assert isinstance(existing, list)
                        for x in items:
                            if x not in existing:
                                existing.append(x)
                    else:
                        meta[field] = v_clean
                    continue

        sections.setdefault(cur_section, []).append(raw_ln)

    # Descobre key e title do cabeçalho/preâmbulo ou nome do arquivo
    key = str(meta.get("key") or "").strip()
    title = str(meta.get("title") or "").strip()
    preamble = [ln for ln in sections["preamble"] if ln.strip()]

    if not title and preamble:
        first = re.sub(r"^#+\s*", "", preamble[0].strip()).strip()
        m_title_key = re.match(r"^\[?([A-Z][A-Z0-9]{1,15}-\d+)\]?\s*[:\-–]?\s*(.+)$", first)
        if m_title_key:
            if not key:
                key = m_title_key.group(1)
            title = m_title_key.group(2).strip()
            preamble = preamble[1:]
        elif len(first) <= 160 and len(preamble) > 1:
            title = first
            preamble = preamble[1:]

    if not key:
        m_fn = _JIRA_KEY_RE.search(filename_stem)
        if m_fn:
            key = m_fn.group(1)
        else:
            top_window = "\n".join(lines[:15])
            m_top = _JIRA_KEY_RE.search(top_window)
            key = m_top.group(1) if m_top else "LOCAL-1"

    if not title:
        title = re.sub(r"[_-]+", " ", filename_stem).strip() or f"Demanda {key}"
    if len(title) < 3:
        title = f"Demanda {key}"

    desc_lines = sections.get("description") or []
    desc_parts = [ln for ln in (preamble + desc_lines)]
    description = "\n".join(desc_parts).strip()

    ac_text = "\n".join(sections.get("acceptance_criteria") or []).strip()
    ac_list = _split_list_items(ac_text) if ac_text else []
    rules_text = "\n".join(sections.get("business_rules") or []).strip()
    rules = _split_list_items(rules_text) if rules_text else []
    out_text = "\n".join(sections.get("out_of_scope") or []).strip()
    out_scope = _split_list_items(out_text) if out_text else []
    nfr_text = "\n".join(sections.get("non_functional") or []).strip()
    nfr = _split_list_items(nfr_text) if nfr_text else []
    spec_text = "\n".join(sections.get("technical_spec") or []).strip()
    comments_text = "\n".join(sections.get("comments") or []).strip()
    comments = _split_list_items(comments_text) if comments_text else []

    if len(description) < 10:
        fallback_bits = [title, *rules[:2], *ac_list[:2]]
        description = " — ".join(b for b in fallback_bits if b).strip()
        if len(description) < 10:
            description = f"Implementação da demanda {key}: {title}"

    return Demand(
        key=key,
        title=title,
        description=description,
        issue_type=str(meta.get("issue_type") or "Story"),
        priority=str(meta.get("priority") or "Medium"),
        reporter=str(meta.get("reporter") or ""),
        labels=list(meta["labels"]),  # type: ignore[arg-type]
        acceptance_criteria=ac_list,
        business_rules=rules,
        out_of_scope=out_scope,
        non_functional=nfr,
        technical_spec=spec_text or None,
        comments=comments,
        attachments=list(meta["attachments"]),  # type: ignore[arg-type]
    )


def detect_demand_warnings(demand: Demand, raw_text: str) -> list[str]:
    """Detecta anexos, prints ou links externos não lidos automaticamente no texto da demanda."""
    warnings: list[str] = []
    imgs = [m.group(1) for m in _IMAGE_OR_ATTACHMENT_REF_RE.finditer(raw_text)]
    all_att = list(dict.fromkeys([*demand.attachments, *imgs]))
    if all_att:
        warnings.append(
            f"Anexos detectados no card ({', '.join(all_att[:6])}) que não são lidos automaticamente; "
            "se houver contratos/regras em imagens ou arquivos, inclua-os em `--tech-spec`."
        )
    elif _ATTACHMENT_MENTION_RE.search(raw_text):
        warnings.append(
            "O texto faz referência a anexo/print/screenshot que não está visível no texto puro; "
            "verifique se falta algum detalhe antes de iniciar os agentes."
        )

    ext_links = [
        m.group(0)
        for m in _EXTERNAL_LINK_RE.finditer(raw_text)
        if any(
            dom in m.group(0).lower()
            for dom in ("confluence", ".atlassian.net/wiki", "/wiki/", "figma.com", "sharepoint", "docs.google")
        )
    ]
    if ext_links:
        warnings.append(
            f"Links externos detectados ({ext_links[0]}) que não são acessados offline pela Squad."
        )
    return warnings


def _normalize_demand_with_llm(
    raw_text: str,
    base: Demand,
    llm: LLMProvider,
    model: str | None = None,
) -> Demand:
    """Usa uma chamada leve opcional (--parse-text) para estruturar texto colado bruto do Jira em `Demand`."""
    schema = json.dumps(Demand.model_json_schema(), ensure_ascii=False)
    prompt = (
        "Extraia os campos estruturados abaixo a partir do texto exportado/copiado de uma história do Jira.\n"
        "REGRAS:\n"
        "- NÃO invente regras de negócio, critérios ou decisões que não estejam explicitamente no texto.\n"
        "- Preserve `key`, `title`, `description`, `acceptance_criteria`, `business_rules`, `out_of_scope`, "
        "`non_functional`, `technical_spec`, `labels` e `comments`.\n\n"
        f"## Pré-extração determinística\n{base.model_dump_json(indent=2)}\n\n"
        f"## Texto bruto\n{raw_text[:18000]}\n\n"
        f"Responda apenas JSON válido conforme o schema:\n{schema}"
    )
    resp = llm.complete(
        prompt,
        system="Você é um extrator fiel de demandas do Jira para JSON estruturado. Responda apenas JSON.",
        model=model,
    )
    parsed = Demand.model_validate(extract_json(resp.text))
    merged_labels = list(dict.fromkeys([*base.labels, *parsed.labels]))
    merged_att = list(dict.fromkeys([*base.attachments, *parsed.attachments]))
    return parsed.model_copy(
        update={
            "key": parsed.key if parsed.key != "LOCAL-1" else base.key,
            "labels": merged_labels,
            "attachments": merged_att,
            "links": list(dict.fromkeys([*base.links, *parsed.links])),
        }
    )


def load_demand_file(
    path: Path,
    *,
    llm: LLMProvider | None = None,
    parse_text: bool = False,
    readiness_model: str | None = None,
) -> LoadedDemand:
    """Carrega uma demanda a partir de `.json` (Jira REST/simplificado), `.xml` (Jira Export XML) ou `.txt`/`.md`."""
    raw = _read_text_with_fallback(path)
    ext = path.suffix.lower()

    if ext == ".json":
        demand = Demand.from_jira(json.loads(raw))
        fmt: Literal["json", "xml", "text", "markdown"] = "json"
    elif ext == ".xml":
        demand = _parse_jira_xml(raw, filename_stem=path.stem)
        fmt = "xml"
    else:
        fmt = "markdown" if ext == ".md" else "text"
        demand = _parse_jira_text(raw, filename_stem=path.stem)
        if parse_text and llm is not None:
            demand = _normalize_demand_with_llm(raw, demand, llm, model=readiness_model)

    return LoadedDemand(
        demand=demand,
        source_format=fmt,
        warnings=detect_demand_warnings(demand, raw),
    )
