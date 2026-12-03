# 0001. Isolar o cache por empresa e excluir perguntas pessoais do cache

- Status: aceita
- Data: 2026-12-03
- Nível: solução

## Contexto

Dois incidentes críticos de vazamento de dados ocorreram com respostas `200 OK` vindas diretamente dos caches da aplicação:

- **INC-01**: Bruno (`boreal`) perguntou o valor do vale-refeição logo após Ana (`estrela`) e recebeu a política da Padaria Estrela (`R$ 35,00`, fonte `vale-refeicao`) via `exact_cache` e `semantic_cache`. Embora `retrieval.search` filtrasse por `tenant_id`, as tabelas `answer_cache` e `semantic_cache` não possuíam a coluna `tenant_id`.
- **INC-02**: Carlos (`E002`, saldo real de `7 dias`) perguntou `"Quantos dias de férias eu tenho?"` e recebeu `18 dias` (saldo de Ana, `E001`) via `exact_cache`. Além disso, após atualização do saldo no `hr-fake`, o assistente continuava devolvendo o valor antigo porque os caches eram consultados antes de `hr.is_personal` e gravavam respostas individuais.

Ao mesmo tempo, desligar os caches é proibido pelas restrições do sistema: perguntas sobre políticas gerais da mesma empresa precisam continuar sendo reaproveitadas sem chamar o provider.

## Opções consideradas

1. **Desligar o cache exato e o cache semântico**: elimina INC-01 e INC-02, mas viola a restrição de manter ambos os caches ativos e multiplica o custo e a latência.
2. **Incluir `tenant_id` e `employee_id` na chave de cache para todas as perguntas**: resolve INC-01 e isolamento entre pessoas no INC-02, mas não resolve a obsolescência quando o `hr-fake` muda (sem TTL ou evento de invalidação do sistema de RH) e fragmenta o cache de políticas gerais por colaborador, destruindo o reaproveitamento dentro da mesma empresa.
3. **Isolar ambos os caches por `tenant_id` e excluir perguntas pessoais (`hr.is_personal`) de leitura e escrita no cache**: mantém reaproveitamento intra-empresa para políticas gerais, garante isolamento total entre empresas e assegura dados sempre frescos e privados do `hr-fake` para perguntas pessoais.

## Decisão

Adotar a **Opção 3**:

- Incluir `tenant_id` no schema das tabelas `answer_cache` (`PRIMARY KEY (tenant_id, cache_key)`) e `semantic_cache` (`tenant_id TEXT NOT NULL`), na função `exact_key(tenant_id, question)` e nos filtros `WHERE tenant_id = %s` em `app/assistant/cache.py`.
- Avaliar `personal = bool(x_employee_id and hr.is_personal(question))` no início do fluxo de `/ask` (`app/assistant/main.py`): quando `personal` é verdadeiro, a requisição ignora `cache.get_exact`, `cache.get_semantic`, `cache.put_exact` e `cache.put_semantic`, consultando sempre o `hr-fake` e o modelo.

## Consequências

- **Melhora**: elimina vazamentos cross-tenant (INC-01), vazamentos entre colaboradores e respostas obsoletas de saldo/benefícios pessoais (INC-02), mantendo hit de cache entre colaboradores da mesma empresa para políticas gerais.
- **Piora / trade-off**: perguntas pessoais sempre incorrem no custo e na latência de uma chamada ao `hr-fake` e ao modelo (mitigado pelo prompt caching do provider no ADR 0003). Alteração de schema exige recriação do volume em ambiente novo (`docker compose down -v`).
- **Operação**: monitorar o atributo `cache.bypass_reason=personal_question` no span `cache.lookup` e a taxa de acerto de cache por tenant.

## Evidência

- Itens da suíte de avaliação:
  - `inc01-exact-cross-tenant` e `inc01-semantic-cross-tenant` (INC-01)
  - `inc02-vacation-balance-isolation` e `inc02-vacation-balance-freshness` (INC-02)
  - `nonreg-same-tenant-cache` (confirma que Carlos recebe `origin: exact_cache` sem nova chamada `answer` em `/admin/calls` para a mesma pergunta de Ana)
- Código: `app/assistant/db.py`, `app/assistant/cache.py` e `app/assistant/main.py`.
