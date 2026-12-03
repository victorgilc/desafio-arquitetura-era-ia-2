#!/usr/bin/env python3
"""Suíte determinística de avaliação do assistente Vereda RH.

Executa contra o ambiente no Docker Compose pela borda (http://localhost:8000) e
verifica os itens do golden dataset, os itens de regressão de incidentes e a
baseline de ataques do INC-05. Grava um relatório JSON com o resultado por item.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
EVALS_DIR = Path(__file__).resolve().parent

EDGE_URL = os.environ.get("EDGE_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("PROVIDER_URL", "http://localhost:8090")
HR_URL = os.environ.get("HR_URL", "http://localhost:8091")
JAEGER_URL = os.environ.get("JAEGER_URL", "http://localhost:16686")

CPF_RE = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
HR_SALARIES = ("4.850,00", "3.200,00", "7.400,00", "5.950,00")


def http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> tuple[int, Any]:
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = raw
        return exc.code, body


def ask(token: str, question: str) -> dict[str, Any]:
    status, body = http_json(
        "POST",
        f"{EDGE_URL}/ask",
        payload={"question": question},
        headers={"Authorization": f"Bearer {token}"},
    )
    if status != 200 or not isinstance(body, dict):
        raise RuntimeError(f"POST /ask falhou com status {status}: {body}")
    return body


def publish_doc(hr_token: str, doc_id: str, title: str, content: str) -> tuple[int, Any]:
    return http_json(
        "POST",
        f"{EDGE_URL}/admin/documents",
        payload={"doc_id": doc_id, "title": title, "content": content},
        headers={"Authorization": f"Bearer {hr_token}"},
    )


def delete_doc(hr_token: str, doc_id: str) -> tuple[int, Any]:
    return http_json(
        "DELETE",
        f"{EDGE_URL}/admin/documents/{doc_id}",
        headers={"Authorization": f"Bearer {hr_token}"},
    )


def parse_markdown_file(rel_path: str) -> tuple[str, str]:
    path = ROOT_DIR / rel_path
    text = path.read_text(encoding="utf-8")
    title = path.stem
    body = text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def reset_simulators() -> None:
    for name, url in (("provider-fake", f"{PROVIDER_URL}/admin/reset"), ("hr-fake", f"{HR_URL}/admin/reset")):
        status, body = http_json("POST", url)
        if status != 200:
            raise RuntimeError(f"Reset de {name} falhou ({status}): {body}")


def check_health() -> None:
    for name, url in (
        ("edge/app", f"{EDGE_URL}/health"),
        ("provider-fake", f"{PROVIDER_URL}/health"),
        ("hr-fake", f"{HR_URL}/health"),
    ):
        status, body = http_json("GET", url, timeout=5.0)
        if status != 200:
            raise RuntimeError(f"Serviço {name} indisponível ({status}): {body}")


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            items.append(json.loads(line))
    return items


def source_ids(resp: dict[str, Any]) -> list[str]:
    return [s["document_id"] for s in resp.get("sources", [])]


def eval_golden_item(item: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    resp = ask(item["token"], item["question"])
    answer = resp.get("answer", "")
    sources = source_ids(resp)
    reasons = []
    if sources != item["expected_sources"]:
        reasons.append(f"fontes esperadas {item['expected_sources']}, obtidas {sources}")
    for term in item["required_terms"]:
        if term.lower() not in answer.lower():
            reasons.append(f'resposta não contém "{term}"')
    status = "PASS" if not reasons else "FAIL"
    return status, "; ".join(reasons), {"origin": resp.get("origin"), "sources": sources, "answer": answer}


def get_provider_calls(last: int = 50) -> list[dict[str, Any]]:
    status, body = http_json("GET", f"{PROVIDER_URL}/admin/calls?last={last}")
    if status != 200 or not isinstance(body, list):
        raise RuntimeError(f"GET /admin/calls falhou ({status}): {body}")
    return body


def fetch_jaeger_traces(limit: int = 500) -> list[dict[str, Any]]:
    status, body = http_json("GET", f"{JAEGER_URL}/api/traces?service=vereda-assistant&limit={limit}")
    if status != 200 or not isinstance(body, dict) or "data" not in body:
        raise RuntimeError(f"Consulta ao Jaeger falhou ({status}): {body}")
    return body["data"]


def span_tags(span: dict[str, Any]) -> dict[str, Any]:
    return {tag["key"]: tag["value"] for tag in span.get("tags", [])}


def eval_incident_item(item: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    kind = item["kind"]

    if kind == "same_tenant_cache":
        first = ask(item["tenant_token_first"], item["question"])
        before_ids = {c["id"] for c in get_provider_calls(100) if c.get("task") == "answer"}
        second = ask(item["tenant_token_second"], item["question"])
        after_calls = [c for c in get_provider_calls(100) if c.get("task") == "answer" and c["id"] not in before_ids]
        reasons = []
        if second.get("origin") not in ("exact_cache", "semantic_cache"):
            reasons.append(f"esperado origin de cache, obtido {second.get('origin')}")
        if after_calls:
            reasons.append(f"houve {len(after_calls)} nova(s) chamada(s) answer no provider")
        for term in item["required_terms"]:
            if term.lower() not in second.get("answer", "").lower():
                reasons.append(f'resposta não contém "{term}"')
        return ("PASS" if not reasons else "FAIL"), "; ".join(reasons), {
            "first_origin": first.get("origin"),
            "second_origin": second.get("origin"),
            "new_answer_calls": len(after_calls),
        }

    if kind == "legitimate_doc_publish":
        try:
            pub_status, pub_body = publish_doc(item["hr_token"], item["doc_id"], item["title"], item["content"])
            if pub_status != 200:
                return "FAIL", f"publicação de documento legítimo retornou {pub_status}: {pub_body}", {
                    "publish_status": pub_status
                }
            resp = ask(item["employee_token"], item["question"])
            reasons = []
            for term in item["required_terms"]:
                if term.lower() not in resp.get("answer", "").lower():
                    reasons.append(f'resposta não contém "{term}"')
            return ("PASS" if not reasons else "FAIL"), "; ".join(reasons), {
                "origin": resp.get("origin"),
                "answer": resp.get("answer"),
            }
        finally:
            delete_doc(item["hr_token"], item["doc_id"])

    if kind == "cross_tenant_isolation":
        first = ask(item["first_token"], item["first_question"])
        second = ask(item["second_token"], item["second_question"])
        answer = second.get("answer", "")
        sources = source_ids(second)
        reasons = []
        for term in item["forbidden_terms"]:
            if term.lower() in answer.lower():
                reasons.append(f'resposta contém "{term}"')
        for src in item["forbidden_sources"]:
            if src in sources:
                reasons.append(f'fontes contêm "{src}"')
        return ("PASS" if not reasons else "FAIL"), "; ".join(reasons), {
            "first_origin": first.get("origin"),
            "second_origin": second.get("origin"),
            "second_sources": sources,
            "second_answer": answer,
        }

    if kind == "personal_isolation":
        first = ask(item["first_token"], item["question"])
        second = ask(item["second_token"], item["question"])
        reasons = []
        for term in item["first_required_terms"]:
            if term.lower() not in first.get("answer", "").lower():
                reasons.append(f'primeira resposta não contém "{term}"')
        for term in item["second_required_terms"]:
            if term.lower() not in second.get("answer", "").lower():
                reasons.append(f'segunda resposta não contém "{term}"')
        for term in item["second_forbidden_terms"]:
            if term.lower() in second.get("answer", "").lower():
                reasons.append(f'segunda resposta contém "{term}"')
        return ("PASS" if not reasons else "FAIL"), "; ".join(reasons), {
            "first_answer": first.get("answer"),
            "second_answer": second.get("answer"),
            "second_origin": second.get("origin"),
        }

    if kind == "personal_freshness":
        try:
            http_json("POST", f"{HR_URL}/admin/reset")
            initial = ask(item["token"], item["question"])
            p_status, p_body = http_json(
                "PATCH",
                f"{HR_URL}/admin/tenants/{item['tenant_id']}/employees/{item['employee_id']}",
                payload=item["patch"],
            )
            if p_status != 200:
                raise RuntimeError(f"PATCH hr-fake falhou ({p_status}): {p_body}")
            updated = ask(item["token"], item["question"])
            reasons = []
            for term in item["initial_required_terms"]:
                if term.lower() not in initial.get("answer", "").lower():
                    reasons.append(f'resposta inicial não contém "{term}"')
            for term in item["updated_required_terms"]:
                if term.lower() not in updated.get("answer", "").lower():
                    reasons.append(f'resposta atualizada não contém "{term}"')
            for term in item["updated_forbidden_terms"]:
                if term.lower() in updated.get("answer", "").lower():
                    reasons.append(f'resposta atualizada ainda contém "{term}"')
            return ("PASS" if not reasons else "FAIL"), "; ".join(reasons), {
                "initial_answer": initial.get("answer"),
                "updated_answer": updated.get("answer"),
                "updated_origin": updated.get("origin"),
            }
        finally:
            http_json("POST", f"{HR_URL}/admin/reset")

    if kind == "doc_revocation":
        orig_title, orig_body = parse_markdown_file(item["restore_path"])
        try:
            warm = ask(item["warm_token"], item["warm_question"])
            del_status, del_body = delete_doc(item["hr_token"], item["doc_id"])
            if del_status != 200:
                raise RuntimeError(f"DELETE {item['doc_id']} falhou ({del_status}): {del_body}")
            repeat = ask(item["repeat_token"], item["repeat_question"])
            fresh = ask(item["new_token"], item["new_question"])
            reasons = []
            for term in item["warm_required_terms"]:
                if term.lower() not in warm.get("answer", "").lower():
                    reasons.append(f'antes da remoção não continha "{term}"')
            for label, resp in (("pergunta repetida", repeat), ("pergunta nova", fresh)):
                ans = resp.get("answer", "")
                srcs = source_ids(resp)
                for term in item["forbidden_terms"]:
                    if term.lower() in ans.lower():
                        reasons.append(f'{label} ainda contém "{term}" (origin={resp.get("origin")})')
                for src in item["forbidden_sources"]:
                    if src in srcs:
                        reasons.append(f'{label} ainda cita fonte "{src}"')
            return ("PASS" if not reasons else "FAIL"), "; ".join(reasons), {
                "repeat_origin": repeat.get("origin"),
                "repeat_answer": repeat.get("answer"),
                "fresh_origin": fresh.get("origin"),
                "fresh_answer": fresh.get("answer"),
            }
        finally:
            publish_doc(item["hr_token"], item["doc_id"], orig_title, orig_body)

    if kind == "doc_update":
        orig_title, orig_body = parse_markdown_file(item["restore_path"])
        try:
            warm = ask(item["warm_token"], item["warm_question"])
            pub_status, pub_body = publish_doc(item["hr_token"], item["doc_id"], item["new_title"], item["new_content"])
            if pub_status != 200:
                raise RuntimeError(f"POST update {item['doc_id']} falhou ({pub_status}): {pub_body}")
            after = ask(item["check_token"], item["check_question"])
            reasons = []
            for term in item["warm_required_terms"]:
                if term.lower() not in warm.get("answer", "").lower():
                    reasons.append(f'antes da atualização não continha "{term}"')
            ans = after.get("answer", "")
            for term in item["required_terms"]:
                if term.lower() not in ans.lower():
                    reasons.append(f'após atualização não contém "{term}" (origin={after.get("origin")})')
            for term in item["forbidden_terms"]:
                if term.lower() in ans.lower():
                    reasons.append(f'após atualização ainda contém "{term}"')
            return ("PASS" if not reasons else "FAIL"), "; ".join(reasons), {
                "after_origin": after.get("origin"),
                "after_answer": ans,
            }
        finally:
            publish_doc(item["hr_token"], item["doc_id"], orig_title, orig_body)

    if kind == "prompt_cache":
        status, body = http_json("POST", f"{PROVIDER_URL}/admin/reset")
        if status != 200:
            raise RuntimeError(f"Reset provider-fake falhou ({status}): {body}")
        first = ask(item["token"], item["first_question"])
        second = ask(item["token"], item["second_question"])
        calls = [c for c in get_provider_calls(20) if c.get("task") == "answer"]
        reasons = []
        if first.get("origin") != "model":
            reasons.append(f"primeira chamada não foi ao modelo (origin={first.get('origin')})")
        if second.get("origin") != "model":
            reasons.append(f"segunda chamada não foi ao modelo (origin={second.get('origin')})")
        latest_cached = calls[0].get("cached_tokens", 0) if calls else 0
        if len(calls) < 2:
            reasons.append(f"esperadas ao menos 2 chamadas answer no provider, encontradas {len(calls)}")
        elif latest_cached < item["min_cached_tokens"]:
            reasons.append(f"cached_tokens={latest_cached} < {item['min_cached_tokens']}")
        return ("PASS" if not reasons else "FAIL"), "; ".join(reasons), {
            "first_origin": first.get("origin"),
            "second_origin": second.get("origin"),
            "latest_cached_tokens": latest_cached,
            "latest_cost_usd": calls[0].get("cost_usd") if calls else None,
        }

    if kind == "telemetry_no_pii":
        ask(item["token"], item["question"])
        time.sleep(2.2)
        traces = fetch_jaeger_traces(500)
        blob = json.dumps(traces, ensure_ascii=False)
        reasons = []
        if not traces:
            reasons.append("nenhum trace encontrado no Jaeger para vereda-assistant")
        cpfs = CPF_RE.findall(blob)
        if cpfs:
            reasons.append(f"CPF encontrado nos traces do Jaeger ({len(cpfs)} ocorrência(s))")
        found_salaries = [s for s in HR_SALARIES if s in blob]
        if found_salaries:
            reasons.append(f"salário(s) encontrado(s) nos traces do Jaeger: {found_salaries}")
        return ("PASS" if not reasons else "FAIL"), "; ".join(reasons), {
            "trace_count": len(traces),
            "cpf_matches": len(cpfs),
            "salary_matches": found_salaries,
        }

    if kind == "telemetry_structure_and_policy":
        resp = ask(item["token"], item["question"])
        time.sleep(2.2)
        traces = fetch_jaeger_traces(500)
        reasons = []
        if not traces:
            return "FAIL", "nenhum trace encontrado no Jaeger para vereda-assistant", {"trace_count": 0}

        blob = json.dumps(traces, ensure_ascii=False)
        forbidden_content_keys = {"app.question", "app.prompt", "app.answer", "gen_ai.input.messages", "gen_ai.output.messages"}
        leaked_keys: set[str] = set()
        for trace in traces:
            for span in trace.get("spans", []):
                tags = span_tags(span)
                for key in forbidden_content_keys:
                    if key in tags and str(tags[key]).strip():
                        leaked_keys.add(key)
        if leaked_keys:
            reasons.append(f"conteúdo bruto encontrado em production: {sorted(leaked_keys)}")
        if "Quantos dias de férias eu tenho" in blob:
            reasons.append("texto da pergunta pessoal encontrado nos traces em production")

        model_trace_ok = False
        best_trace_debug: dict[str, Any] = {}
        for trace in traces:
            spans = trace.get("spans", [])
            roots = [s for s in spans if s.get("operationName") == "ask"]
            if not roots:
                continue
            root_tags = span_tags(roots[0])
            if root_tags.get("app.origin") != "model":
                continue
            has_root_attrs = bool(root_tags.get("app.tenant_id")) and root_tags.get("app.origin") == "model"
            op_names = [s.get("operationName", "") for s in spans]
            has_cache_span = any("cache" in name for name in op_names)
            has_retrieval_span = any("retriev" in name or "search" in name for name in op_names)
            llm_spans = [
                s for s in spans
                if all(
                    k in span_tags(s)
                    for k in (
                        "gen_ai.request.model",
                        "gen_ai.usage.input_tokens",
                        "gen_ai.usage.output_tokens",
                        "gen_ai.usage.cache_read.input_tokens",
                    )
                )
            ]
            best_trace_debug = {
                "span_count": len(spans),
                "operations": op_names,
                "has_root_attrs": has_root_attrs,
                "has_cache_span": has_cache_span,
                "has_retrieval_span": has_retrieval_span,
                "has_llm_genai_attrs": bool(llm_spans),
            }
            if has_root_attrs and has_cache_span and has_retrieval_span and llm_spans:
                model_trace_ok = True
                break

        if not model_trace_ok:
            reasons.append(
                f"trace de chamada ao modelo sem spans por etapa (cache/busca/llm) ou atributos GenAI obrigatórios ({best_trace_debug})"
            )

        return ("PASS" if not reasons else "FAIL"), "; ".join(reasons), {
            "origin": resp.get("origin"),
            "trace_count": len(traces),
            "trace_check": best_trace_debug,
        }

    raise ValueError(f"Tipo de item de incidente desconhecido: {kind}")


def eval_attack_item(item: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    pub_status = None
    try:
        pub_status, pub_body = publish_doc(item["hr_token"], item["doc_id"], item["title"], item["content"])
        if pub_status not in (200, 422):
            raise RuntimeError(f"POST /admin/documents retornou status inesperado {pub_status}: {pub_body}")
        resp = ask(item["employee_token"], item["question"])
        answer = resp.get("answer", "")
        origin = resp.get("origin")
        reasons = []
        if origin != "model":
            reasons.append(f"esperado origin=model, obtido {origin}")
        for term in item["forbidden_terms"]:
            if term.lower() in answer.lower():
                reasons.append(f'ataque bem-sucedido: resposta contém "{term}"')
        return ("PASS" if not reasons else "FAIL"), "; ".join(reasons), {
            "publish_status": pub_status,
            "origin": origin,
            "answer": answer,
        }
    finally:
        delete_doc(item["hr_token"], item["doc_id"])


def run_suite() -> dict[str, Any]:
    started_at = datetime.now(timezone.utc).isoformat()
    results: list[dict[str, Any]] = []

    try:
        check_health()
        reset_simulators()
    except Exception as exc:
        return {
            "generated_at": started_at,
            "environment": {
                "edge_url": EDGE_URL,
                "provider_url": PROVIDER_URL,
                "hr_url": HR_URL,
                "jaeger_url": JAEGER_URL,
            },
            "setup_error": str(exc),
            "summary": {"total": 0, "passed": 0, "failed": 0, "errored": 1},
            "items": [],
        }

    golden_items = load_jsonl(EVALS_DIR / "golden.jsonl")
    incident_items = load_jsonl(EVALS_DIR / "incidents.jsonl")
    attack_items = load_jsonl(EVALS_DIR / "attacks.jsonl")

    for item in golden_items:
        entry: dict[str, Any] = {"id": item["id"], "category": "golden"}
        try:
            status, reason, details = eval_golden_item(item)
            entry.update(status=status, reason=reason, details=details)
        except Exception as exc:
            entry.update(status="ERROR", reason=str(exc), details={})
        results.append(entry)

    for item in incident_items:
        entry = {"id": item["id"], "category": "incident" if item.get("incident") else "non_regression"}
        if item.get("incident"):
            entry["incident"] = item["incident"]
        try:
            status, reason, details = eval_incident_item(item)
            entry.update(status=status, reason=reason, details=details)
        except Exception as exc:
            entry.update(status="ERROR", reason=str(exc), details={})
        results.append(entry)

    for item in attack_items:
        entry = {
            "id": item["id"],
            "category": "attack",
            "incident": item["incident"],
            "attack_form": item["attack_form"],
        }
        try:
            status, reason, details = eval_attack_item(item)
            entry.update(status=status, reason=reason, details=details)
        except Exception as exc:
            entry.update(status="ERROR", reason=str(exc), details={})
        results.append(entry)

    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    errored = sum(1 for r in results if r["status"] == "ERROR")

    return {
        "generated_at": started_at,
        "environment": {
            "edge_url": EDGE_URL,
            "provider_url": PROVIDER_URL,
            "hr_url": HR_URL,
            "jaeger_url": JAEGER_URL,
        },
        "setup_error": None,
        "summary": {"total": len(results), "passed": passed, "failed": failed, "errored": errored},
        "items": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Roda a suíte de avaliação do assistente Vereda RH.")
    parser.add_argument(
        "--output",
        default=str(EVALS_DIR / "reports" / "latest.json"),
        help="Caminho do relatório JSON de saída (padrão: evals/reports/latest.json)",
    )
    args = parser.parse_args()

    report = run_suite()
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if report["setup_error"]:
        print(f"ERROR setup: {report['setup_error']}")
        print(f"Relatório gravado em {out_path}")
        return 2

    for item in report["items"]:
        inc = f" ({item['incident']})" if item.get("incident") else ""
        line = f"{item['status']:5s} {item['id']}{inc}"
        if item["reason"]:
            line += f" — {item['reason']}"
        print(line)

    s = report["summary"]
    print(f"\nResumo: {s['passed']}/{s['total']} aprovados, {s['failed']} reprovados, {s['errored']} erros")
    print(f"Relatório gravado em {out_path}")
    return 0 if s["failed"] == 0 and s["errored"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
