"""Load the pinned cohort bundles into a local FHIR server.

This is the only code in the repo that writes to a FHIR server. It is an admin step for local
development, tests and CI, kept apart from the read-only client on purpose:
- it has its own raw httpx client and is never imported by `fhir_over_mcp.fhir` or the server
  (a unit test checks this), so it can't widen what the server can do (invariant 1);
- it refuses any base URL whose host isn't the local machine, so it can't write to a sandbox
  or anything else on the allowlist.

Patient bundles keep Synthea's ids (ADR 0010), so a ref means the same resource in the bundle
files (the eval's ground truth) and on the server.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class LoadError(Exception):
    pass


def require_local(base_url: str) -> str:
    host = (urlsplit(base_url).hostname or "").lower()
    if host not in LOCAL_HOSTS:
        raise LoadError(f"refusing to load into {base_url}: the loader only writes to localhost")
    return base_url.rstrip("/")


def load_order(bundle_dir: Path) -> list[Path]:
    """Hospital and practitioner bundles first: patient bundles reference them conditionally."""
    files = sorted(bundle_dir.glob("*.json"))
    shared = [
        f
        for f in files
        if f.name.endswith(("-hospitalInformation.json", "-practitionerInformation.json"))
    ]
    return shared + [f for f in files if f not in shared]


def keep_ids(bundle: dict[str, Any]) -> dict[str, Any]:
    """Ask the server to keep each resource's id: `POST Type` becomes `PUT Type/<id>`.

    Only unconditional creates in a transaction are rewritten, which is the patient bundles. The
    hospital and practitioner bundles are batches of conditional creates, shared between the two
    Synthea runs, and no tool reads them, so they're sent as they are. References inside the
    transaction (`urn:uuid:...`) are resolved by the server as before.
    """
    if bundle.get("type") != "transaction":
        return bundle
    entries = []
    for entry in bundle.get("entry", []):
        request = entry.get("request", {})
        resource = entry.get("resource", {})
        if request.get("method") == "POST" and "ifNoneExist" not in request and "id" in resource:
            url = f"{resource['resourceType']}/{resource['id']}"
            entry = {**entry, "request": {"method": "PUT", "url": url}}
        entries.append(entry)
    return {**bundle, "entry": entries}


def load_cohort(
    base_url: str,
    bundle_dir: Path,
    *,
    timeout_seconds: float = 300.0,
    transport: httpx.BaseTransport | None = None,
) -> int:
    """POST each bundle to the server root. Returns the number of bundles loaded."""
    base = require_local(base_url)
    files = load_order(bundle_dir)
    if not files:
        raise LoadError(f"no bundles in {bundle_dir}")
    with httpx.Client(timeout=timeout_seconds, transport=transport) as http:
        for path in files:
            bundle = keep_ids(json.loads(path.read_text()))
            response = http.post(
                base, json=bundle, headers={"Content-Type": "application/fhir+json"}
            )
            if response.status_code >= 300:
                raise LoadError(f"{path.name}: {response.status_code} {response.text[:500]}")
    return len(files)


def late_sync_transaction(bundle: dict[str, Any]) -> dict[str, Any]:
    """A collection bundle of resources with ids, as a transaction of `PUT Type/<id>` (ADR 0017).

    The Patient goes first, then the rest, so the server never sees a subject it doesn't hold.
    """
    entries = [e for e in bundle.get("entry", []) if "resource" in e]
    entries.sort(key=lambda e: e["resource"]["resourceType"] != "Patient")
    return {
        "resourceType": "Bundle",
        "type": "transaction",
        "entry": [
            {
                "resource": e["resource"],
                "request": {
                    "method": "PUT",
                    "url": f"{e['resource']['resourceType']}/{e['resource']['id']}",
                },
            }
            for e in entries
        ],
    }


def load_late_sync(
    base_url: str,
    path: Path,
    *,
    timeout_seconds: float = 300.0,
    transport: httpx.BaseTransport | None = None,
) -> int:
    """Put the late-sync eval fixture on a local server. Returns the number of resources."""
    base = require_local(base_url)
    transaction = late_sync_transaction(json.loads(path.read_text()))
    with httpx.Client(timeout=timeout_seconds, transport=transport) as http:
        response = http.post(
            base, json=transaction, headers={"Content-Type": "application/fhir+json"}
        )
    if response.status_code >= 300:
        raise LoadError(f"{path.name}: {response.status_code} {response.text[:500]}")
    return len(transaction["entry"])
