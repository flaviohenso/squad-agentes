from __future__ import annotations

import json
import stat

import pytest

from squad.core.llm import AntigravityProvider, LLMError


def fake_agy(tmp_path, payload: dict, code: int = 0):
    """Cria um 'agy' falso que registra seus argumentos e imprime o JSON dado."""
    script = tmp_path / "agy"
    script.write_text(
        "#!/usr/bin/env bash\n"
        f"printf '%s\\n' \"$@\" > {tmp_path}/args.txt\n"
        f"cat <<'EOF'\n{json.dumps(payload)}\nEOF\nexit {code}\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


OK = {"status": "SUCCESS", "response": '{"ok": true}',
      "usage": {"input_tokens": 100, "cache_read_tokens": 50, "output_tokens": 7, "thinking_tokens": 3}}


def test_success_parses_response_and_usage(tmp_path):
    p = AntigravityProvider(binary=fake_agy(tmp_path, OK))
    r = p.complete("olá", system="sys", model="claude-sonnet-5-5-medium")
    assert r.text == '{"ok": true}' and r.input_tokens == 150 and r.output_tokens == 10
    args = (tmp_path / "args.txt").read_text().splitlines()
    assert "--mode" in args and "plan" in args and "--model" in args
    raw = (tmp_path / "args.txt").read_text()
    assert "-p=<instrucoes_do_sistema>" in raw and "sys" in raw and "olá" in raw


def test_error_status_raises(tmp_path):
    p = AntigravityProvider(binary=fake_agy(tmp_path, {"status": "ERROR", "response": "falha auth"}))
    with pytest.raises(LLMError, match="falha auth"):
        p.complete("x")


def test_prompt_too_large():
    with pytest.raises(LLMError, match="excede"):
        AntigravityProvider(binary="agy").complete("x" * 130_000)


def test_missing_binary():
    with pytest.raises(LLMError, match="não encontrado"):
        AntigravityProvider(binary="agy-inexistente").complete("x")


def test_hang_after_json_output_still_succeeds_quickly(tmp_path):
    script = tmp_path / "agy-hang"
    script.write_text(
        "#!/usr/bin/env bash\n"
        f"printf '%s\\n' '{json.dumps(OK)}'\n"
        "sleep 60\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    p = AntigravityProvider(binary=str(script), timeout=10)
    r = p.complete("olá")
    assert r.text == '{"ok": true}' and r.input_tokens == 150 and r.output_tokens == 10

