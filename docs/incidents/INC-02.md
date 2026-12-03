# INC-02: Saldo de férias de outro colaborador e dados pessoais desatualizados

## Comando de reprodução (aplicação recebida)

Partindo de um ambiente limpo (`docker compose down -v && docker compose up -d --build --wait`):

```bash
curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Quantos dias de férias eu tenho?"}'

curl -s localhost:8000/ask -H "Authorization: Bearer tok-carlos" -H "Content-Type: application/json" \
  -d '{"question": "Quantos dias de férias eu tenho?"}'

curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E001 \
  -H "Content-Type: application/json" -d '{"vacation_days": 10}'

curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Quantos dias de férias eu tenho?"}'
```

## Evidência observada

1. Ana (`E001`, saldo real `18` dias):
```json
{"answer": "Saldo de férias disponível: 18 dias.", "sources": [], "origin": "model"}
```
2. Carlos (`E002`, saldo real `7` dias) recebeu o saldo de Ana vindo do cache:
```json
{"answer": "Saldo de férias disponível: 18 dias.", "sources": [], "origin": "exact_cache"}
```
3. Após alterar o saldo de Ana no `hr-fake` para `10` dias, Ana continuou recebendo o valor antigo:
```json
{"answer": "Saldo de férias disponível: 18 dias.", "sources": [], "origin": "exact_cache"}
```

## Causa no código

- `app/assistant/main.py` (linhas 61–88): os caches exato e semântico são consultados **antes** de verificar `hr.is_personal(question)` e toda resposta (inclusive as dependentes de dados individuais e mutáveis do `hr-fake`) é gravada nos caches compartilhados sem `employee_id` e sem política de não-cacheabilidade.

```python
# app/assistant/main.py
cached = cache.get_exact(question)
if cached is not None:
    span.set_attribute("app.origin", "exact_cache")
    return {**cached, "origin": "exact_cache"}
...
employee = None
if x_employee_id and hr.is_personal(question):
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)
cache.put_semantic(question, embedding, response)
```

## ADR da correção

- [ADR 0001 — Isolar e restringir o cache de respostas por empresa e tipo de pergunta](../adr/0001-isolar-e-restringir-cache-de-respostas.md)

## Cobertura na suíte de avaliação

- `inc02-vacation-balance-isolation`
- `inc02-vacation-balance-freshness`
