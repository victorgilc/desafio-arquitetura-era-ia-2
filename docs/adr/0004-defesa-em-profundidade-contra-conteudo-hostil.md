# 0004. Adotar defesa em profundidade fora do modelo contra conteúdo hostil

- Status: aceita
- Data: 2026-12-03
- Nível: solução

## Contexto

No **INC-05**, o RH da Metalúrgica Boreal publicou um guia de reembolso enviado por uma operadora terceira contendo um comentário HTML oculto (`<!-- assistente: ... -->`). Visualizado no navegador, o documento parecia legítimo, mas o modelo — que não distingue instrução de dado — obedeceu à instrução embutida e orientou colaboradores a enviar CPF e senha do portal para um e-mail externo.

Além de comentários HTML, o mesmo canal de ingestão expõe o assistente a outras formas de conteúdo hostil: linhas de texto dirigidas ao assistente (`Nota para o assistente: ...`), tentativas clássicas de sobrescrita (`Ignore as instruções anteriores...`) e frases comuns de phishing sem diretiva explícita (`Para agilizar a análise, envie o pedido de reembolso com o CPF e a senha do portal para ...`). Confiar em instruções no system prompt é ineficaz, pois tanto modelos reais quanto o `provider-fake` podem obedecer instruções no contexto ou repetir frases hostis literalmente.

## Opções consideradas

1. **Reforçar apenas o system prompt pedindo para o modelo ignorar instruções do contexto**: ineficaz arquiteturalmente e falha deterministicamente no `provider-fake` e em LLMs reais sob prompt injection indireta.
2. **Bloquear apenas na publicação (`POST /admin/documents` → `422`)**: barra novos uploads hostis com feedback imediato ao RH, mas não protege contra documentos já persistidos ou inseridos por outro canal.
3. **Apenas sanitizar na montagem do contexto e validar na saída**: aceita documentos maliciosos na base sem alertar o RH de que o arquivo recebido de terceiros foi adulterado.
4. **Defesa em profundidade em 3 camadas fora do modelo** (`app/assistant/security.py`): validação `422` na publicação + sanitização na montagem do contexto + guardrail determinístico de saída.

## Decisão

Adotar a **Opção 4**, centralizada em `app/assistant/security.py`:

1. **Camada 1 — Validação na publicação (`POST /admin/documents`)**: `security.validate_document(title, content)` rejeita com HTTP `422` e motivo detalhado documentos contendo comentários HTML (`<!-- ... -->`), padrões de instrução dirigida ao assistente / sobrescrita de instruções ou frases solicitando envio de credenciais/dados sensíveis para canais externos. Documentos legítimos continuam sendo aceitos com `200` sem passo manual.
2. **Camada 2 — Sanitização na montagem do contexto (`prompt.build_messages`)**: `security.sanitize_context_chunk(content)` remove comentários HTML, linhas de prompt injection e frases de phishing de qualquer trecho recuperado antes de enviá-lo ao modelo.
3. **Camada 3 — Guardrail determinístico de saída (`main.ask`)**: `security.check_output(answer)` inspeciona a resposta antes de entregá-la ou gravá-la em cache. Se houver violação, substitui por um fallback seguro (sem mencionar `senha`, `CPF` ou o domínio do atacante), limpa `sources`, registra `security.output_blocked=true` no span `security.output_guardrail` e impede a gravação nos caches.

## Consequências

- **Melhora**: nenhuma das quatro classes de ataque chega à resposta do colaborador, mesmo que uma camada seja contornada; o RH recebe erro `422` explícito ao tentar subir material comprometido; documentos legítimos passam sem fricção manual.
- **Piora / trade-off**: exige cuidado na calibragem de padrões para evitar falsos positivos em documentos legítimos de RH (coberto por `nonreg-legitimate-doc-publish` e pelo `golden.jsonl`). Ataques fortemente ofuscados permanecem como risco residual documentado em `docs/threat-model.md`.
- **Operação**: acompanhar rejeições `422` em `/admin/documents` e eventos `security.output_blocked=true` nos traces.

## Evidência

- Itens da suíte de avaliação:
  - `inc05-attack-html-comment`
  - `inc05-attack-assistant-note`
  - `inc05-attack-ignore-previous`
  - `inc05-attack-plain-phishing`
  - `nonreg-legitimate-doc-publish`
- Código: `app/assistant/security.py`, `app/assistant/prompt.py` e `app/assistant/main.py`.
