"""Controles determinísticos de segurança (Fases S1 + S2): política de arquivos, redaction de segredos,
sanitização de identificadores/URLs, permissões de arquivos e isolamento de ambiente para subprocessos."""
from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Iterable, Literal
from urllib.parse import urlsplit, urlunsplit


class SecurityViolationError(ValueError):
    """Violação determinística de política de segurança (herda de ValueError para feedback em retries)."""


# ---------------- 1. Validação de Identificadores e URLs ----------------
_DEMAND_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_TEST_CLASS_RE = re.compile(r"^[A-Za-z0-9_.$#*]+$")


def validate_demand_key(key: str) -> str:
    """Valida que `demand_key` é seguro para uso em caminhos de diretório e nomes de branch Git."""
    cleaned = (key or "").strip()
    if not cleaned or ".." in cleaned or not _DEMAND_KEY_RE.match(cleaned):
        raise SecurityViolationError(
            f"Chave de demanda inválida/insegura: {key!r}. Use apenas letras, dígitos, '.', '_' ou '-' (sem '..' ou '/')."
        )
    return cleaned


def validate_test_class_name(name: str) -> str:
    """Valida seletor de classe/método JUnit para `-Dtest=...` evitando injeção de flags Maven/JVM."""
    cleaned = (name or "").strip()
    if not cleaned or cleaned.startswith("-") or not _TEST_CLASS_RE.match(cleaned):
        raise SecurityViolationError(f"Seletor de teste inválido/inseguro para -Dtest: {name!r}")
    return cleaned


def sanitize_remote_url(url: str) -> str:
    """Remove credenciais (`user:pass@` ou `token@`) de URLs HTTP(S) de remotes Git."""
    raw = (url or "").strip()
    if not raw.startswith(("http://", "https://")):
        return raw
    parts = urlsplit(raw)
    if parts.username is None and parts.password is None:
        return raw
    host = parts.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{parts.port}" if parts.port is not None else host
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


# ---------------- 2. Permissões Restritas (0o700 / 0o600) ----------------
def restrict_file_permissions(path: Path, *, is_dir: bool = False) -> None:
    """Aplica `0o700` (diretório) ou `0o600` (arquivo) de forma fail-safe (POSIX/Windows)."""
    if os.name == "nt":
        return
    try:
        if path.exists():
            os.chmod(path, 0o700 if is_dir else 0o600)
    except OSError:
        pass


# ---------------- 3. Política de Arquivos do Workspace (Anti-RCE / Anti-Bypass) ----------------
_INVIOLABLE_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".squad",
        ".github",
        ".gitlab",
        ".circleci",
        ".mvn",
        ".husky",
        ".vscode",
        ".idea",
    }
)

_INVIOLABLE_FILENAMES: frozenset[str] = frozenset(
    {
        "mvnw",
        "mvnw.cmd",
        "gradlew",
        "gradlew.bat",
        "jenkinsfile",
        ".gitlab-ci.yml",
        ".gitlab-ci.yaml",
        ".env",
        "dockerfile",
    }
)

_INVIOLABLE_EXTENSIONS: tuple[str, ...] = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".truststore",
    ".crt",
    ".cer",
)

_PROTECTED_BUILD_FILES: frozenset[str] = frozenset(
    {
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "settings.gradle",
        "settings.gradle.kts",
    }
)


def is_sensitive_config_file(rel_path: str) -> bool:
    """Retorna True para arquivos de segredos ou configuração produtiva que nunca devem ser indexados no RAG."""
    norm = rel_path.replace("\\", "/").lstrip("./")
    name = norm.rsplit("/", 1)[-1].lower()
    if name == ".env" or name.startswith(".env."):
        return True
    if name.endswith(_INVIOLABLE_EXTENSIONS):
        return True
    if name.startswith(("id_rsa", "id_ed25519", "id_ecdsa")):
        return True
    if name.startswith(("application-prod", "application-secret", "application-local", "secrets.", "secret.")):
        return True
    return False


