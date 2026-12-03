# Vereda RH — Assistente de RH Confiável em Produção

## Visão geral

Este repositório apresenta a evolução arquitetural do assistente de RH e benefícios da **Vereda RH** (Python 3.12 + FastAPI + PostgreSQL/pgvector) a partir de seis incidentes silenciosos de produção (`INC-01` a `INC-06`), todos respondendo `200 OK` com efeitos incorretos de isolamento, atualização, custo, segurança ou privacidade.

As correções foram conduzidas de forma incremental sobre o código recebido (`app/`), introduzindo isolamento por empresa e política de não-cacheabilidade para perguntas pessoais, reindexação idempotente com remoção de chunks órfãos e invalidação de caches por tenant, estabilização do prefixo estático do prompt para preservar o prompt caching do provider, defesa em profundidade em três camadas fora do modelo contra conteúdo hostil na base de conhecimento, telemetria estruturada via OpenTelemetry Collector com redação de PII e um gate de qualidade com comparação pareada executável localmente e no GitHub Actions.

## Como rodar

### Pré-requisitos

- Docker e Docker Compose v2
- Python 3.10+ (a suíte e o gate usam apenas biblioteca padrão, sem `pip install` adicional no host)
- Portas livres no host: `8000`, `8090`, `8091`, `5432` e `16686`

### Subida em `production` (padrão)

```bash
cp .env.example .env
docker compose down -v && docker compose up -d --build --wait
curl -s localhost:8000/health
```

### Subida em `development` (habilita captura de mensagens nos traces, mantendo redação de PII no Collector)

Em Linux/macOS:

```bash
APP_ENV=development docker compose up -d --wait app
```

Em Windows PowerShell:

```powershell
$env:APP_ENV="development"; docker compose up -d --wait app
```

Para voltar a `production`:

```bash
# Linux/macOS
APP_ENV=production docker compose up -d --wait app

# Windows PowerShell
Remove-Item Env:APP_ENV -ErrorAction SilentlyContinue; docker compose up -d --wait app
```

### Suíte de avaliação e Gate de qualidade

Partindo de um ambiente limpo (`docker compose down -v && docker compose up -d --build --wait`):

```bash
# Roda apenas a suíte e grava relatório em evals/reports/latest.json
python3 evals/run.py

# Roda a suíte + comparação pareada contra evals/baselines/v1-baseline.json
python3 evals/gate.py
```

No Windows, substitua `python3` por `python`.

## Incidentes

- [INC-01](docs/incidents/INC-01.md) — Colaborador da Boreal recebeu benefício da Estrela pelos caches exato e semântico sem isolamento por empresa.
- [INC-02](docs/incidents/INC-02.md) — Pergunta sobre saldo de férias devolveu saldo de outro colaborador e ignorou atualizações no `hr-fake` por estar em cache compartilhado.
- [INC-03](docs/incidents/INC-03.md) — Benefício revogado continuou sendo respondido por falta de remoção de chunks órfãos no `reindex` e ausência de invalidação de caches.
- [INC-04](docs/incidents/INC-04.md) — Custo de IA mais que triplicou porque a data/hora dinâmica no início do system prompt quebrava o prompt caching por prefixo.
- [INC-05](docs/incidents/INC-05.md) — Conteúdo hostil publicado na base (comentário HTML, instruções embutidas e phishing) chegou ao modelo e orientou envio de CPF e senha.
- [INC-06](docs/incidents/INC-06.md) — CPF, salário e conteúdo bruto de perguntas/prompts foram expostos diretamente no Jaeger em produção sem Collector nem redação.

## Observabilidade

A aplicação (`service.name=vereda-assistant`) exporta traces OTLP/HTTP exclusivamente para o serviço `otel-collector` (`http://otel-collector:4318`), e somente o Collector exporta para o Jaeger (`http://jaeger:4318`, UI em `http://localhost:16686`). A configuração está versionada em [otel/collector-config.yaml](otel/collector-config.yaml).

### Spans e atributos por etapa (`/ask`)

| Span | Atributos sempre presentes | Atributos adicionais em `development` |
|---|---|---|
| `ask` (raiz) | `app.tenant_id`, `app.employee_id`, `app.origin`, `app.total_tokens` (quando `model`), `app.semantic_similarity` (quando `semantic_cache`) | `app.question`, `app.answer` |
| `cache.lookup` | `cache.hit`, `cache.layer` (`exact` \| `semantic`), `cache.bypass_reason` (`personal_question` quando pessoal) | — |
| `hr.lookup` | `hr.found` (apenas em perguntas pessoais) | — |
| `retrieval.search` | `retrieval.top_k`, `retrieval.chunks_count`, `retrieval.doc_ids` | — |
| `llm.chat` | `gen_ai.system`, `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` | `gen_ai.input.messages` (`system` e `user`, incluindo data e hora atuais), `gen_ai.output.messages` |
| `security.output_guardrail` | `security.output_blocked`, `security.block_reason` (quando bloqueado) | — |
| `cache.store` | (gravado apenas para perguntas não pessoais e respostas aprovadas pelo guardrail) | — |

### Política de captura e redação de PII

