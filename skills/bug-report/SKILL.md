---
name: bug-report
description: Padrão de reporte de defeitos e auditoria de cobertura de testes por QA em APIs Java / Spring Boot.
---
# QA Execution & Bug Reporting

## Auditoria de Execução
- Verifique cada cenário planejado (`SC-1..SC-N`) e cada critério de aceite (`AC-1..AC-N`) contra o código implementado, os testes existentes e o resultado real do build Maven (`mvn test`).
- Se faltar cobertura automatizada para algum cenário relevante de borda ou contrato e você puder adicioná-la sem alterar código de produção, inclua apenas arquivos de teste (`src/test/java/...`) em `additional_test_changes`.
- **Nunca modifique código de produção** (`src/main/java/...`) — papel de QA é testar e reportar defeitos aos engenheiros.

## Padrão de Bug Report
Cada bug encontrado deve conter:
- `id`: identificador (`BUG-1`, `BUG-2`...)
- `severity`: `critical` | `high` | `medium` | `low`
- `title`: título curto e objetivo
- `scenario_id`: cenário ou `AC-*` que falhou
- `steps_to_reproduce`: requisição HTTP / parâmetros exatos
- `expected`: comportamento esperado pelo contrato/critério
- `actual`: comportamento observado no código ou nos testes
- `file_hint`: classe/método suspeito para orientar o Dev
