"""Parser de código Java baseado em tree-sitter: tipos, métodos, campos, anotações e endpoints."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import tree_sitter_java
from tree_sitter import Language, Node, Parser

_PARSER = Parser(Language(tree_sitter_java.language()))

TYPE_NODES = {
    "class_declaration": "class",
    "interface_declaration": "interface",
    "record_declaration": "record",
    "enum_declaration": "enum",
}
HTTP_ANNOTATIONS = {
    "GetMapping": "GET", "PostMapping": "POST", "PutMapping": "PUT",
    "DeleteMapping": "DELETE", "PatchMapping": "PATCH", "RequestMapping": "ANY",
}
STEREOTYPES = [
    ("RestControllerAdvice", "advice"), ("ControllerAdvice", "advice"),
    ("RestController", "controller"), ("Controller", "controller"),
    ("Service", "service"), ("Repository", "repository"), ("Entity", "entity"),
    ("Configuration", "config"), ("Component", "component"),
]
_STR = re.compile(r'"([^"]*)"')


@dataclass
class Annotation:
    name: str
    args: str = ""

    def first_string(self) -> str | None:
        m = _STR.search(self.args)
        return m.group(1) if m else None


@dataclass
class Param:
    type: str
    name: str
    annotations: list[Annotation] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)


@dataclass
class Method:
    name: str
    signature: str
    return_type: str
    visibility: str
    is_ctor: bool
    annotations: list[Annotation]
    params: list[Param]
    start_line: int
    end_line: int
    source: str
    refs: list[str] = field(default_factory=list)


@dataclass
class Field_:
    name: str
    type: str
    annotations: list[Annotation]
    refs: list[str]


@dataclass
class Endpoint:
    http: str
    path: str
    method_name: str
    line: int


@dataclass
class TypeDecl:
    kind: str
    name: str
    fqn: str
    stereotype: str
    annotations: list[Annotation]
    extends: list[str]
    implements: list[str]
    fields: list[Field_]
    methods: list[Method]
    endpoints: list[Endpoint]
    start_line: int
    end_line: int
    visibility: str


@dataclass
class JavaFile:
    package: str
    imports: list[str]
    types: list[TypeDecl]


def _t(n: Node | None) -> str:
    return n.text.decode("utf-8") if n is not None else ""


def _type_refs(n: Node | None) -> list[str]:
    """Nomes simples de todos os tipos referenciados (inclui argumentos genéricos)."""
    if n is None:
        return []
    out: list[str] = []
    stack = [n]
    while stack:
        cur = stack.pop()
        if cur.type == "type_identifier":
            out.append(_t(cur))
        stack.extend(reversed(cur.children))
    return out


def _modifiers(n: Node) -> tuple[list[Annotation], str]:
    anns: list[Annotation] = []
    vis = "package"
    for c in n.children:
        if c.type != "modifiers":
            continue
        for m in c.children:
            if m.type in ("marker_annotation", "annotation"):
                anns.append(Annotation(_t(m.child_by_field_name("name")), _t(m.child_by_field_name("arguments"))))
            elif m.type in ("public", "private", "protected"):
                vis = m.type
    return anns, vis


def _params(n: Node | None) -> list[Param]:
    out: list[Param] = []
    if n is None:
        return out
    for p in n.children:
        if p.type not in ("formal_parameter", "spread_parameter"):
            continue
        anns, _ = _modifiers(p)
        tnode = p.child_by_field_name("type")
        out.append(Param(_t(tnode), _t(p.child_by_field_name("name")), anns, _type_refs(tnode)))
    return out


def _header_source(n: Node) -> str:
    body = n.child_by_field_name("body")
    end = body.start_byte if body is not None else n.end_byte
    return re.sub(r"\s+", " ", n.text[: end - n.start_byte].decode("utf-8")).strip()


def _method(n: Node, is_ctor: bool) -> Method:
    anns, vis = _modifiers(n)
    params = _params(n.child_by_field_name("parameters"))
    rtype = _t(n.child_by_field_name("type")) if not is_ctor else ""
    refs = list(dict.fromkeys(_type_refs(n.child_by_field_name("type")) + [r for p in params for r in p.refs]))
    return Method(
        name=_t(n.child_by_field_name("name")), signature=_header_source(n), return_type=rtype,
        visibility=vis, is_ctor=is_ctor, annotations=anns, params=params,
        start_line=n.start_point[0] + 1, end_line=n.end_point[0] + 1, source=_t(n), refs=refs,
    )


def _names_in(n: Node | None) -> list[str]:
    return list(dict.fromkeys(_type_refs(n))) if n is not None else []


def _stereotype(kind: str, anns: list[Annotation], extends: list[str], implements: list[str]) -> str:
    names = {a.name.split(".")[-1] for a in anns}
    for ann, st in STEREOTYPES:
        if ann in names:
            return st
    if kind == "interface" and any(e.endswith("Repository") for e in extends + implements):
        return "repository"
    if kind == "record":
        return "record"
    return {"interface": "interface", "enum": "enum"}.get(kind, "class")


def _endpoints(anns: list[Annotation], methods: list[Method]) -> list[Endpoint]:
    base = ""
    for a in anns:
        if a.name == "RequestMapping":
            base = a.first_string() or ""
    out: list[Endpoint] = []
    for m in methods:
        for a in m.annotations:
            if a.name in HTTP_ANNOTATIONS:
                http = HTTP_ANNOTATIONS[a.name]
                if http == "ANY":
                    rm = re.search(r"RequestMethod\.(\w+)", a.args)
                    http = rm.group(1) if rm else "ANY"
                sub = a.first_string() or ""
                parts = [p.strip("/") for p in (base, sub) if p.strip("/")]
                out.append(Endpoint(http, "/" + "/".join(parts), m.name, m.start_line))
    return out


def _parse_type(n: Node, prefix: str, package: str, out: list[TypeDecl]) -> None:
    kind = TYPE_NODES[n.type]
    name = _t(n.child_by_field_name("name"))
    anns, vis = _modifiers(n)
    qual = f"{prefix}.{name}" if prefix else name
    fqn = f"{package}.{qual}" if package else qual

    extends: list[str] = []
    implements: list[str] = []
    for c in n.children:
        if c.type == "superclass":
            extends += _names_in(c)
        elif c.type == "super_interfaces":
            implements += _names_in(c)
        elif c.type == "extends_interfaces":
            extends += _names_in(c)

    fields: list[Field_] = []
    methods: list[Method] = []
    nested: list[Node] = []
    if kind == "record":  # componentes do record = campos + construtor canônico
        for p in _params(n.child_by_field_name("parameters")):
            fields.append(Field_(p.name, p.type, p.annotations, p.refs))
    body = n.child_by_field_name("body")
    for c in (body.children if body is not None else []):
        if c.type == "field_declaration":
            fanns, _ = _modifiers(c)
            tnode = c.child_by_field_name("type")
            for d in c.children:
                if d.type == "variable_declarator":
                    fields.append(Field_(_t(d.child_by_field_name("name")), _t(tnode), fanns, _type_refs(tnode)))
        elif c.type == "method_declaration":
            methods.append(_method(c, False))
        elif c.type == "constructor_declaration":
            methods.append(_method(c, True))
        elif c.type in TYPE_NODES:
            nested.append(c)

    out.append(TypeDecl(
        kind=kind, name=name, fqn=fqn, stereotype=_stereotype(kind, anns, extends, implements),
        annotations=anns, extends=extends, implements=implements, fields=fields, methods=methods,
        endpoints=_endpoints(anns, methods), start_line=n.start_point[0] + 1, end_line=n.end_point[0] + 1,
        visibility=vis,
    ))
    for c in nested:
        _parse_type(c, qual, package, out)


def parse_java(source: str | bytes) -> JavaFile:
    data = source.encode("utf-8") if isinstance(source, str) else source
    root = _PARSER.parse(data).root_node
    package = ""
    imports: list[str] = []
    types: list[TypeDecl] = []
    for c in root.children:
        if c.type == "package_declaration":
            package = re.sub(r"^package\s+|\s*;$", "", _t(c)).strip()
        elif c.type == "import_declaration":
            imports.append(re.sub(r"^import\s+(static\s+)?|\s*;$", "", _t(c)).strip())
        elif c.type in TYPE_NODES:
            _parse_type(c, "", package, types)
    return JavaFile(package, imports, types)