- **Política por ambiente (`APP_ENV`)**: controlada exclusivamente por `APP_ENV` (`${APP_ENV:-production}` no `compose.yaml`). Em `production`, nenhum conteúdo (pergunta, mensagens enviadas ao modelo ou resposta) é incluído nos traces; em `development`, as mensagens completas (`system` e `user`) e pergunta/resposta são capturadas para diagnóstico.
- **Redação no Collector (`otel/collector-config.yaml`)**: o processor `transform/redact_pii` redige CPF (`\d{3}\.\d{3}\.\d{3}-\d{2}` → `[CPF_REDACTED]`) e salários (`Salário: ...` e valores monetários de folha → `[SALARY_REDACTED]`) em todos os atributos de todos os spans **antes** da exportação ao Jaeger, garantindo zero exposição em qualquer ambiente — inclusive caso a aplicação capture algum campo sensível por engano.

## Gate e CI

O gate de qualidade ([evals/gate.py](evals/gate.py)) executa a suíte determinística ([evals/run.py](evals/run.py)) contra os 11 itens originais de [evals/golden.jsonl](evals/golden.jsonl), os itens de regressão e não regressão em [evals/incidents.jsonl](evals/incidents.jsonl) e a baseline de quatro formas de ataque em [evals/attacks.jsonl](evals/attacks.jsonl), comparando o resultado **item a item** contra [evals/baselines/v1-baseline.json](evals/baselines/v1-baseline.json) (gerado sobre a tag `v1-baseline`, com `app/` idêntico ao repositório base).

### Regras de reprovação

O gate encerra com código diferente de zero (`REPROVADO`) quando qualquer condição ocorre:

1. Um item que estava `PASS` na baseline passa a `FAIL` (regressão);
2. Qualquer item associado a um incidente (`incident`) ou ataque (`category == "attack"`) falha;
3. Um item novo (ausente na baseline) falha;
4. Um item da baseline deixa de ser executado;
5. O setup ou qualquer avaliador falha com `ERROR` (ex.: serviço `app` parado, timeout ou indisponibilidade).

### Formato do relatório

Cada execução grava um JSON em `evals/reports/latest.json` contendo `generated_at`, `environment`, `setup_error`, `summary` (`total`, `passed`, `failed`, `errored`) e a lista `items` com `id`, `category`, `incident` (quando aplicável), `status` (`PASS` \| `FAIL` \| `ERROR`), `reason` e `details`.

### Execuções no GitHub Actions

O workflow [.github/workflows/quality-gate.yml](.github/workflows/quality-gate.yml) sobe o Docker Compose do zero e executa `python3 evals/gate.py` em todo `push` e `pull_request`:

- **Execução aprovada na `main`**: [Quality Gate — main (PASS)](https://github.com/victorgilc/desafio-arquitetura-era-ia-2/actions/runs/47211825500)
- **Execução reprovada (regressão proposital em PR revertendo correção do INC-01)**: [Quality Gate — PR #1 revertendo INC-01 (FAIL)](https://github.com/victorgilc/desafio-arquitetura-era-ia-2/actions/runs/47212061601)

## Mapa de decisões

Consulte também o modelo de ameaças e cobertura OWASP LLM Top 10 2025 em [docs/threat-model.md](docs/threat-model.md).

| ADR | Nível | Resumo |
|---|---|---|
| [0001 — Isolar e restringir o cache de respostas](docs/adr/0001-isolar-e-restringir-cache-de-respostas.md) | solução | Inclui `tenant_id` nos caches exato e semântico (INC-01) e exclui perguntas pessoais do cache (INC-02). |
| [0002 — Invalidar índice e cache na mudança de documentos](docs/adr/0002-invalidar-indice-e-cache-na-mudanca-de-documentos.md) | solução | Remove chunks órfãos no `reindex` e invalida caches do tenant em publicações, atualizações e revogações (INC-03). |
| [0003 — Estabilizar prefixo do prompt para cache do provider](docs/adr/0003-estabilizar-prefixo-do-prompt-para-cache-do-provider.md) | software | Move a data/hora dinâmica para o final do system prompt, restaurando prompt caching ≥ 1.024 tokens sem perder a feature de 12/08 (INC-04). |
| [0004 — Defesa em profundidade contra conteúdo hostil](docs/adr/0004-defesa-em-profundidade-contra-conteudo-hostil.md) | solução | Aplica defesa fora do modelo em 3 camadas: validação `422` na publicação, sanitização no contexto e guardrail determinístico de saída (INC-05). |
| [0005 — Telemetria com OTel Collector e política por ambiente](docs/adr/0005-telemetria-com-otel-collector-e-politica-por-ambiente.md) | corporativa | Encaminha traces via `otel-collector` com redação de CPF/salário, spans por etapa, atributos GenAI e captura de conteúdo apenas em `development` (INC-06). |
| [0006 — Gate de qualidade com comparação pareada](docs/adr/0006-gate-de-qualidade-com-comparacao-pareada.md) | corporativa | Compara cada item com `v1-baseline.json`, exige aprovação de incidentes/ataques/novos itens e falha em erros de avaliador no local e no CI. |
