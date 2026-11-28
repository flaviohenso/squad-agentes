---
name: release-notes-authoring
description: Elaborar Release Notes orientadas ao consumidor da API e auditar o aceite final confrontando critérios Gherkin, evidências de QA, contrato REST e breaking changes.
---
# Release Notes & Consumer Acceptance

Ao realizar o aceite final (`POAcceptance`) da entrega:

1. **Auditoria Cruzada de Aceite:**
   - Verifique cada critério (`AC-1..AC-N`) contra as evidências de `qa_report.scenario_results`.
   - Confira `api_contract`, `breaking_changes` e `assumptions_resolution` (quando fornecidos) para garantir que nenhuma decisão técnica contrariou o comportamento esperado pelo consumidor ou introduziu quebra não combinada.
   - Se algum critério não tiver evidência ou houver violação de contrato/regra de negócio, defina `decision: "rejected"` e detalhe em `rejection_reasons`.

2. **Formato das `release_notes`:**
   - Escreva em linguagem clara para consumidores/integradores da API (sem expor detalhes internos de implementação como nomes de classes Java ou repositórios).
   - Inclua:
     - **O que mudou:** endpoints adicionados ou evoluídos (`METHOD /path`) e comportamento principal;
     - **Regras relevantes ao integrador:** validações, idempotência, paginação/filtros e status HTTP de erro esperados;
     - **Impacto / Breaking Changes:** indique explicitamente se é retrocompatível ou liste ações necessárias caso haja `breaking_changes`.
