---
name: api-product-discovery
description: Boas práticas de Product Owner para descoberta e refinamento de APIs REST: fatiamento INVEST, cobertura de erros/idempotência/limites, retrocompatibilidade e métricas de sucesso.
---
# API Product Discovery & Refinement

Ao transformar uma demanda em `RefinedStory`, aplique os seguintes critérios de produto:

1. **Slicing (INVEST):**
   - Verifique se a demanda mistura capacidades independentes que deveriam ser fatiadas ou sinalizadas em `assumptions`/`out_of_scope`.
   - Mantenha a história focada no valor ao consumidor da API, sem propor classes, tabelas ou frameworks.

2. **Checklist de Produto para APIs REST:**
   - **Caminho feliz:** qual é o resultado observável e quais campos são essenciais para o consumidor?
   - **Erros de negócio vs entrada inválida:** quando deve falhar por validação (`400`), recurso inexistente (`404`), conflito de estado/duplicidade (`409`) ou autorização (`401`/`403`)?
   - **Idempotência e estados atuais:** o que acontece se a operação for repetida com os mesmos dados ou aplicada a um recurso já no estado alvo?
   - **Limites e volume:** há tamanho máximo de lista/lote, paginação ou filtro opcional/obrigatório?
   - **Retrocompatibilidade funcional:** consumidores atuais continuam funcionando sem quebrar contratos ou comportamentos pré-existentes?

3. **Separação de Suposições vs Perguntas em Aberto:**
   - Dúvidas de **regra de negócio** que mudam o comportamento visível ao consumidor (e não estão na demanda) vão para `open_questions` (máx. 3, objetivas).
   - Detalhes **técnicos** (DTOs, índices, transações, formato padrão de erro) vão para `assumptions` prefixados com `[Técnico - confirmar Tech Lead]`, para que o Tech Lead confirme explicitamente.
   - Suposições razoáveis de produto (ex.: preservação de comportamento existente) vão em `assumptions` prefixadas com `[Negócio]`.

4. **Métricas de Sucesso (`success_metrics`):**
   - Quando a demanda trouxer metas de negócio, SLAs ou objetivos operacionais mensuráveis (ex.: reduzir chamadas N:1, tempo de resposta, taxa de erro), registre em `success_metrics`.
