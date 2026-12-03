# 0002. Invalidar chunks órfãos e caches da empresa a cada alteração da base

- Status: aceita
- Data: 2026-12-03
- Nível: solução

## Contexto

No **INC-03**, o RH da Padaria Estrela revogou o benefício `auxilio-academia` via `DELETE /admin/documents/auxilio-academia`. O documento desapareceu de `GET /admin/documents`, porém:

1. Perguntas já feitas continuaram devolvendo `R$ 80,00` com `origin: exact_cache`, pois nenhum cache era invalidado.
2. Perguntas com formulação inédita continuaram devolvendo `R$ 80,00` com `origin: model` citando `auxilio-academia`, pois `knowledge.reindex(tenant_id)` iterava apenas sobre os documentos presentes em `documents` e deixava 2 chunks órfãos em `chunks`.
3. O mesmo problema ocorria ao publicar uma nova versão de documento existente (ex.: alteração do `home-office` de `R$ 150,00` para `R$ 200,00`): perguntas já cacheadas continuavam devolvendo o valor antigo.

## Opções consideradas

1. **Remover chunks apenas dentro de `delete_document` sem mexer em `reindex` nem nos caches**: corrige parcialmente remoções, mas deixa `reindex` não-idempotente e não resolve respostas antigas presas no `answer_cache` e no `semantic_cache`.
2. **Invalidar no cache apenas entradas que citam o `doc_id` alterado/removido**: complexo e incompleto, pois respostas negativas (`"Não encontrei"`, com `sources: []`) ou respostas combinadas podem passar a ser válidas ou inválidas quando um novo documento é publicado ou atualizado.
3. **Tornar `knowledge.reindex(tenant_id)` idempotente com remoção de chunks órfãos e invalidar todo o cache da empresa (`answer_cache` e `semantic_cache`) sempre que houver documento indexado ou removido**: simples, determinístico, cobre criação, atualização e revogação, e não afeta outras empresas clientes.

## Decisão

Adotar a **Opção 3**:

- Em `app/assistant/knowledge.py` (`reindex(tenant_id)`): calcular o conjunto de `doc_id` presentes em `chunks` que não existem mais em `documents` para aquele `tenant_id`, removendo todos os seus chunks e registrando-os em `summary["removed"]`.
- Quando `summary["indexed"]` ou `summary["removed"]` não estiver vazio, chamar `cache.invalidate_tenant(tenant_id)` para limpar `answer_cache` e `semantic_cache` exclusivamente daquela empresa.

## Consequências

- **Melhora**: garante consistência imediata entre a tabela fonte (`documents`) e todos os estados derivados (`chunks`, `answer_cache`, `semantic_cache`), tanto em revogações quanto em atualizações. `reindex` torna-se idempotente e autocorretivo.
- **Piora / trade-off**: após uma alteração de documento pelo RH, o cache daquela empresa reaquece do zero (frio temporariamente), aumentando momentaneamente as chamadas ao modelo para aquela empresa — sem impactar os demais tenants.
- **Operação**: `reindex` registra em log e retorna `indexed`, `removed`, `unchanged` e `cache_invalidated`.

## Evidência

- Itens da suíte de avaliação:
  - `inc03-revoked-doc-removal` (INC-03 — remoção de `auxilio-academia`, pergunta repetida e pergunta inédita)
  - `inc03-updated-doc-invalidation` (INC-03 — atualização de `home-office` de `R$ 150,00` para `R$ 200,00`)
- Código: `app/assistant/knowledge.py` (`reindex`) e `app/assistant/cache.py` (`invalidate_tenant`).
