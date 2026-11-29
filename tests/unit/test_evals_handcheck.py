"""The hand-checked sample stays in step with the case set, and ticks don't outlive a change."""

from __future__ import annotations

from fhir_over_mcp.evals import cases, handcheck, records

CASES = cases.load_cases()
COHORT = records.pinned_cohort()


def test_the_sample_matches_the_current_cases() -> None:
    """If this fails: `uv run python -m fhir_over_mcp.evals.handcheck`, then check by hand again."""
    listed = {k: v[1] for k, v in handcheck.ticks(handcheck.HAND_CHECK.read_text()).items()}
    assert listed == {c.id: handcheck.digest(c) for c in handcheck.sample(CASES)}


def test_the_sample_has_two_of_every_type() -> None:
    kinds = [c.type for c in handcheck.sample(CASES)]
    assert {k: kinds.count(k) for k in kinds} == dict.fromkeys({c.type for c in CASES}, 2)


def test_a_tick_is_kept_only_while_its_case_is_unchanged() -> None:
    fresh = handcheck.render(COHORT, CASES)
    assert not any(ticked for ticked, _ in handcheck.ticks(fresh).values())
    ticked = fresh.replace("- [ ] Checked", "- [x] Checked")
    assert all(t for t, _ in handcheck.ticks(handcheck.render(COHORT, CASES, ticked)).values())
    first = handcheck.sample(CASES)[0]
    changed = [
        c.model_copy(update={"question": c.question + " Really?"}) if c.id == first.id else c
        for c in CASES
    ]
    after = handcheck.ticks(handcheck.render(COHORT, changed, ticked))
    assert not after[first.id][0]
    assert sum(t for t, _ in after.values()) == len(after) - 1


def test_every_entry_shows_whose_file_it_reads() -> None:
    """ "Confirm the patient" is only possible if the command prints who the file is about."""
    entries = handcheck.render(COHORT, CASES).split("\n## ")[1:]
    for entry, case in zip(entries, handcheck.sample(CASES), strict=True):
        command = entry.split("```bash\n")[1]
        first = command.split(case.patient.split("/")[1])[0]
        assert "{name, birthDate, gender}" in first, case.id