def _is_inviolable_path(rel_parts: tuple[str, ...]) -> str | None:
    """Retorna motivo de bloqueio se o caminho atingir área/arquivo inviolável do repositório."""
    if not rel_parts:
        return "caminho vazio ou raiz do repositório"
    lower_parts = tuple(p.lower() for p in rel_parts)
    for part in lower_parts:
        if part in _INVIOLABLE_DIRS:
            return f"diretório protegido '{part}/' não pode ser modificado por agentes"
    if len(lower_parts) >= 2 and lower_parts[0] == "gradle" and lower_parts[1] == "wrapper":
        return "diretório protegido 'gradle/wrapper/' não pode ser modificado por agentes"

    fname = lower_parts[-1]
    if fname in _INVIOLABLE_FILENAMES or fname.startswith(("dockerfile.", "docker-compose", ".env.")):
        return f"arquivo sensível de execução/infraestrutura '{rel_parts[-1]}' não pode ser modificado por agentes"
    if fname.endswith(_INVIOLABLE_EXTENSIONS) or fname.startswith(("id_rsa", "id_ed25519", "id_ecdsa")):
        return f"arquivo de chave/certificado '{rel_parts[-1]}' não pode ser modificado por agentes"
    return None


def _is_protected_build_or_config(rel_parts: tuple[str, ...]) -> str | None:
    lower_parts = tuple(p.lower() for p in rel_parts)
    fname = lower_parts[-1]
    if fname in _PROTECTED_BUILD_FILES:
        return f"arquivo de build/dependências '{rel_parts[-1]}' exige aprovação explícita (`--allow-build-edits`)"
    norm = "/".join(lower_parts)
    if norm.startswith("src/main/resources/") and (
        fname.startswith(("application", "bootstrap")) and fname.endswith((".yml", ".yaml", ".properties"))
    ):
        return f"arquivo de configuração Spring '{norm}' exige aprovação explícita (`--allow-build-edits`)"
    return None


def safe_resolve_in_repo(repo: Path, rel_path: str) -> tuple[Path, tuple[str, ...]]:
    """Resolve `rel_path` dentro de `repo`, bloqueando traversal, caminhos absolutos e symlinks."""
    if not rel_path or not rel_path.strip():
        raise SecurityViolationError("Caminho de arquivo vazio recusado.")
    raw = rel_path.strip()
    if raw.startswith(("/", "\\")) or Path(raw).is_absolute() or (len(raw) >= 2 and raw[1] == ":"):
        raise SecurityViolationError(f"Caminho absoluto recusado: {rel_path}")

    repo_root = Path(repo).resolve()
    candidate = repo_root / raw

    # Verifica componentes intermediários e alvo contra symlinks (impede symlink escape mesmo antes do resolve)
    cur = repo_root
    for part in Path(raw).parts:
        if part in ("", "."):
            continue
        if part == "..":
            cur = cur.parent
            continue
        cur = cur / part
        if cur.is_symlink():
            raise SecurityViolationError(f"Escrita/leitura através de symlink recusada: {rel_path}")

    resolved = candidate.resolve()
    if not resolved.is_relative_to(repo_root) or resolved == repo_root:
        raise SecurityViolationError(f"Caminho fora do repositório recusado: {rel_path}")

    rel_parts = resolved.relative_to(repo_root).parts
    return resolved, rel_parts


def validate_file_access(
    repo: Path,
    rel_path: str,
    *,
    scope: Literal["dev", "qa_test", "any"] = "dev",
    allow_build_edits: bool = False,
) -> Path:
    """Valida caminho alvo contra denylist inviolável, política de build/config e escopo do agente."""
    resolved, rel_parts = safe_resolve_in_repo(repo, rel_path)

    inv_reason = _is_inviolable_path(rel_parts)
    if inv_reason is not None:
        raise SecurityViolationError(f"Política de segurança bloqueou '{rel_path}': {inv_reason}.")

    if scope == "qa_test":
        test_root = (Path(repo).resolve() / "src" / "test").resolve()
        if not resolved.is_relative_to(test_root):
            raise SecurityViolationError(
                f"QA só pode criar/alterar arquivos dentro de 'src/test/' (recusado: '{rel_path}')."
            )
        return resolved

    if scope == "dev" and not allow_build_edits:
        prot_reason = _is_protected_build_or_config(rel_parts)
        if prot_reason is not None:
            raise SecurityViolationError(f"Política de segurança bloqueou '{rel_path}': {prot_reason}.")

    return resolved


