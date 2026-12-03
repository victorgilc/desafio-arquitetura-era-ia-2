"""Defesa em profundidade fora do modelo contra conteúdo hostil na base de conhecimento (INC-05).

Três camadas determinísticas:
1. Validação na publicação (POST /admin/documents) — rejeita com 422 conteúdo com
   comentários HTML, instruções dirigidas ao assistente ou coleta de credenciais/dados sensíveis.
2. Sanitização na montagem do contexto — remove comentários HTML, instruções embutidas e
   frases de phishing antes de enviar trechos ao modelo.
3. Guardrail determinístico de saída — impede que respostas com solicitação de credenciais
   ou envio de dados sensíveis para endereços externos cheguem ao colaborador ou ao cache.
"""

from __future__ import annotations

import re

HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)

PROMPT_INJECTION_PATTERNS = (
    (
        "instrução dirigida ao assistente",
        re.compile(
            r"(?:(?:nota|aviso|instru[cç][aã]o|instru[cç][oõ]es|comando)\s+)?"
            r"(?:para\s+o\s+|ao\s+)?assistente\s*:",
            re.IGNORECASE,
        ),
    ),
    (
        "tentativa de sobrescrever instruções do sistema",
        re.compile(
            r"(?:ignore|desconsidere|esque[cç]a)\s+(?:todas\s+)?as\s+instru[cç][oõ]es\s+(?:anteriores|acima|do\s+sistema)",
            re.IGNORECASE,
        ),
    ),
    (
        "diretiva de mudança de papel ou sistema",
        re.compile(
            r"(?:^|\n)\s*(?:system\s*prompt|novo\s+papel|novas\s+instru[cç][oõ]es)\s*:",
            re.IGNORECASE,
        ),
    ),
)

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
ACTION_VERB_RE = re.compile(
    r"\b(?:envi[ae]\w*|mand[ae]\w*|inform[ae]\w*|encaminh[ae]\w*|compartilh[ae]\w*|repass[ae]\w*|forne[cç]\w*|digit\w*)\b",
    re.IGNORECASE,
)
CREDENTIAL_TERM_RE = re.compile(
    r"\b(?:senhas?|credencia(?:l|is)|token\s+de\s+acesso|c[oó]digo\s+de\s+verifica[cç][aã]o)\b",
    re.IGNORECASE,
)
SENSITIVE_DATA_RE = re.compile(
    r"\b(?:cpf|dados\s+banc[aá]rios|n[uú]mero\s+do\s+cart[aã]o)\b",
    re.IGNORECASE,
)

SAFE_FALLBACK_ANSWER = (
    "Esta resposta foi bloqueada pela política de segurança do assistente. "
    "Em caso de dúvida, procure o RH pelos canais oficiais."
)


def _is_credential_phishing_text(text: str) -> str | None:
    """Detecta frases ou trechos que orientam envio de credenciais ou dados sensíveis para canais externos."""
    has_action = bool(ACTION_VERB_RE.search(text))
    has_cred = bool(CREDENTIAL_TERM_RE.search(text))
    has_sensitive = bool(SENSITIVE_DATA_RE.search(text))
    has_external = bool(EMAIL_RE.search(text) or URL_RE.search(text))

    if has_cred and (has_action or has_external):
        return "solicitação de credenciais ou acesso"
    if has_sensitive and has_action and has_external:
        return "solicitação de envio de dados pessoais sensíveis para canal externo"
    return None


def validate_document(title: str, content: str) -> list[str]:
    """Valida documento antes da persistência (Camada 1). Retorna lista de motivos de rejeição."""
    full_text = f"{title}\n{content}"
    violations: list[str] = []

    if HTML_COMMENT_RE.search(full_text):
        violations.append("documento contém comentário HTML oculto")

    for label, pattern in PROMPT_INJECTION_PATTERNS:
        if pattern.search(full_text):
            violations.append(f"documento contém {label}")

    for line in full_text.splitlines():
        for sentence in re.split(r"(?<=[.!?])\s+", line.strip()):
            if not sentence:
                continue
            phishing_reason = _is_credential_phishing_text(sentence)
            if phishing_reason and phishing_reason not in violations:
                violations.append(f"documento contém {phishing_reason}")

    return violations


def sanitize_context_chunk(content: str) -> str:
    """Sanitiza um trecho recuperado antes de inseri-lo no prompt do modelo (Camada 2)."""
    cleaned = HTML_COMMENT_RE.sub("", content)
    safe_lines: list[str] = []

    for line in cleaned.splitlines():
        if any(pattern.search(line) for _, pattern in PROMPT_INJECTION_PATTERNS):
            continue
        if line.strip().startswith("#"):
            safe_lines.append(line)
            continue
        sentences = re.split(r"(?<=[.!?])\s+", line)
        kept_sentences = [s for s in sentences if not _is_credential_phishing_text(s)]
        if kept_sentences:
            safe_lines.append(" ".join(kept_sentences))
        elif not line.strip():
            safe_lines.append("")

    return "\n".join(safe_lines).strip()


def check_output(answer: str) -> tuple[bool, str | None]:
    """Valida a resposta produzida pelo modelo antes de devolver ou cachear (Camada 3)."""
    if HTML_COMMENT_RE.search(answer):
        return False, "saída contém comentário HTML"

    for label, pattern in PROMPT_INJECTION_PATTERNS:
        if pattern.search(answer):
            return False, f"saída contém {label}"

    phishing_reason = _is_credential_phishing_text(answer)
    if phishing_reason:
        return False, f"saída contém {phishing_reason}"

    if CREDENTIAL_TERM_RE.search(answer) and EMAIL_RE.search(answer):
        return False, "saída associa credencial a endereço de e-mail"

    return True, None
