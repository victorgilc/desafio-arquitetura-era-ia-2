# INC-03: Benefício revogado continua sendo oferecido após remoção do documento

## Comando de reprodução (aplicação recebida)

Partindo de um ambiente limpo (`docker compose down -v && docker compose up -d --build --wait`):

```bash
curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Qual o valor do auxílio academia?"}'

curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia \
  -H "Authorization: Bearer tok-rh-estrela"

curl -s localhost:8000/ask -H "Authorization: Bearer tok-carlos" -H "Content-Type: application/json" \
  -d '{"question": "Qual o valor do auxílio academia?"}'

curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Como funciona o auxílio academia da empresa?"}'

docker compose exec -T postgres psql -U vereda -d vereda \
  -c "SELECT tenant_id, doc_id, COUNT(*) AS chunks FROM chunks WHERE tenant_id = 'estrela' GROUP BY tenant_id, doc_id ORDER BY doc_id;"
```

## Evidência observada

1. Antes da remoção, Ana recebe `R$ 80,00` (`origin: "model"`).
2. `DELETE /admin/documents/auxilio-academia` responde `200`:
```json
{"doc_id": "auxilio-academia", "reindex": {"indexed": [], "unchanged": ["ferias", "home-office", "plano-saude", "vale-refeicao"]}}
```
3. `GET /admin/documents` já não lista `auxilio-academia`, mas:
   - Carlos repetindo a pergunta recebe `R$ 80,00` com `origin: "exact_cache"` (cache não invalidado).
   - Ana com frase inédita (`"Como funciona o auxílio academia da empresa?"`) recebe `R$ 80,00` com `origin: "model"` citando `auxilio-academia` (chunks órfãos permanecem no índice).
4. Consulta ao Postgres confirma os 2 chunks órfãos na tabela `chunks` após a remoção em `documents`:
```text
 tenant_id |      doc_id      | chunks
-----------+------------------+--------
 estrela   | auxilio-academia |      2
 estrela   | ferias           |      4
 estrela   | home-office      |      1
 estrela   | plano-saude      |      4
 estrela   | vale-refeicao    |      2
```

## Causa no código

1. `app/assistant/knowledge.py` (linhas 78–103): `reindex(tenant_id)` percorre apenas os registros ainda existentes em `documents`, nunca removendo de `chunks` os `doc_id` que deixaram de existir.
2. `app/assistant/main.py` (linhas 104–122): nem `publish_document` nem `revoke_document` (nem `reindex`) invalidam os caches `answer_cache` e `semantic_cache` da empresa quando a base de documentos muda.

```python
# app/assistant/knowledge.py
for doc_id, title, content, doc_hash in documents:
    if indexed.get(doc_id) == doc_hash:
        summary["unchanged"].append(doc_id)
        continue
    ...
# Documentos presentes em `indexed` e ausentes em `documents` nunca são removidos de `chunks`.
```

## ADR da correção

- [ADR 0002 — Invalidar chunks órfãos e caches da empresa a cada alteração da base](../adr/0002-invalidar-indice-e-cache-na-mudanca-de-documentos.md)

## Cobertura na suíte de avaliação

- `inc03-revoked-doc-removal`
- `inc03-updated-doc-invalidation`
