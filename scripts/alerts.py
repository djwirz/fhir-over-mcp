"""Apply `ops/alerts.json` to the Grafana stack, and look at the result (ADR 0015).

    uv run python scripts/alerts.py save-token          # once: asks, keeps it in a private file
    uv run python scripts/alerts.py --dry-run apply     # prints what would be sent
    uv run --env-file ~/.fhir-over-mcp-grafana.env python scripts/alerts.py apply
    ... status                                           # each rule's state
    ... query '<PromQL>'                                 # an instant query

The token is a service account's with the Editor role, which can change the whole stack: delete
it in Grafana once you're done. This only ever writes this project's folder, rule group and
contact point; each rule names that contact point, so the stack's notification policy is left
alone. These are Grafana's "legacy" alert provisioning routes, still served.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx

SPEC = Path(__file__).resolve().parents[1] / "ops" / "alerts.json"
TOKEN_FILE = Path.home() / ".fhir-over-mcp-grafana.env"
RUNBOOK = "https://github.com/djwirz/fhir-over-mcp/blob/main/docs/runbook.md"


def rule_body(rule: dict[str, Any], spec: dict[str, Any], datasource: str) -> dict[str, Any]:
    return {
        "uid": rule["uid"],
        "title": rule["title"],
        "condition": "B",
        "for": rule["for"],
        # An idle function sends nothing, and that is normal.
        "noDataState": "OK",
        "execErrState": "Error",
        "folderUID": spec["folder"]["uid"],
        "ruleGroup": spec["group"],
        "annotations": {
            "summary": rule["summary"],
            "runbook_url": f"{RUNBOOK}#{rule['runbook']}",
        },
        "labels": {"service": "fhir-over-mcp"},
        "notification_settings": {"receiver": spec["contactPoint"]},
        "data": [
            {
                "refId": "A",
                "datasourceUid": datasource,
                "relativeTimeRange": {"from": 600, "to": 0},
                "model": {"refId": "A", "expr": rule["expr"], "instant": True},
            },
            {
                "refId": "B",
                "datasourceUid": "__expr__",
                "relativeTimeRange": {"from": 0, "to": 0},
                "model": {
                    "refId": "B",
                    "type": "threshold",
                    "expression": "A",
                    "conditions": [{"evaluator": {"type": "gt", "params": [rule["above"]]}}],
                },
            },
        ],
    }


class Grafana:
    def __init__(self, url: str, token: str) -> None:
        self._http = httpx.Client(
            base_url=url.rstrip("/"),
            # Lets the rules be looked at and silenced in Grafana.
            headers={"Authorization": f"Bearer {token}", "x-disable-provenance": "true"},
            timeout=30,
            follow_redirects=False,
        )

    def call(self, method: str, path: str, ok: tuple[int, ...] = (200,), **kw: Any) -> Any:
        reply = self._http.request(method, path, **kw)
        if reply.status_code not in ok:
            raise SystemExit(f"{method} {path} answered {reply.status_code}: {reply.text[:300]}")
        return reply.json() if reply.content else None

    def datasource(self) -> str:
        found = [d for d in self.call("GET", "/api/datasources") if d["type"] == "prometheus"]
        chosen = next((d for d in found if d.get("isDefault")), None) or next(
            (d for d in found if d["name"].endswith("-prom")), None
        )
        if not chosen:
            raise SystemExit("no Prometheus data source found")
        return str(chosen["uid"])


def apply(grafana: Grafana, spec: dict[str, Any], email: str) -> None:
    datasource = grafana.datasource()
    # 409 and 412 mean it's there already.
    grafana.call("POST", "/api/folders", (200, 409, 412), json=spec["folder"])
    contact = {
        "uid": "fom-email",
        "name": spec["contactPoint"],
        "type": "email",
        "settings": {"addresses": email},
    }
    path = "/api/v1/provisioning/contact-points"
    existing = grafana.call("GET", path)
    if any(c.get("uid") == contact["uid"] for c in existing):
        grafana.call("PUT", f"{path}/{contact['uid']}", (200, 202), json=contact)
    else:
        grafana.call("POST", path, (200, 202), json=contact)
    folder = spec["folder"]["uid"]
    grafana.call(
        "PUT",
        f"/api/v1/provisioning/folder/{folder}/rule-groups/{spec['group']}",
        (200, 201, 202),
        json={
            "title": spec["group"],
            "folderUid": folder,
            "interval": spec["intervalSeconds"],
            "rules": [rule_body(r, spec, datasource) for r in spec["rules"]],
        },
    )
    print(f"{len(spec['rules'])} alert rules applied, notifying '{spec['contactPoint']}'")


def states(grafana: Grafana, spec: dict[str, Any]) -> dict[str, str]:
    """Each of our rules' state, with the environments firing."""
    found = grafana.call("GET", "/api/prometheus/grafana/api/v1/rules")
    out = {}
    for group in found["data"]["groups"]:
        if group["name"] != spec["group"]:
            continue
        for rule in group["rules"]:
            firing = [
                f"{a.get('labels', {}).get('deployment_environment', '?')}:{a['state']}"
                for a in rule.get("alerts", [])
            ]
            out[rule["name"]] = f"{rule['state']} ({rule.get('health')}) {' '.join(firing)}".strip()
    return out


