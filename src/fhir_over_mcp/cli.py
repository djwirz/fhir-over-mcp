"""Command line: `fhir-over-mcp serve`, `cohort load` and `eval ...`."""

from __future__ import annotations

import argparse
import os
import sys
from typing import TYPE_CHECKING, Any

from fhir_over_mcp import telemetry
from fhir_over_mcp.config import load_fhir_settings
from fhir_over_mcp.evals.pricing import AGENT_MODELS

if TYPE_CHECKING:
    from mcp.server import MCPServer

    from fhir_over_mcp.evals.case import Case


def _serve(args: argparse.Namespace) -> int:
    """Run the MCP server over stdio, or over HTTP with `--http`. Refuses to start off the
    allowlist (invariant 2)."""
    import logging

    from fhir_over_mcp.fhir.client import is_allowed
    from fhir_over_mcp.server.app import build_server
    from fhir_over_mcp.server.scope import PatientScope

    # stdout is the MCP wire; anything we say goes to stderr. Over HTTP it's JSON lines (spec §8);
    # on stdio it stays plain, which is what the eval harness reads for its checks.
    logging.basicConfig(
        level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s"
    )
    if args.http:
        for handler in logging.getLogger().handlers:
            handler.setFormatter(telemetry.JsonFormatter())
    telemetry.setup()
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
    patient = args.patient
    if patient is None and args.http:
        # A deployment is bound by setting, since there's no command line to change (ADR 0014).
        patient = os.environ.get("MCP_PATIENT")
    # `is not None`, so an empty value refuses to start rather than starting unbound.
    if patient is not None:
        try:
            scope = PatientScope(patient)
        except ValueError as e:
            print(f"refusing to start: --patient is {e}", file=sys.stderr)
            return 2
        logging.getLogger("fhir_over_mcp").info("patient-context mode: bound to %s", scope.ref)
    server = build_server(settings, scope=scope)
    if not args.http:
        server.run()
        return 0
    return _serve_http(args, server)


def _serve_http(args: argparse.Namespace, server: MCPServer) -> int:
    import uvicorn

    from fhir_over_mcp.server import http

    try:
        digest = http.token_digest(os.environ)
    except ValueError as e:
        print(f"refusing to start: {e}", file=sys.stderr)
        return 2
    options: dict[str, Any] = {}
    if args.any_host:
        options["allowed_hosts"] = None
    elif args.allowed_host:
        options["allowed_hosts"] = args.allowed_host
    if telemetry.setup() and os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        options["flush"] = telemetry.flush
    app = http.build_http_app(server, digest, **options)
    # `log_config=None` leaves uvicorn's lines to the handler above, so they're JSON too.
    uvicorn.run(app, host=args.host, port=args.port, log_level="info", log_config=None)
    return 0


def _cohort_load(args: argparse.Namespace) -> int:
    from synthetic_cohort import bundle_dir

    from fhir_over_mcp.cohort.load import load_cohort

    base = args.fhir_base or load_fhir_settings().base_url
    if args.late_sync:
        from fhir_over_mcp.cohort.load import load_late_sync
        from fhir_over_mcp.evals import late_sync

        count = load_late_sync(base, late_sync.FIXTURE)
        print(f"loaded {count} late-sync resources into {base}")
        return 0
    count = load_cohort(base, bundle_dir())
    print(f"loaded {count} bundles into {base}")
    return 0


def _eval_cases(args: argparse.Namespace) -> int:
    from fhir_over_mcp.evals import cases, late_sync, records

    cohort = records.pinned_cohort()
    late_sync.check_fixture()
    made = {
        cases.CASES_FILE: cases.render(cases.generate(cohort)),
        cases.SUMMARIES_FILE: cases.render(cases.generate_summaries(cohort)),
        cases.LATE_SYNC_FILE: cases.render(late_sync.generate()),
    }
    if not args.check:
        for path, text in made.items():
            path.write_text(text)
            print(f"wrote {text.count(chr(10))} cases to {path}")
        return 0
    stale = [p for p, text in made.items() if not p.exists() or p.read_text() != text]
    for path in stale:
        print(f"{path} is stale: run `fhir-over-mcp eval cases`", file=sys.stderr)
    if stale:
        return 1
    print("the case sets are up to date")
    return 0


