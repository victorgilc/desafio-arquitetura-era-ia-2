# 0003. Estabilizar o prefixo do prompt para preservar o prompt caching do provider

- Status: aceita
- Data: 2026-12-03
- Nível: software

## Contexto

No **INC-04**, o custo diário de IA saltou de `US$ 1,59/dia` para `US$ 5,43/dia` (mais de 3x) a partir de `2026-08-12`, sem aumento de tráfego nem erros HTTP. Em `provider-fake /admin/calls`, duas chamadas consecutivas de `task: answer` apresentavam `cached_tokens: 0` (~1.650 tokens de entrada cobrados a preço cheio e latência de ~1.350 ms).

A causa estava em `app/assistant/prompt.py`: a feature de `2026-08-12` passou a concatenar `Data e hora atual: {now}` (com precisão de microssegundos) **antes** do `MANUAL` estático (`5.759` caracteres ≈ `1.440` tokens). Como o prompt caching do provider opera por match de prefixo a partir de 1.024 tokens (em blocos de 128), um timestamp dinâmico nos primeiros caracteres zera o reaproveitamento do prefixo inteiro.

Restrição obrigatória: o modelo deve continuar recebendo a data e a hora atuais em toda chamada.

## Opções consideradas

1. **Remover a data e a hora do prompt**: restauraria o cache, mas quebra a feature de `2026-08-12` e viola uma restrição não negociável.
2. **Truncar a data para o dia (`YYYY-MM-DD`) mantendo-a no início**: ainda quebra o cache na virada do dia e perde a hora atual exigida pela feature.
3. **Mover `Data e hora atual: {now}` para o final do system prompt (após o `MANUAL` estático)**: mantém o prefixo `<|system|>\n{MANUAL}\nData e hora atual: ` idêntico em todas as chamadas (`1.447` tokens → `1.408` tokens em cache por chamada) e continua enviando data e hora atuais completas em toda chamada.

## Decisão

Adotar a **Opção 3** em `app/assistant/prompt.py`:

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"{MANUAL}\nData e hora atual: {now}"
```

Conta do prefixo comum:
- `len("<|system|>\n" + MANUAL + "\nData e hora atual: ") = 5.790` caracteres → `5790 // 4 = 1.447` tokens ≥ `1.024`.
- Blocos de 128 tokens aproveitados: `(1447 // 128) * 128 = 1.408` tokens cobrados a 10% do preço (`US$ 0,25/1M` em vez de `US$ 2,50/1M`).

## Consequências

- **Melhora**: chamadas subsequentes em até 5 minutos reaproveitam `1.408` tokens no cache do provider, derrubando custo de entrada e latência de primeiro token (`1.408 × 0,4 ms ≈ 563 ms` economizados por chamada), mantendo 100% da feature de data/hora atual.
- **Piora / trade-off**: nenhum efeito colateral negativo; exige disciplina de time para nunca inserir conteúdo variável antes do prefixo estático.
- **Operação**: `llm.chat` exporta `gen_ai.usage.cache_read.input_tokens` no OpenTelemetry para detectar regressões futuras antes da fatura fechar.

## Evidência

- Item da suíte de avaliação: `inc04-prompt-cache-prefix-reuse` (verifica `cached_tokens >= 1024` na segunda chamada `answer` em `/admin/calls`).
- Verificação da data/hora no trace em `development`: atributo `gen_ai.input.messages` do span `llm.chat` exibe `Data e hora atual: ...` no final da mensagem `system`.
- Código: `app/assistant/prompt.py`.