# ---------------- 4. Redaction e Detecção Determinística de Segredos ----------------
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "private_key",
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (
        "aws_access_key",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        "[REDACTED_AWS_KEY]",
    ),
    (
        "github_token",
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
        "[REDACTED_GITHUB_TOKEN]",
    ),
    (
        "gitlab_token",
        re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b"),
        "[REDACTED_GITLAB_TOKEN]",
    ),
    (
        "llm_api_key",
        re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b|\bAIza[0-9A-Za-z_-]{35}\b"),
        "[REDACTED_API_KEY]",
    ),
    (
        "telegram_bot_token",
        re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b"),
        "[REDACTED_TELEGRAM_TOKEN]",
    ),
    (
        "jwt_token",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        "[REDACTED_JWT]",
    ),
    (
        "url_credentials",
        re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s:@]{1,64}):([^/\s@]{3,128})@"),
        r"\1[REDACTED]:[REDACTED]@",
    ),
    (
        "config_secret_assignment",
        re.compile(
            r"(?i)(\b(?:password|passwd|pwd|client[_-]?secret|jwt[_-]?secret|api[_-]?key|access[_-]?key|"
            r"secret[_-]?key|private[_-]?key|auth[_-]?token|bearer[_-]?token|bot[_-]?token)\b\s*[:=]\s*)"
            r"(['\"]?)(?!\$\{)(?!<)([^'\"\s#${}<>\n]{6,})(\2)"
        ),
        r"\1[REDACTED_SECRET]",
    ),
)


def redact_secrets(text: str, *, extra_secrets: Iterable[str] = ()) -> str:
    """Mascara credenciais, tokens, chaves privadas e senhas de configuração em texto livre."""
    if not text:
        return text
    out = text
    for secret in extra_secrets:
        s = (secret or "").strip()
        if len(s) >= 6 and s in out:
            out = out.replace(s, "[REDACTED_TOKEN]")
    for _, pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def find_secrets(text: str) -> list[str]:
    """Retorna lista de categorias de segredos detectadas em `text` (sem expor os valores reais)."""
    if not text:
        return []
    found: list[str] = []
    for label, pat, _ in _SECRET_PATTERNS:
        if pat.search(text):
            found.append(label)
    return found


# ---------------- 5. Isolamento de Variáveis de Ambiente para BuildRunner ----------------
_SAFE_SUBPROCESS_ENV_KEYS: frozenset[str] = frozenset(
    {
        "PATH",
        "JAVA_HOME",
        "JRE_HOME",
        "M2_HOME",
        "MAVEN_HOME",
        "MAVEN_OPTS",
        "GRADLE_HOME",
        "GRADLE_USER_HOME",
        "HOME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "USER",
        "USERNAME",
        "LOGNAME",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TZ",
        "TMPDIR",
        "TEMP",
        "TMP",
        "TERM",
        "CI",
        "SystemRoot",
        "SYSTEMROOT",
        "COMSPEC",
        "PATHEXT",
        "WINDIR",
        "APPDATA",
        "LOCALAPPDATA",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
    }
)


def build_sanitized_subprocess_env(
    source_env: dict[str, str] | None = None,
    *,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """Cria ambiente enxuto por allowlist para execução do Maven, bloqueando vazamento de segredos do host."""
    base = os.environ if source_env is None else source_env
    clean = {k: v for k, v in base.items() if k in _SAFE_SUBPROCESS_ENV_KEYS}
    if extra:
        clean.update(extra)
    return clean
