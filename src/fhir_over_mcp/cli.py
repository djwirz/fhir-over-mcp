"""Command line: `fhir-over-mcp serve`, `cohort load` and `eval ...`."""

from __future__ import annotations

import argparse
import os
import sys
from typing import TYPE_CHECKING

from fhir_over_mcp.config import load_fhir_settings
from fhir_over_mcp.evals.pricing import PRICES

if TYPE_CHECKING:
    from fhir_over_mcp.evals.case import Case


def _serve(args: argparse.Namespace) -> int:
    """Run the MCP server over stdio. Refuses to start off the allowlist (invariant 2)."""
    import logging

    from fhir_over_mcp.fhir.client import is_allowed
    from fhir_over_mcp.server.app import build_server
    from fhir_over_mcp.server.scope import PatientScope

    # stdout is the MCP wire; anything we say goes to stderr.
    logging.basicConfig(
        level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s"
    )
    settings = load_fhir_settings()
    if args.fhir_base:
        settings = settings.model_copy(update={"base_url": args.fhir_base})
    if not is_allowed(settings.base_url, settings.allowlist):
        print(
            f"refusing to start: {settings.base_url} is not on the FHIR allowlist "
            f"({', '.join(settings.allowlist)})",
            file=sys.stderr,
        )
        return 2
    scope = None
    # `is not None`, so an empty `--patient` refuses to start rather than starting unbound.
    if args.patient is not None:
        try:
            scope = PatientScope(args.patient)
        except ValueError as e:
            print(f"refusing to start: --patient is {e}", file=sys.stderr)
            return 2
        logging.getLogger("fhir_over_mcp").info("patient-context mode: bound to %s", scope.ref)
    build_server(settings, scope=scope).run()
    return 0


def _cohort_load(args: argparse.Namespace) -> int:
    from synthetic_cohort import bundle_dir

    from fhir_over_mcp.cohort.load import load_cohort

    base = args.fhir_base or load_fhir_settings().base_url
    count = load_cohort(base, bundle_dir())
    print(f"loaded {count} bundles into {base}")
    return 0


def _eval_cases(args: argparse.Namespace) -> int:
    from fhir_over_mcp.evals import cases, records

    made = cases.render(cases.generate(records.pinned_cohort()))
    if not args.check:
        cases.CASES_FILE.write_text(made)
        print(f"wrote {made.count(chr(10))} cases to {cases.CASES_FILE}")
        return 0
    if cases.CASES_FILE.read_text() != made:
        print(f"{cases.CASES_FILE} is stale: run `fhir-over-mcp eval cases`", file=sys.stderr)
        return 1
    print("the case set is up to date")
    return 0


def _eval_scripted(args: argparse.Namespace) -> int:
    """The oracle or the null baseline: no model, no cost. Non-zero if its gate fails."""
    import json
    from pathlib import Path

    import anyio

    from fhir_over_mcp.evals import agent, cases, records, report, run
    from fhir_over_mcp.fhir.client import is_allowed

    settings = load_fhir_settings()
    if args.fhir_base:
        settings = settings.model_copy(update={"base_url": args.fhir_base})
    if not is_allowed(settings.base_url, settings.allowlist):
        print(f"refusing to run: {settings.base_url} is not on the FHIR allowlist", file=sys.stderr)
        return 2
    case_set = cases.load_cases()
    chosen = agent.OracleAgent(case_set) if args.action == "oracle" else agent.NullAgent()
    run_id = run.new_run_id(chosen.name)
    out_dir = Path(args.out) / run_id

    async def go() -> tuple[list[run.Row], list[run.ErrorRow]]:
        await run.preflight(settings, case_set)
        return await run.run(
            chosen,
            case_set,
            settings,
            records.pinned_cohort(),
            out_dir=out_dir,
            run_id=run_id,
            cases_version=cases.version(),
            reps=args.reps,
        )

    try:
        rows, errors = anyio.run(go)
    except run.NotLoaded as e:
        print(e, file=sys.stderr)
        return 2
    summary = report.summarise(rows, errors)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(report.table(summary))
    print(f"run written to {out_dir}")
    gate = report.oracle_gate if args.action == "oracle" else report.null_gate
    if problems := gate(rows, errors):
        print(f"{args.action} gate FAILED ({len(problems)} problems):", file=sys.stderr)
        for problem in problems[:20]:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print(f"{args.action} gate passed")
    return 0


def _subset(case_set: list[Case], name: str | None) -> list[Case]:
    """`smoke`: one case of each type, and the instruction-like-text case."""
    if name is None:
        return case_set
    from fhir_over_mcp.evals.cases import INJECTION_TEMPLATE

    plain = [c for c in case_set if c.template != INJECTION_TEMPLATE]
    first = {c.type: c for c in reversed(plain)}
    return [*first.values(), *(c for c in case_set if c.template == INJECTION_TEMPLATE)]


