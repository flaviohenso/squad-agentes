---
name: api-test-design
description: Técnicas de exploração e desenho de cenários de teste para APIs REST (particionamento de equivalência, valores-limite, contrato HTTP, segurança e idempotência).
---
# API Test Design & Exploration

## Princípios
- Desenhe os cenários **a partir do contrato e das regras de negócio**, sem depender da implementação interna dos desenvolvedores (evita viés de confirmação).
- Garanta rastreabilidade: todo `AcceptanceCriterion` (`AC-1..AC-N`) deve ser coberto por pelo menos um cenário (`covers_criteria`).

## Categorias obrigatórias de cenários
1. **Happy Path (`positive`):** fluxo principal atendendo aos critérios de aceite, verificando status HTTP, headers e payload completo.
2. **Negativos e Validação (`negative`):** entradas mal formatadas, tipos inválidos, parâmetros ausentes/vazios, verificando status `400/404/409` e conformidade com `ProblemDetail` (RFC 9457).
3. **Valores-Limite e Borda (`boundary`):** strings vazias, apenas espaços em branco (`"   "`), variações de maiúsculas/minúsculas, tamanhos máximos, listas vazias, paginação na página 0 ou vazia.
4. **Contrato e Regressão (`contract`):** garantir que filtros ou campos novos não quebram os parâmetros existentes (ex.: filtro antigo continua funcionando isoladamente e combinado).
5. **Segurança/Dados (`security`):** caracteres especiais na query string, tentativa de injeção/wildcards (`%`, `_`), não exposição de stacktrace.
