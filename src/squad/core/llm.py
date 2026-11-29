"""Provedores de LLM. O padrão é o Antigravity CLI (`agy`) em modo headless."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class LLMResponse:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0


class LLMError(RuntimeError):
    pass


class LLMProvider(ABC):
    @abstractmethod
    def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse: ...


class AntigravityProvider(LLMProvider):
    """Chama o Antigravity CLI em modo headless: `agy -p='<prompt>' --output-format json --mode plan`.

    O `agy` é um agente (não há flag de system prompt nem de desligar ferramentas), então:
    - o system prompt é embutido no prompt;
    - roda em um diretório temporário vazio e em `--mode plan` (sem edições) para isolar o workspace;
    - cada chamada abre uma conversa nova (sem histórico, o que economiza tokens).
    """

    MAX_PROMPT_BYTES = 120_000  # limite de um argumento de linha de comando no Linux é ~128 KiB
    WINDOWS_MAX_PROMPT_CHARS = 30_000  # limite de CreateProcessW no Windows é 32.767 caracteres

    def __init__(self, binary: str = "agy", timeout: int = 300, mode: str = "plan", effort: str | None = None,
                 default_model: str | None = None):
        self.binary = binary
        self.timeout = timeout
        self.mode = mode
        self.effort = effort
        self.default_model = default_model  # usado quando o agente não define modelo

    @staticmethod
    def build_prompt(prompt: str, system: str | None) -> str:
        no_tools = (
            "IMPORTANTE: NÃO invoque nenhuma ferramenta (PROIBIDO usar grep, view_file, find_by_name, list_dir, "
            "run_command, etc. — o diretório de execução está vazio). Todo o contexto e código-fonte já estão "
            "fornecidos neste prompt. Responda IMEDIATAMENTE apenas com o objeto JSON solicitado."
        )
        sys_block = f"{system}\n\n{no_tools}" if system else no_tools
        return (
            f"<instrucoes_do_sistema>\n{sys_block}\n</instrucoes_do_sistema>\n\n"
            f"{prompt}\n\n"
            f"<lembrete_final>\n{no_tools}\n</lembrete_final>"
        )

    def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
        full = self.build_prompt(prompt, system)
        if os.name == "nt" and len(full) > self.WINDOWS_MAX_PROMPT_CHARS:
            # No Windows (CreateProcessW <= 32767 chars), preserva início (instruções/entrada) e fim (schema/erros)
            excess = len(full) - self.WINDOWS_MAX_PROMPT_CHARS + 120
            mid = len(prompt) // 2
            half = max(0, excess // 2)
            trimmed_prompt = prompt[: max(0, mid - half)] + "\n... (truncado para limite Windows) ...\n" + prompt[mid + half :]
            full = self.build_prompt(trimmed_prompt, system)
        if len(full.encode("utf-8")) > self.MAX_PROMPT_BYTES:
            raise LLMError(f"Prompt excede {self.MAX_PROMPT_BYTES} bytes; reduza o contexto (RAG/skills).")
        exe = shutil.which(self.binary) or self.binary
        cmd = [
            exe,
            "--output-format",
            "json",
            "--mode",
            self.mode,
            "--disable-slash-commands",
            f"--print-timeout={self.timeout}s",
        ]
        model = model or self.default_model
        if model:
            cmd += ["--model", model]
        if self.effort:
            cmd += ["--effort", self.effort]
        cmd += [f"-p={full}"]  # o agy exige o prompt colado à flag
        with tempfile.TemporaryDirectory(prefix="squad-agy-") as workdir:
            returncode, stdout_text, stderr_text = self._run_agy_process(cmd, workdir)
        try:
            data = json.loads(stdout_text)
        except json.JSONDecodeError as e:
            detail = (stderr_text or stdout_text).strip()[:500]
            raise LLMError(f"Saída inválida do agy (código {returncode}): {detail}") from e
        if returncode != 0 or data.get("status") != "SUCCESS":
            raise LLMError(f"agy falhou (status={data.get('status')}): {str(data.get('response') or data)[:500]}")
        usage = data.get("usage", {}) or {}
        cache_read = int(usage.get("cache_read_tokens", 0) or 0)
        thinking = int(usage.get("thinking_tokens", 0) or 0)
        return LLMResponse(
            text=data.get("response", ""),
            input_tokens=int(usage.get("input_tokens", 0) or 0) + cache_read,
            output_tokens=int(usage.get("output_tokens", 0) or 0) + thinking,
            thinking_tokens=thinking,
            cache_read_tokens=cache_read,
        )

    def _run_agy_process(self, cmd: list[str], workdir: str) -> tuple[int, str, str]:
        """Executa o `agy` lendo o JSON do stdout assim que disponível.

        Em respostas grandes, o `agy` emite o JSON completo no stdout mas pode travar
        no teardown interno (`Stopping conversation stream`). Ler linha a linha evita
        esperar 300s e perder uma resposta válida já gerada.
        """
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=workdir,
            )
        except FileNotFoundError as e:
            raise LLMError(f"Binário '{self.binary}' não encontrado no PATH") from e

        stdout_lines: list[str] = []
        stderr_chunks: list[str] = []
        json_line: list[str] = []
        done_event = threading.Event()

        def _read_stdout() -> None:
            assert proc.stdout is not None
            try:
                for line in iter(proc.stdout.readline, ""):
                    stdout_lines.append(line)
                    stripped = line.strip()
                    if stripped.startswith("{") and stripped.endswith("}"):
                        try:
                            parsed = json.loads(stripped)
                            if isinstance(parsed, dict) and "status" in parsed:
                                json_line.append(stripped)
                                done_event.set()
                                return
                        except json.JSONDecodeError:
                            pass
            finally:
                done_event.set()

        def _read_stderr() -> None:
            assert proc.stderr is not None
            try:
                stderr_chunks.append(proc.stderr.read())
            except Exception:
                pass

        t_out = threading.Thread(target=_read_stdout, daemon=True)
        t_err = threading.Thread(target=_read_stderr, daemon=True)
        t_out.start()
        t_err.start()

        finished = done_event.wait(timeout=self.timeout + 15)
        if not finished and not json_line:
            self._terminate_process(proc)
            raise LLMError(f"agy excedeu {self.timeout}s")

        try:
            returncode = proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            self._terminate_process(proc)
            returncode = 0 if json_line else (proc.returncode or 0)

        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)
        stdout_text = json_line[0] if json_line else "".join(stdout_lines)
        stderr_text = "".join(stderr_chunks)
        return returncode, stdout_text, stderr_text

    @staticmethod
    def _terminate_process(proc: subprocess.Popen) -> None:
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except Exception:
                pass


class ClaudeCodeProvider(LLMProvider):
    """Chama o Claude Code CLI em modo headless: `claude -p --output-format json --permission-mode plan --tools ""`.

    Vantagens no Windows e Linux:
    - O prompt completo é enviado via `stdin` (`input=full`), eliminando completamente o limite de 32 KB
      da API `CreateProcessW` do Windows.
    - A flag `--tools ""` desabilita nativamente todas as ferramentas do Claude Code, garantindo respostas
      diretas em turno único sem gasto extra de tokens.
    """

    def __init__(
        self,
        binary: str = "claude",
        timeout: int = 300,
        mode: str = "plan",
        effort: str | None = None,
        default_model: str | None = None,
    ):
        self.binary = binary
        self.timeout = timeout
        self.mode = mode
        self.effort = effort
        self.default_model = default_model

    def complete(self, prompt: str, *, system: str | None = None, model: str | None = None) -> LLMResponse:
        full = AntigravityProvider.build_prompt(prompt, system)
        exe = shutil.which(self.binary) or self.binary
        cmd = [
            exe,
            "-p",
            "--output-format",
            "json",
            "--permission-mode",
            self.mode,
            "--no-session-persistence",
            "--tools",
            "",
        ]
        model = model or self.default_model
        if model:
            cmd += ["--model", model]
        if self.effort:
            cmd += ["--effort", self.effort]
        with tempfile.TemporaryDirectory(prefix="squad-claude-") as workdir:
            try:
                proc = subprocess.run(
                    cmd,
                    input=full,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=self.timeout + 15,
                    cwd=workdir,
                )
            except subprocess.TimeoutExpired as e:
                raise LLMError(f"claude excedeu {self.timeout}s") from e
            except FileNotFoundError as e:
                raise LLMError(f"Binário '{self.binary}' não encontrado no PATH") from e
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as e:
            detail = (proc.stderr or proc.stdout).strip()[:500]
            raise LLMError(f"Saída inválida do claude (código {proc.returncode}): {detail}") from e
        is_err = bool(data.get("is_error")) or data.get("subtype") == "error" or data.get("status") == "ERROR"
        if proc.returncode != 0 or is_err:
            err_msg = data.get("result") or data.get("error") or data.get("response") or data
            raise LLMError(f"claude falhou: {str(err_msg)[:500]}")
        usage = data.get("usage", {}) or {}
        cache_read = int(usage.get("cache_read_input_tokens", 0) or 0)
        in_tok = (
            int(usage.get("input_tokens", 0) or 0)
            + cache_read
            + int(usage.get("cache_creation_input_tokens", 0) or 0)
        )
        out_tok = int(usage.get("output_tokens", 0) or 0)
        cost = float(data.get("total_cost_usd", 0.0) or 0.0)
        text = data.get("result") if data.get("result") is not None else data.get("response", "")
        return LLMResponse(
            text=str(text),
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=cache_read,
            cost_usd=cost,
        )


def create_llm_provider(
    provider: str | None = None,
    default_model: str | None = None,
    timeout: int = 300,
    effort: str | None = None,
) -> LLMProvider:
    """Cria o provedor de LLM (`agy` ou `claude`).

    Ordem de decisão quando `provider` é None ou `"auto"`:
    1. Variável de ambiente `SQUAD_PROVIDER` (`agy` ou `claude`), se definida;
    2. Se `agy` estiver instalado no PATH, usa `AntigravityProvider`;
    3. Se `claude` estiver instalado no PATH (ex.: máquina Windows sem Antigravity), usa `ClaudeCodeProvider`;
    4. Fallback padrão: `AntigravityProvider`.
    """
    prov = (provider or os.environ.get("SQUAD_PROVIDER") or "auto").strip().lower()
    eff = (effort or os.environ.get("SQUAD_EFFORT") or "").strip().lower() or None
    if prov in ("claude", "claude-code", "claudecode"):
        return ClaudeCodeProvider(timeout=timeout, effort=eff, default_model=default_model)
    if prov in ("agy", "antigravity"):
        return AntigravityProvider(timeout=timeout, effort=eff, default_model=default_model)
    if prov != "auto":
        raise ValueError(f"Provedor LLM desconhecido: '{provider}'. Use 'auto', 'agy' ou 'claude'.")
    if shutil.which("agy"):
        return AntigravityProvider(timeout=timeout, effort=eff, default_model=default_model)
    if shutil.which("claude"):
        return ClaudeCodeProvider(timeout=timeout, effort=eff, default_model=default_model)
    return AntigravityProvider(timeout=timeout, effort=eff, default_model=default_model)


def extract_json(text: str) -> dict:
    """Extrai o primeiro objeto JSON válido (priorizando bloco cercado ```json e raw_decode)."""
    for m in re.finditer(r"```(?:json)?\s*\n(.*?)```", text, flags=re.DOTALL | re.IGNORECASE):
        candidate = m.group(1).strip()
        if candidate.startswith("{"):
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass

    decoder = json.JSONDecoder()
    pos = 0
    while True:
        start = text.find("{", pos)
        if start == -1:
            break
        try:
            obj, _ = decoder.raw_decode(text, start)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
        pos = start + 1

    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise LLMError(f"Resposta sem JSON: {text[:200]}")
    try:
        parsed = json.loads(text[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
        raise LLMError("JSON retornado não é um objeto.")
    except json.JSONDecodeError as e:
        raise LLMError(f"JSON inválido na resposta: {e}") from e