def _eval_scripted(args: argparse.Namespace) -> int:
    """The oracle or the null baseline: no model, no cost. Non-zero if its gate fails."""
    import json
    from pathlib import Path

    import anyio

    from fhir_over_mcp.evals import agent, cases, report, run
    from fhir_over_mcp.fhir.client import is_allowed

    settings = load_fhir_settings()
    if args.fhir_base:
        settings = settings.model_copy(update={"base_url": args.fhir_base})
    if not is_allowed(settings.base_url, settings.allowlist):
        print(f"refusing to run: {settings.base_url} is not on the FHIR allowlist", file=sys.stderr)
        return 2
    path = cases.CASE_SETS[args.case_set]
    case_set = cases.load_cases(path)
    telemetry.setup()
    chosen = agent.OracleAgent(case_set) if args.action == "oracle" else agent.NullAgent()
    run_id = run.new_run_id(chosen.name)
    out_dir = Path(args.out) / run_id

    async def go() -> tuple[list[run.Row], list[run.ErrorRow]]:
        # The main set is what shows the cohort is loaded, whichever set is run.
        await run.preflight_for(args.case_set, settings)
        return await run.run(
            chosen,
            case_set,
            settings,
            cases.cohort_for(args.case_set),
            out_dir=out_dir,
            run_id=run_id,
            cases_version=cases.version(path),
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

    import anyio

    from fhir_over_mcp.evals import cases, report, run
    from fhir_over_mcp.evals.budget import Budget
    from fhir_over_mcp.evals.claude_agent import ClaudeAgent, FatalRunError, api_client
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
    path = cases.CASE_SETS[args.case_set]
    case_set = _subset(cases.load_cases(path), args.subset)
    telemetry.setup()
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
        await run.preflight_for(args.case_set, settings)
        async with api_client() as client:
            return await run.run(
                ClaudeAgent(client, args.model, budget, effort=args.effort),
                case_set,
                settings,
                cases.cohort_for(args.case_set),
                out_dir=out_dir,
                run_id=run_id,
                cases_version=cases.version(path),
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
    summary["case_set"] = args.case_set
    summary["subset"] = args.subset
    summary["reps"] = args.reps
    _report_run(summary, args.model, args.case_set)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(report.table(summary))
    print(f"run written to {out_dir}")
    return 1 if summary["breaches"] or budget.cut_short else 0


def _judge_client() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY"):
        return True
    print(
        "ANTHROPIC_API_KEY isn't set. Put it in .env and run with `uv run --env-file .env`.",
        file=sys.stderr,
    )
    return False


def _eval_judge(args: argparse.Namespace) -> int:
    """Judge a saved run's summaries. This spends money; `--max-cost` is the cap."""
    import json
    from pathlib import Path

    import anyio

    from fhir_over_mcp.evals import judge, records
    from fhir_over_mcp.evals.budget import Budget
    from fhir_over_mcp.evals.claude_agent import FatalRunError, api_client

    run_dir = Path(args.run)
    todo = judge.summaries_in(run_dir)
    if not todo:
        print(f"no answered summaries in {run_dir}", file=sys.stderr)
        return 2
    if not _judge_client():
        return 2
    budget = Budget(args.max_cost)

    def progress(row: judge.Judged | judge.JudgeError) -> None:
        if isinstance(row, judge.JudgeError):
            what = f"error: {row.failure}"
        else:
            flagged = sum(v.verdict == "unsupported" for v in row.verdicts)
            what = f"{flagged} of {len(row.verdicts)} sentences unsupported"
        print(f"${budget.spent_usd:.3f} {row.case_id} rep {row.rep}: {what}", flush=True)

    async def go() -> tuple[list[judge.Judged], list[judge.JudgeError]]:
        async with api_client() as client:
            checker = judge.Judge(client, records.pinned_cohort(), budget)
            return await judge.judge_run(checker, run_dir, budget, progress)

    try:
        judged, errors = anyio.run(go)
    except FatalRunError as e:
        print(f"judging stopped: {e}", file=sys.stderr)
        return 2
    summary = judge.summarise(judged, errors)
    summary["cut_short"] = budget.cut_short
    (run_dir / "judge-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return 1 if errors or budget.cut_short else 0


def _calibrate(args: argparse.Namespace) -> int:
    """The judge against a person's labels (ADR 0013). Only `judge` spends money."""
    import json
    from pathlib import Path

    from fhir_over_mcp.evals import calibrate, records

    cohort = records.pinned_cohort()
    runs = Path(args.runs)
    if args.step == "sample":
        if calibrate.LABELS_FILE.exists():
            print(f"{calibrate.LABELS_FILE} exists: a new sample would orphan it", file=sys.stderr)
            return 2
        items = calibrate.sample(cohort, [Path(p) for p in args.run_dirs])
        calibrate.SAMPLE_FILE.write_text("".join(i.model_dump_json() + "\n" for i in items))
        print(f"wrote {len(items)} sentences to {calibrate.SAMPLE_FILE}")
        return 0
    items = calibrate.load_sample()
    if args.step == "show":
        print(calibrate.show(cohort, items, runs, args.batch))
        return 0
    labels = calibrate.load_labels()
    if args.step == "score":
        lines = calibrate.VERDICTS_FILE.read_text().splitlines()
        verdicts = [calibrate.VerdictRow.model_validate_json(x) for x in lines if x]
        print(json.dumps(calibrate.score(items, labels, verdicts), indent=2))
        return 0

    import anyio

    from fhir_over_mcp.evals import judge
    from fhir_over_mcp.evals.budget import Budget, OverBudget
    from fhir_over_mcp.evals.claude_agent import FatalRunError, api_client

    if not _judge_client():
        return 2
    budget = Budget(args.max_cost)

    async def go() -> list[calibrate.VerdictRow]:
        async with api_client() as client:
            checker = judge.Judge(client, cohort, budget)
            return await calibrate.judge_sample(checker, items, labels, runs, budget)

    try:
        verdicts = anyio.run(go)
    except (ValueError, OverBudget, FatalRunError, judge.JudgeFailed) as e:
        print(f"not judged (spent ${budget.spent_usd:.2f}): {e}", file=sys.stderr)
        return 2
    calibrate.VERDICTS_FILE.write_text("".join(v.model_dump_json() + "\n" for v in verdicts))
    print(json.dumps(calibrate.score(items, labels, verdicts), indent=2))
    print(f"spent ${budget.spent_usd:.2f}")
    return 0


def _report_run(summary: dict[str, Any], model: str, case_set: str) -> None:
    """The run's headline numbers as metrics (spec §8), if telemetry is on."""
    labels = {"model": model, "case_set": case_set}
    overall = summary["overall"]
    if overall["pass_rate"] is not None:
        telemetry.eval_scores.set(overall["pass_rate"], labels)
    for outcome in ("passed", "unsupported_claims", "refused", "truncated", "errors"):
        telemetry.eval_counts.set(overall[outcome], {**labels, "outcome": outcome})
    if summary["cost_usd"] is not None:
        telemetry.eval_cost.set(summary["cost_usd"], labels)
    telemetry.flush()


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


def _add_case_set(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--set",
        dest="case_set",
        choices=["main", "summaries", "late-sync"],
        default="main",
        help="the main cases, the free-text summaries the judge is for, or the late-sync "
        "adherence cases (ADR 0017)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fhir-over-mcp")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the MCP server (stdio, or --http)")
    serve.add_argument("--fhir-base", help="FHIR base URL (must be on the allowlist)")
    serve.add_argument(
        "--patient", help="patient-context mode: bind to one patient, e.g. Patient/123"
    )
    serve.add_argument(
        "--http",
        action="store_true",
        help="serve over Streamable HTTP; needs MCP_TOKEN_SHA256 or MCP_TOKEN",
    )
    serve.add_argument("--host", default="127.0.0.1", help="address to listen on (--http)")
    serve.add_argument("--port", type=_positive, default=8000, help="port (--http)")
    hosts = serve.add_mutually_exclusive_group()
    hosts.add_argument(
        "--allowed-host",
        action="append",
        help="Host header to accept, repeatable; the default is loopback names only",
    )
    hosts.add_argument(
        "--any-host", action="store_true", help="accept any Host header (behind a function URL)"
    )
    serve.set_defaults(func=_serve)
    cohort = commands.add_parser("cohort", help="the pinned Synthea cohort").add_subparsers(
        dest="action", required=True
    )
    load = cohort.add_parser("load", help="load the bundles into a local FHIR server")
    load.add_argument("--fhir-base", help="defaults to the configured base URL")
    load.add_argument(
        "--late-sync",
        action="store_true",
        help="load the late-sync eval fixture instead (for `--set late-sync`)",
    )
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
        _add_case_set(scripted)
        scripted.add_argument("--out", default="runs", help="where run folders go")
        scripted.add_argument("--fhir-base", help="FHIR base URL (must be on the allowlist)")
        scripted.set_defaults(func=_eval_scripted)
    paid = evals.add_parser("run", help="run a model over the cases (spends money)")
    paid.add_argument("--model", required=True, choices=AGENT_MODELS)
    paid.add_argument("--max-cost", required=True, type=_dollars, help="stop at this many USD")
    paid.add_argument("--reps", type=_positive, default=1)
    _add_case_set(paid)
    paid.add_argument("--subset", choices=["smoke"], help="one case of each type")
    paid.add_argument("--effort", choices=["low", "medium", "high"], default="medium")
    paid.add_argument("--out", default="runs", help="where run folders go")
    paid.add_argument("--fhir-base", help="FHIR base URL (must be on the allowlist)")
    paid.set_defaults(func=_eval_run)
    judged = evals.add_parser("judge", help="judge a run's summaries (spends money)")
    judged.add_argument("run", help="a run folder made with --set summaries")
    judged.add_argument("--max-cost", required=True, type=_dollars, help="stop at this many USD")
    judged.set_defaults(func=_eval_judge)
    calibration = evals.add_parser("calibrate", help="check the judge against labels")
    calibration.set_defaults(func=_calibrate, runs="runs")
    steps = calibration.add_subparsers(dest="step", required=True)
    drawn = steps.add_parser("sample", help="draw the sentences to label")
    drawn.add_argument("run_dirs", nargs="+", help="summary run folders")
    shown_batch = steps.add_parser("show", help="one patient's records and sentences")
    shown_batch.add_argument("--batch", required=True, type=_positive)
    verdicts = steps.add_parser("judge", help="judge the labelled sample (spends money)")
    verdicts.add_argument("--max-cost", required=True, type=_dollars, help="stop at this many USD")
    steps.add_parser("score", help="compare the saved verdicts with the labels")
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