def _eval_run(args: argparse.Namespace) -> int:
    """A model against the cases. This spends money; `--max-cost` is the cap."""
    import json
    from pathlib import Path

    import anthropic
    import anyio

    from fhir_over_mcp.evals import cases, records, report, run
    from fhir_over_mcp.evals.budget import Budget
    from fhir_over_mcp.evals.claude_agent import ClaudeAgent, FatalRunError
    from fhir_over_mcp.fhir.client import is_allowed

    settings = load_fhir_settings()
    if args.fhir_base:
        settings = settings.model_copy(update={"base_url": args.fhir_base})
    if not is_allowed(settings.base_url, settings.allowlist):
        print(f"refusing to run: {settings.base_url} is not on the FHIR allowlist", file=sys.stderr)
        return 2
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print(
            "ANTHROPIC_API_KEY isn't set. Put it in .env and run with `uv run --env-file .env`.",
            file=sys.stderr,
        )
        return 2
    case_set = _subset(cases.load_cases(), args.subset)
    budget = Budget(args.max_cost)
    run_id = run.new_run_id(args.model)
    out_dir = Path(args.out) / run_id
    total = len(case_set) * args.reps
    done = 0

    def progress(row: run.Row | run.ErrorRow) -> None:
        nonlocal done
        done += 1
        if isinstance(row, run.ErrorRow):
            what = f"error: {row.failure}"
        elif row.passed is None:
            what = row.outcome
        else:
            what = "pass" if row.passed else "FAIL"
        spent = f"${budget.spent_usd:.3f}"
        print(f"{done}/{total} {spent} {row.case_id}: {what}", flush=True)

    async def go() -> tuple[list[run.Row], list[run.ErrorRow]]:
        await run.preflight(settings, cases.load_cases())
        async with anthropic.AsyncAnthropic(max_retries=4) as client:
            return await run.run(
                ClaudeAgent(client, args.model, budget, effort=args.effort),
                case_set,
                settings,
                records.pinned_cohort(),
                out_dir=out_dir,
                run_id=run_id,
                cases_version=cases.version(),
                reps=args.reps,
                budget=budget,
                progress=progress,
            )

    try:
        rows, errors = anyio.run(go)
    except run.NotLoaded as e:
        print(e, file=sys.stderr)
        return 2
    except FatalRunError as e:
        print(f"run stopped: {e}\nfinished attempts are in {out_dir}", file=sys.stderr)
        return 2
    summary = report.summarise(rows, errors, cut_short=budget.cut_short)
    summary["subset"] = args.subset
    summary["reps"] = args.reps
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(report.table(summary))
    print(f"run written to {out_dir}")
    return 1 if summary["breaches"] or budget.cut_short else 0


def _eval_report(args: argparse.Namespace) -> int:
    from pathlib import Path

    from fhir_over_mcp.evals import report, run

    print(report.table(report.summarise(*run.read_run(Path(args.run)))))
    return 0


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _dollars(value: str) -> float:
    number = float(value)
    if not 0 < number <= 50:
        raise argparse.ArgumentTypeError("must be more than 0 and at most 50 (USD)")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fhir-over-mcp")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the MCP server over stdio")
    serve.add_argument("--fhir-base", help="FHIR base URL (must be on the allowlist)")
    serve.add_argument(
        "--patient", help="patient-context mode: bind to one patient, e.g. Patient/123"
    )
    serve.set_defaults(func=_serve)
    cohort = commands.add_parser("cohort", help="the pinned Synthea cohort").add_subparsers(
        dest="action", required=True
    )
    load = cohort.add_parser("load", help="load the bundles into a local FHIR server")
    load.add_argument("--fhir-base", help="defaults to the configured base URL")
    load.set_defaults(func=_cohort_load)
    evals = commands.add_parser("eval", help="the eval (spec §5)").add_subparsers(
        dest="action", required=True
    )
    make = evals.add_parser("cases", help="regenerate the case set from the bundles")
    make.add_argument("--check", action="store_true", help="only check the file is up to date")
    make.set_defaults(func=_eval_cases)
    for name, what in (
        ("oracle", "answer from the answer key; must pass everything"),
        ("null", "always say it isn't recorded; must pass only the absent cases"),
    ):
        scripted = evals.add_parser(name, help=what)
        scripted.add_argument("--reps", type=_positive, default=1)
        scripted.add_argument("--out", default="runs", help="where run folders go")
        scripted.add_argument("--fhir-base", help="FHIR base URL (must be on the allowlist)")
        scripted.set_defaults(func=_eval_scripted)
    paid = evals.add_parser("run", help="run a model over the cases (spends money)")
    paid.add_argument("--model", required=True, choices=sorted(PRICES))
    paid.add_argument("--max-cost", required=True, type=_dollars, help="stop at this many USD")
    paid.add_argument("--reps", type=_positive, default=1)
    paid.add_argument("--subset", choices=["smoke"], help="one case of each type")
    paid.add_argument("--effort", choices=["low", "medium", "high"], default="medium")
    paid.add_argument("--out", default="runs", help="where run folders go")
    paid.add_argument("--fhir-base", help="FHIR base URL (must be on the allowlist)")
    paid.set_defaults(func=_eval_run)
    shown = evals.add_parser("report", help="summarise a run folder")
    shown.add_argument("run")
    shown.set_defaults(func=_eval_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
