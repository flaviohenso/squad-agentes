---
name: database-migration-and-jpa
description: Boas práticas de banco de dados, migrations Flyway retrocompatíveis, índices, transações enxutas e performance JPA/Hibernate em APIs Spring Boot 4.
triggers:
  - "migration"
  - "flyway"
  - "tabela"
  - "coluna"
  - "índice"
  - "indice"
  - "index"
  - "jpa"
  - "query"
  - "lote"
  - "batch"
  - "transactional"
  - "banco"
  - "sql"
  - "repository"
---
# Database Migration & JPA Performance

Ao desenhar alterações de persistência ou revisar código JPA/Flyway:

1. **Migrations Flyway Retrocompatíveis (Zero-Downtime / Expand & Contract):**
   - Nunca edite uma migration já aplicada; crie sempre uma nova versão `V<N>__<descricao>.sql`.
   - Evite remover/renomear colunas diretamente em produção; adicione colunas como `NULL` ou com `DEFAULT` seguro antes de migrar código.
   - Preveja impacto de índices em tabelas grandes e indique em `data_model_changes` os índices necessários para novos filtros ou consultas `IgnoreCase`/compostas.

2. **Eficiência de Queries e N+1:**
   - Prefira queries derivadas ou JPQL com projeções/DTOs e `@EntityGraph` / `JOIN FETCH` quando relações `LAZY` forem serializadas, evitando o problema N+1.
   - Listagens devem sempre usar `Pageable`/`Page<T>` ou `Slice<T>` no banco, nunca `findAll()` filtrado em memória.
   - Operações em lote devem desduplicar IDs antes da consulta (`findAllById` / query `IN`) e evitar chamadas unitárias em loop quando uma operação em lote resolve em 1 round-trip.

3. **Escopo Transacional Enxuto:**
   - Serviços de leitura usam `@Transactional(readOnly = true)` na classe, e mutações usam `@Transactional` no método.
   - **Proibição crítica:** nunca mantenha `@Transactional` aberto ao redor de chamadas HTTP externas, filas remotas ou I/O de rede lento (causa esgotamento do pool de conexões HikariCP).
