# INC-04: Custo de IA triplicado por quebra silenciosa do prompt caching

## Comando de reprodução (aplicação recebida)

Partindo de um ambiente limpo (`docker compose down -v && docker compose up -d --build --wait`):

```bash
curl -s -X POST localhost:8090/admin/reset

curl -s localhost:8000/ask -H "Authorization: Bearer tok-daniela" -H "Content-Type: application/json" \
  -d '{"question": "Qual a operadora do plano de saúde?"}'

curl -s localhost:8000/ask -H "Authorization: Bearer tok-daniela" -H "Content-Type: application/json" \
  -d '{"question": "As férias coletivas são descontadas do saldo?"}'

curl -s "localhost:8090/admin/calls?last=10"
```

## Evidência observada

Nas duas chamadas consecutivas `task: "answer"` registradas pelo `provider-fake`, `cached_tokens` permanece `0`, mantendo custo cheio (`US$ 0,0045` por chamada) e latência maior (`~1.350 ms`):

```json
[
  {"id": "9b251a1957d2", "model": "gpt-fake-large", "task": "answer", "status": 200, "input_tokens": 1643, "cached_tokens": 0, "output_tokens": 41, "cost_usd": 0.0045175, "duration_ms": 1369},
  {"id": "365e48b1f894", "model": "gpt-fake-large", "task": "answer", "status": 200, "input_tokens": 1657, "cached_tokens": 0, "output_tokens": 35, "cost_usd": 0.0044925, "duration_ms": 1314}
]
```

Cruzando com `app/CHANGELOG.md`, a alteração de `2026-08-12` ("O assistente passa a receber a data e a hora atuais no início das instruções do modelo") coincide exatamente com o salto de custo de `US$ 1,59/dia` para `US$ 5,43/dia` relatado pelo Financeiro.

## Causa no código

- `app/assistant/prompt.py` (linhas 66–68): `system_prompt()` coloca `datetime.now(BRT).isoformat()` (variável a cada microssegundo) **antes** do `MANUAL` estático (`5.759` caracteres ≈ `1.440` tokens). Como o prompt caching do provider funciona por match de prefixo a partir de 1.024 tokens, qualquer caractere diferente no início invalida o prefixo inteiro.

```python
# app/assistant/prompt.py
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

## ADR da correção

- [ADR 0003 — Estabilizar o prefixo estático do prompt para preservar o prompt caching](../adr/0003-estabilizar-prefixo-do-prompt-para-cache-do-provider.md)

## Cobertura na suíte de avaliação

- `inc04-prompt-cache-prefix-reuse`
