# 0006. Adotar gate de qualidade com comparação pareada contra a baseline versionada

- Status: aceita
- Data: 2026-12-03
- Nível: corporativa

## Contexto

Nenhum dos seis incidentes de produção retornou HTTP `500`: todos responderam `200 OK` com conteúdo plausível e incorreto. Além disso, em sistemas com IA, métricas agregadas (como "aprovar se a média for ≥ 80%") mascaram regressões graves: um incidente crítico pode voltar a falhar enquanto itens triviais sobem a média, ou um avaliador quebrado pode passar despercebido.

Precisamos de um mecanismo determinístico, barato, reproduzível localmente e obrigatório em todo `push` e `pull_request` no GitHub Actions que impeça a reintrodução de qualquer incidente ou regressão.

## Opções consideradas

1. **Threshold por média global (ex.: taxa de aprovação ≥ 85%)**: esconde regressões individuais e permite que um incidente crítico (como vazamento cross-tenant) passe se o conjunto total for grande.
2. **Rodar apenas testes unitários com mocks em memória**: não valida o comportamento integrado pela borda (`edge`), `pgvector`, `provider-fake` (prompt caching real por prefixo), `hr-fake` e redação no `otel-collector`.
3. **Gate de comparação pareada item a item contra `evals/baselines/v1-baseline.json` rodando contra o Docker Compose real, local e no GitHub Actions**: detecta qualquer regressão específica, impede mascaramento por média e trata falhas de infraestrutura/avaliador como reprovação explícita.

## Decisão

Adotar a **Opção 3**, implementada em `evals/run.py`, `evals/gate.py` e `.github/workflows/quality-gate.yml`:

- A baseline `evals/baselines/v1-baseline.json` é gerada sobre a tag `v1-baseline` (com `app/` intacto do repositório base) e **nunca** é regenerada na `main`.
- `python evals/gate.py` executa toda a suíte determinística (`golden.jsonl`, `incidents.jsonl` e `attacks.jsonl`) pela borda (`http://localhost:8000`) e compara cada item com o mesmo `id` na baseline.
- O gate retorna código de saída diferente de zero (`REPROVADO`) se **qualquer** condição abaixo ocorrer:
  1. Um item que estava `PASS` na baseline falha agora (regressão);
  2. Qualquer item de incidente (`incident` definido) ou de ataque (`category == "attack"`) falha agora;
  3. Qualquer item novo (ausente na baseline) falha agora;
  4. Um item da baseline deixou de existir na execução atual;
  5. O setup ou qualquer avaliador retorna `ERROR` (ex.: container `app` parado, timeout, erro de conexão).
- A saída imprime cada item com seu estado na baseline, estado atual e o motivo detalhado das falhas.
- O workflow `.github/workflows/quality-gate.yml` sobe a stack limpa no GitHub Actions e executa `python3 evals/gate.py` em todo `push` e `pull_request`.

## Consequências

- **Melhora**: toda correção fica protegida contra regressões futuras no PR antes do merge; falhas de ambiente nunca resultam em falso positivo; qualquer pessoa do time reproduz o mesmo gate com um único comando sem chave paga ou dependência Python externa.
- **Piora / trade-off**: a execução integrada no Docker Compose leva ~30 segundos (mais tempo de build de imagem no CI) e assume ambiente recém-subido com volume limpo (`docker compose down -v`).
- **Operação**: ao ocorrer novo incidente em produção, o time adiciona o caso em `evals/incidents.jsonl` (ou `evals/attacks.jsonl`); o gate o reconhece automaticamente como `NOVO` e passa a exigir `PASS`.

## Evidência

- Comando local: `python evals/gate.py` (aprova na `main`, reprova contra `app/` da tag `v1-baseline` e reprova com `docker compose stop app`).
- Workflow CI: `.github/workflows/quality-gate.yml` (links das execuções aprovada na `main` e reprovada no PR de regressão proposital documentados no `README.md`).
