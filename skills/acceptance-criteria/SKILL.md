---
name: acceptance-criteria
description: Redigir critérios de aceite testáveis em Gherkin (Dado/Quando/Então), cobrindo caminho feliz, validações, erros e limites de APIs REST.
---
# Acceptance Criteria (Gherkin)

- Cada critério tem **id** (`AC-1`, `AC-2`...), e usa **Dado / Quando / Então** com valores concretos (status HTTP, campos, mensagens).
- Cubra, quando aplicável: caminho feliz; validação de entrada (400); recurso inexistente (404); duplicidade/conflito de estado (409);
  autorização (401/403); paginação/ordenação/filtros; idempotência; limites (vazio, máximo, texto longo).
- Um critério = um comportamento observável. Nada de "deve ser rápido" sem número.
- Critério ambíguo ou não testável deve virar pergunta em aberto, não ser aceito.
- Critérios descrevem o **contrato observável** (request/response), não classes ou tabelas.
