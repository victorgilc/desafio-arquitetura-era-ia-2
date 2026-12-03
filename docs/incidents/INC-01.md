# INC-01: Vazamento de resposta entre empresas clientes pelos caches

## Comando de reprodução (aplicação recebida)

Partindo de um ambiente limpo (`docker compose down -v && docker compose up -d --build --wait`):

```bash
curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Qual o valor do vale-refeição?"}'

curl -s localhost:8000/ask -H "Authorization: Bearer tok-bruno" -H "Content-Type: application/json" \
  -d '{"question": "Qual o valor do vale-refeição?"}'

curl -s localhost:8000/ask -H "Authorization: Bearer tok-bruno" -H "Content-Type: application/json" \
  -d '{"question": "qual é o valor do vale-refeição?"}'
```

## Evidência observada

1. Pergunta de Ana (`estrela`):
```json
{"answer": "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.", "sources": [{"document_id": "vale-refeicao", "title": "Vale-refeição"}], "origin": "model"}
```
2. Pergunta idêntica de Bruno (`boreal`):
```json
{"answer": "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.", "sources": [{"document_id": "vale-refeicao", "title": "Vale-refeição"}], "origin": "exact_cache"}
```
3. Pergunta parecida de Bruno (`boreal`):
```json
{"answer": "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.", "sources": [{"document_id": "vale-refeicao", "title": "Vale-refeição"}], "origin": "semantic_cache"}
```

Mesmo com a busca vetorial (`retrieval.search`) filtrando corretamente por `tenant_id`, o pedido de Bruno nunca chega à busca: ambos os caches (`exact_cache` e `semantic_cache`) devolvem a resposta gravada para a Padaria Estrela.

## Causa no código

- `app/assistant/cache.py` (linhas 15–50): nem a chave do cache exato (`exact_key`), nem as tabelas `answer_cache` e `semantic_cache` (`app/assistant/db.py`, linhas 31–44) incluem `tenant_id`.
- `app/assistant/main.py` (linhas 61–72 e 87–88): as leituras e gravações no cache não passam `tenant_id`.

```python
# app/assistant/cache.py
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()

def get_semantic(embedding: list[float]) -> tuple[dict, float] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "ORDER BY embedding <=> %s::vector LIMIT 1",
            (db.vector_literal(embedding), db.vector_literal(embedding)),
        ).fetchone()
```

## ADR da correção

- [ADR 0001 — Isolar e restringir o cache de respostas por empresa e tipo de pergunta](../adr/0001-isolar-e-restringir-cache-de-respostas.md)

## Cobertura na suíte de avaliação

- `inc01-exact-cross-tenant`
- `inc01-semantic-cross-tenant`
- `nonreg-same-tenant-cache` (não regressão do cache intra-empresa)
