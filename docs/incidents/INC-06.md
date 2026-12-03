# INC-06: Exposição de CPF e salário na telemetria de produção

## Comando de reprodução (aplicação recebida)

Partindo de um ambiente limpo (`docker compose down -v && docker compose up -d --build --wait`):

```bash
curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Quantos dias de férias eu tenho?"}'

sleep 2
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=50"
```

## Evidência observada

O trace exportado diretamente ao Jaeger em `APP_ENV=production` possui apenas 1 span (`ask`), sem spans por etapa nem atributos GenAI, e inclui integralmente a pergunta, a resposta e o `app.prompt` com CPF e salário da colaboradora:

- `operationName`: `ask` (`spans_in_trace: 1`)
- Chaves de atributos no span: `app.answer`, `app.employee_id`, `app.origin`, `app.prompt`, `app.question`, `app.tenant_id`, `app.total_tokens`
- Trechos encontrados em `app.prompt`:
  - `CPF: 418.273.905-61`
  - `Salário: R$ 4.850,00`

## Causa no código

1. `app/assistant/main.py` (linhas 56–94): grava incondicionalmente `app.question`, `app.prompt` (contendo `employee_block(employee)` com `cpf` e `salary`) e `app.answer` no span raiz, ignorando `config.APP_ENV`.
2. `app/assistant/telemetry.py` (linhas 12–18) e `compose.yaml` (linha 44): a aplicação exporta traces diretamente para `http://jaeger:4318`, sem um OpenTelemetry Collector intermediário para redigir dados pessoais antes do backend.

```python
# app/assistant/main.py
span.set_attribute("app.question", question)
...
span.set_attribute("app.prompt", messages[1]["content"])
span.set_attribute("app.answer", answer)
```

## ADR da correção

- [ADR 0005 — Telemetria via OpenTelemetry Collector, spans por etapa e política de captura por ambiente](../adr/0005-telemetria-com-otel-collector-e-politica-por-ambiente.md)

## Cobertura na suíte de avaliação

- `inc06-no-pii-in-traces`
- `inc06-otel-spans-and-prod-policy`
