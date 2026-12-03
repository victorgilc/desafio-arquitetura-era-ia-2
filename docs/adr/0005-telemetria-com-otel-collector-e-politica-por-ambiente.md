# 0005. Roteamento de telemetria via OpenTelemetry Collector com redação de PII e política por ambiente

- Status: aceita
- Data: 2026-12-03
- Nível: corporativa

## Contexto

No **INC-06**, a auditoria do DPO encontrou CPF (`418.273.905-61`) e salário (`R$ 4.850,00`) de colaboradores nos traces do Jaeger em produção (`APP_ENV=production`). Além disso, cada requisição ao `/ask` gerava apenas um único span (`ask`), sem visibilidade das etapas intermediárias (cache, consulta ao RH, busca vetorial, chamada ao modelo) nem métricas padronizadas de consumo de tokens (inclusive `cached_tokens`, o que também retardou a detecção do INC-04).

Duas necessidades precisam ser verdadeiras simultaneamente: o DPO exige que CPF e salário nunca cheguem ao Jaeger em nenhum ambiente e que produção não grave conteúdo bruto de conversas; o suporte precisa inspecionar em `development` as mensagens efetivamente enviadas ao modelo (inclusive data e hora atuais) para depurar incidentes.

## Opções consideradas

1. **Redigir apenas no código da aplicação e continuar exportando direto para o Jaeger**: acopla a aplicação ao backend de traces e falha se qualquer atributo novo capturar PII por engano no futuro.
2. **Desligar completamente a captura de mensagens em todos os ambientes**: protege dados pessoais, mas impede o suporte e a engenharia de investigar falhas de contexto/prompt em `development`.
3. **Introduzir um OpenTelemetry Collector (`otel-collector`) com redação de PII no pipeline, instrumentar spans por etapa com GenAI semantic conventions e controlar a captura de conteúdo exclusivamente por `APP_ENV`**: desacopla aplicação do backend, aplica defesa em camada de infraestrutura (última barreira antes do Jaeger) e atende tanto DPO quanto suporte.

## Decisão

Adotar a **Opção 3** como padrão corporativo para serviços com IA:

- Adicionar o serviço `otel-collector` (`otel/opentelemetry-collector-contrib:0.123.0`) ao `compose.yaml`, com configuração versionada em `otel/collector-config.yaml`. A aplicação exporta via OTLP/HTTP exclusivamente para `http://otel-collector:4318`, e somente o Collector exporta para `http://jaeger:4318`.
- Configurar o processor `transform/redact_pii` no Collector para substituir CPF (`\d{3}\.\d{3}\.\d{3}-\d{2}` → `[CPF_REDACTED]`) e salários (`Salário: ...` e valores monetários de folha → `[SALARY_REDACTED]`) em todos os atributos de todos os spans antes do envio ao Jaeger.
- Instrumentar `/ask` com spans por etapa: raiz `ask` (`app.tenant_id`, `app.employee_id`, `app.origin`), `cache.lookup`, `hr.lookup`, `retrieval.search`, `llm.chat` (com `gen_ai.system`, `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`), `security.output_guardrail` e `cache.store`.
- Controlar a captura de conteúdo numa única configuração (`APP_ENV` no `compose.yaml` via `${APP_ENV:-production}`): em `production`, nenhum conteúdo (pergunta, mensagens ou resposta) é anexado aos spans; em `development`, `gen_ai.input.messages` (`system` e `user`), `gen_ai.output.messages`, `app.question` e `app.answer` são anexados — sempre passando pela redação do Collector.

## Consequências

- **Melhora**: zero CPF e zero salário no Jaeger em qualquer ambiente (inclusive contra erros futuros de instrumentação); rastreabilidade ponta a ponta por etapa do RAG e visibilidade imediata de `cache_read.input_tokens`; troca de backend (ex.: Jaeger → Langfuse/Tempo) passa a ser apenas alteração de exporter no Collector.
- **Piora / trade-off**: mais um container leve (`otel-collector`) na topologia e pequena sobrecarga de regex no pipeline de traces.
- **Operação**: validar a configuração do Collector em subida (`docker compose logs otel-collector`) e auditar periodicamente padrões de redação quando novos campos sensíveis entrarem no `hr-fake`.

## Evidência

- Itens da suíte de avaliação:
  - `inc06-no-pii-in-traces` (zero CPF e salários em `/api/traces?service=vereda-assistant&limit=500`)
  - `inc06-otel-spans-and-prod-policy` (spans por etapa, atributos GenAI, `app.tenant_id`/`app.origin` e ausência de conteúdo bruto em `production`)
- Validação manual/roteiro em `development`: `gen_ai.input.messages` presente com `system` (incluindo `Data e hora atual:`), `user` e campos redigidos como `[CPF_REDACTED]` e `[SALARY_REDACTED]`.
- Arquivos: `otel/collector-config.yaml`, `compose.yaml`, `app/assistant/config.py`, `app/assistant/main.py`.