def stack_url(given: str) -> str | None:
    """`https://<stack>.grafana.net` from a stack's name, host or any address on it."""
    host = given.strip().removeprefix("https://").split("/", 1)[0].lower()
    name = host.removesuffix(".grafana.net")
    return f"https://{name}.grafana.net" if re.fullmatch(r"[a-z0-9-]+", name) else None


def _git_email() -> str:
    git = shutil.which("git")
    if not git:
        return ""
    found = subprocess.run(  # noqa: S603 - fixed arguments, no shell
        [git, "config", "user.email"], capture_output=True, text=True
    )
    return found.stdout.strip()


def save_token() -> None:
    # The token first: it can be copied only once, so nothing should need the clipboard
    # before it's pasted. Everything after it can be typed.
    token = getpass.getpass("Paste the service account token (glsa_..., not shown): ").strip()
    if not token.startswith("glsa_"):
        raise SystemExit("that isn't a service account token")
    while True:
        url = stack_url(input("Your stack's name (the part before .grafana.net): "))
        if url is None:
            print("Type just the name, for example mystack.")
            continue
        try:
            Grafana(url, token).datasource()  # proves they work before anything is saved
            break
        except (SystemExit, httpx.HTTPError) as e:
            # Ask for the name again rather than lose the token.
            print(f"{url} didn't accept it ({type(e).__name__}). Check the name.")
    default = _git_email()
    email = input(f"Email for the alerts [{default}]: ").strip() or default
    if "@" not in email:
        raise SystemExit("that isn't an email address")
    TOKEN_FILE.touch(mode=0o600, exist_ok=True)
    TOKEN_FILE.chmod(0o600)
    TOKEN_FILE.write_text(f"GRAFANA_URL={url}\nGRAFANA_TOKEN={token}\nALERT_EMAIL={email}\n")
    print(f"Grafana accepted it. Saved to {TOKEN_FILE}.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["save-token", "apply", "status", "query"])
    parser.add_argument("expr", nargs="?")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    spec = json.loads(SPEC.read_text())
    if args.action == "save-token":
        save_token()
        return 0
    if args.dry_run:
        print(json.dumps([rule_body(r, spec, "<prometheus>") for r in spec["rules"]], indent=1))
        return 0
    missing = [n for n in ("GRAFANA_URL", "GRAFANA_TOKEN") if not os.environ.get(n)]
    if missing:
        print(f"set {', '.join(missing)} (see save-token)", file=sys.stderr)
        return 2
    grafana = Grafana(os.environ["GRAFANA_URL"], os.environ["GRAFANA_TOKEN"])
    if args.action == "apply":
        apply(grafana, spec, os.environ["ALERT_EMAIL"])
    elif args.action == "status":
        for name, state in states(grafana, spec).items():
            print(f"{name}: {state}")
    else:
        reply = grafana.call(
            "GET",
            f"/api/datasources/proxy/uid/{grafana.datasource()}/api/v1/query",
            params={"query": args.expr},
        )
        for row in reply["data"]["result"]:
            print(row["metric"], row["value"][1])
        print(f"{len(reply['data']['result'])} series")
    return 0


if __name__ == "__main__":
    sys.exit(main())
