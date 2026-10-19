---
name: impact-analysis
description: Analisar o impacto técnico de uma mudança usando o mapa do repositório, o perfil do projeto e o grafo de dependências do RAG.
---
# Impact Analysis

1. Parta do **PROJECT_PROFILE** (stack, camadas, convenções) e do **Repo Map**: a mudança deve **seguir as convenções existentes** (camadas, DTOs, erros, testes).
2. Identifique componentes existentes a **modificar** e os a **criar**, por camada (controller, service, repository, entity, dto, migration).
3. Use a seção **Impacto** (grafo): classes que dependem do que será alterado precisam ser revisadas e testadas.
4. Sinalize: mudança de contrato existente (**breaking change**), migração de banco, impacto em consumidores, efeito em testes existentes.
5. Prefira **reutilizar** classes/padrões do repositório a criar novos. Cite nomes reais de classes/pacotes do contexto; nunca invente classes que não existam sem marcá-las como `new`.
6. Se o contexto do RAG não cobre algo, diga isso em `open_questions` em vez de supor.
