"""The eval (spec §5, ADR 0005, ADR 0011).

The answer key's side (`records`, `truth`, `cases`, `citation`, `scorers`) reads the cohort's
bundle files and never imports the server or the FHIR client, so a bug in a tool can't also be a
bug in the key (invariant 6). Only `run` and `agents` talk to the server, over MCP.
"""
