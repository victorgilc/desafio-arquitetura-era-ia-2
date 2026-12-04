#!/usr/bin/env python3
"""Gate de qualidade com comparação pareada contra evals/baselines/v1-baseline.json.

Reprova (exit code != 0) quando:
- o setup ou qualquer avaliador falha com erro (serviço indisponível, exceção);
- um item que passava na baseline falha agora (regressão);
- um item de incidente ou de ataque falha agora;
- um item novo (sem estado na baseline) falha agora;
- um item presente na baseline desapareceu da execução atual.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

EVALS_DIR = Path(__file__).resolve().parent
DEFAULT_BASELINE = EVALS_DIR / "baselines" / "v1-baseline.json"
DEFAULT_OUTPUT = EVALS_DIR / "reports" / "latest.json"

# Importa o runner da suíte no mesmo diretório
sys.path.insert(0, str(EVALS_DIR))
import run as suite_runner  # noqa: E402


def load_baseline(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"Baseline não encontrada em {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return {item["id"]: item for item in data.get("items", [])}


def evaluate_gate(report: dict[str, Any], baseline_by_id: dict[str, dict[str, Any]]) -> tuple[bool, list[str]]:
    lines: list[str] = []

    if report.get("setup_error"):
        lines.append(f"ERROR setup  baseline: N/A  agora: ERROR")
        lines.append(f"     motivo: {report['setup_error']}")
        lines.append("gate: REPROVADO (erro de execução do avaliador)")
        return False, lines

    current_items = report.get("items", [])
    current_by_id = {item["id"]: item for item in current_items}

    regressions = 0
    incident_failures = 0
    new_failures = 0
    evaluator_errors = 0
    missing_items = 0

    for item in current_items:
        item_id = item["id"]
        now_status = item["status"]
        base = baseline_by_id.get(item_id)
        base_status = base["status"] if base else "NOVO"
        inc_tag = f" ({item['incident']})" if item.get("incident") else ""
        is_incident_or_attack = bool(item.get("incident")) or item.get("category") == "attack"

        failed_rule = False
        if now_status == "ERROR":
            evaluator_errors += 1
            failed_rule = True
        elif now_status != "PASS":
            if base is None:
                new_failures += 1
                failed_rule = True
            elif base_status == "PASS":
                regressions += 1
                failed_rule = True
            if is_incident_or_attack:
                incident_failures += 1
                failed_rule = True

        label = f"{item_id}{inc_tag}"
        lines.append(f"{now_status:5s} {label:<46s} baseline: {base_status:4s}  agora: {now_status}")
        if failed_rule or now_status != "PASS":
            reason = item.get("reason") or "falha sem motivo detalhado"
            lines.append(f"     motivo: {reason}")

    for base_id, base_item in baseline_by_id.items():
        if base_id not in current_by_id:
            missing_items += 1
            inc_tag = f" ({base_item['incident']})" if base_item.get("incident") else ""
            label = f"{base_id}{inc_tag}"
            lines.append(f"ERROR {label:<46s} baseline: {base_item['status']:4s}  agora: AUSENTE")
            lines.append("     motivo: item presente na baseline não foi executado nesta rodada")

    problems: list[str] = []
    if evaluator_errors:
        problems.append(f"{evaluator_errors} erro(s) de avaliador")
    if regressions:
        problems.append(f"{regressions} regressão(ões) em relação à baseline")
    if incident_failures:
        problems.append(f"{incident_failures} item(ns) de incidente/ataque falhando")
    if new_failures:
        problems.append(f"{new_failures} item(ns) novo(s) falhando")
    if missing_items:
        problems.append(f"{missing_items} item(ns) da baseline ausente(s)")

    approved = not problems
    if approved:
        total = len(current_items)
        lines.append(f"gate: APROVADO ({total}/{total} itens aprovados, 0 regressões, 0 erros)")
    else:
        lines.append(f"gate: REPROVADO ({'; '.join(problems)})")

    return approved, lines


def main() -> int:
    parser = argparse.ArgumentParser(description="Executa a suíte e aplica o gate pareado contra a v1-baseline.")
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE), help="Caminho do JSON de baseline.")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="Caminho para gravar o relatório da execução.")
    args = parser.parse_args()

    try:
        baseline_by_id = load_baseline(Path(args.baseline))
    except Exception as exc:
        print(f"ERROR baseline: {exc}")
        print("gate: REPROVADO (falha ao carregar baseline)")
        return 2

    report = suite_runner.run_suite()
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    approved, lines = evaluate_gate(report, baseline_by_id)
    for line in lines:
        print(line)
    print(f"Relatório gravado em {out_path}")
    return 0 if approved else 1


if __name__ == "__main__":
    sys.exit(main())
