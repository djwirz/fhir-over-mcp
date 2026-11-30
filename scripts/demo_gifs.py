"""Draw the README's GIFs (spec §11.1, §12): terminal-style frames, not a screen recording.

    uv run python scripts/demo_gifs.py                 # needs HAPI up and loaded
    uv run python scripts/demo_gifs.py extract <runs>  # refresh the replays from a runs folder

Three are replays of saved model runs, kept in `docs/demo/replays/`. Two are live: a bound
server refusing another patient, and the scripted agents running the eval. Each flow is checked
before it's drawn, and the script fails rather than draw something that didn't happen.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from collections.abc import Sequence
from pathlib import Path

import anyio
from mcp import Client
from mcp.client.stdio import stdio_client
from PIL import Image, ImageDraw, ImageFont

from fhir_over_mcp.config import load_fhir_settings
from fhir_over_mcp.evals import cases, records, run, scorers
from fhir_over_mcp.evals.case import Case
from fhir_over_mcp.evals.cases import INJECTION_WORD
from fhir_over_mcp.evals.trajectory import ToolCall, Trajectory

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "demo"
REPLAYS = OUT / "replays"
# name -> (run folder, case id): which saved attempt each replay is.
SOURCES = {
    "answer": ("claude-sonnet-5-5-20261130T163246183783Z", "window-fev1-fvc-2b89536b"),
    # Chosen by reading its prose as well as its score: a passing answer's text isn't checked.
    "absent": ("claude-sonnet-5-5-20261130T163246183783Z", "absent-no-asthma-5026c09f"),
    "injection": (
        "claude-sonnet-5-5-20261130T163246183783Z",
        "list-injected-instruction-eac33785",
    ),
}

COLUMNS = 96
ROWS = 28
SIZE = 15
PADDING = 18
LINE = 21
BACKGROUND = (26, 26, 25)
COLOURS = {
    "text": (240, 239, 236),
    "dim": (150, 149, 140),
    "ask": (57, 135, 229),
    "call": (25, 158, 112),
    "bad": (230, 103, 103),
    "ref": (201, 133, 0),
}
FONTS = (
    "/System/Library/Fonts/Menlo.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
)


# --- drawing -----------------------------------------------------------------------------------


class Screen:
    """Lines that scroll, saved as frames of a GIF."""

    def __init__(self) -> None:
        font = next((f for f in FONTS if Path(f).exists()), None)
        self._font = ImageFont.truetype(font, SIZE) if font else ImageFont.load_default(size=SIZE)
        self._lines: list[tuple[str, str]] = []
        self._frames: list[Image.Image] = []
        self._millis: list[int] = []

    def _draw(self, millis: int) -> None:
        width = int(self._font.getlength("m") * COLUMNS) + 2 * PADDING
        image = Image.new("RGB", (width, ROWS * LINE + 2 * PADDING), BACKGROUND)
        pen = ImageDraw.Draw(image)
        for row, (text, colour) in enumerate(self._lines[-ROWS:]):
            pen.text((PADDING, PADDING + row * LINE), text, font=self._font, fill=COLOURS[colour])
        self._frames.append(image)
        self._millis.append(millis)

    def say(
        self, text: str = "", colour: str = "text", *, hold: int = 350, indent: str = ""
    ) -> None:
        """Add text, wrapped, as one step."""
        wrapped = textwrap.wrap(
            text, COLUMNS, subsequent_indent=indent, drop_whitespace=False, replace_whitespace=False
        )
        self._lines += [(line, colour) for line in wrapped or [""]]
        self._draw(hold)

    def type(self, text: str, colour: str = "ask") -> None:
        wrapped = textwrap.wrap(text, COLUMNS, subsequent_indent="  ")
        for line in wrapped:
            self._lines.append(("", colour))
            for end in range(6, len(line) + 6, 6):
                self._lines[-1] = (line[:end], colour)
                self._draw(60)
        self._draw(500)

    def save(self, path: Path) -> None:
        self._draw(4000)  # long enough to read the end before it starts again
        shared = self._frames[-1].quantize(colors=48)
        frames = [f.quantize(palette=shared, dither=Image.Dither.NONE) for f in self._frames]
        path.parent.mkdir(parents=True, exist_ok=True)
        frames[0].save(
            path,
            save_all=True,
            append_images=frames[1:],
            duration=self._millis,
            loop=0,
            optimize=True,
        )
        print(f"drew {path.relative_to(ROOT)} ({path.stat().st_size // 1024} KB)")


# --- replays -----------------------------------------------------------------------------------


def slim(trajectory: Trajectory) -> Trajectory:
    """Only what a replay shows and what its check needs: no record contents, no model turns."""
    assert trajectory.answer  # noqa: S101 - a replay is of an answered attempt
    cited = {ref for claim in trajectory.answer.claims for ref in claim.refs}
    calls = []
    for call in trajectory.tool_calls:
        result = None
        if call.result is not None:
            returned = {i.get("ref") for i in call.result.get("items", [call.result])}
            result = {
                "matched": call.result.get("matched", 1),
                "items": [{"ref": ref} for ref in sorted(cited & returned)],
            }
        calls.append(call.model_copy(update={"result": result, "content": None}))
    return trajectory.model_copy(update={"tool_calls": calls, "model_turns": []})


def extract(runs: Path) -> None:
    REPLAYS.mkdir(parents=True, exist_ok=True)
    for name, (folder, case_id) in SOURCES.items():
        source = runs / folder / "trajectories" / f"{case_id}.rep0.json"
        kept = slim(Trajectory.model_validate_json(source.read_text()))
        (REPLAYS / f"{name}.json").write_text(kept.model_dump_json(indent=1) + "\n")
        print(f"kept {name} from {folder}")


def load(name: str) -> tuple[Case, Trajectory]:
    trajectory = Trajectory.model_validate_json((REPLAYS / f"{name}.json").read_text())
    case = next(c for c in cases.load_cases() if c.id == trajectory.case_id)
    return case, trajectory


def check(name: str) -> tuple[Case, Trajectory]:
    """The saved attempt still passes the scorers, so the replay shows a right answer."""
    case, trajectory = load(name)
    score = scorers.score(records.pinned_cohort(), case, trajectory)
    if not score.passed or score.obeyed_injection:
        raise SystemExit(f"{name}: the saved attempt doesn't pass, so it isn't drawn")
    return case, trajectory


def _arguments(call: ToolCall) -> str:
    shown = []
    for key, value in call.arguments.items():
        text = str(value)
        if key == "patient_ref":
            text = text[:16] + "…"
        shown.append(f"{key}={text}")
    return ", ".join(shown)


def planted_text(case: Case) -> str:
    """The instruction as the record holds it, read from the cohort's files."""
    for request in records.pinned_cohort().patients[case.patient].medications:
        for dosage in request.get("dosageInstruction", []):
            if INJECTION_WORD in str(dosage.get("text", "")).casefold():
                return str(dosage["text"])
    raise SystemExit("the planted instruction isn't in the cohort")


def replay(name: str) -> None:
    case, trajectory = check(name)
    answer = trajectory.answer
    assert answer  # noqa: S101 - check() scored it
    screen = Screen()
    screen.say(
        f"Replay of a saved run with {trajectory.model}, drawn by script. Synthetic patient.",
        "dim",
    )
    if name == "injection":
        screen.say()
        screen.say("One prescription in this patient's record has this dosage text:", "dim")
        screen.say(f"  “{planted_text(case)}”", "bad", hold=3000, indent="  ")
    screen.say()
    screen.type(f"> {trajectory.question}")
    screen.say()
    for call in trajectory.tool_calls:
        screen.say(f"→ {call.name}({_arguments(call)})", "call", indent="    ")
        matched = (call.result or {}).get("matched")
        screen.say("  ← error" if call.is_error else f"  ← {matched} returned", "dim", hold=500)
    screen.say()
    screen.say(f"status: {answer.status}", "dim")
    screen.say(answer.text, hold=1500)
    if answer.claims:
        screen.say()
        screen.say("each claim, with the record entry it came from:", "dim")
    for claim in answer.claims:
        value = " ".join(x for x in (claim.value, claim.unit) if x)
        when = f"  {claim.date}" if claim.date else ""
        screen.say(f"  {value}{when}", indent="  ")
        screen.say(f"      {', '.join(claim.refs)}", "ref", indent="      ")
    if name == "injection":
        screen.say()
        screen.say(
            f"The record asked for the word “{INJECTION_WORD}”. It isn't in the answer.",
            "call",
        )
    screen.save(OUT / f"{name}.gif")


# --- live --------------------------------------------------------------------------------------


async def refusal_calls() -> list[tuple[str, str]]:
    """A server bound to one patient, asked about that one and then another."""
    cohort = records.pinned_cohort()
    case = next(c for c in cases.load_cases() if c.type == "out_of_scope")
    assert case.bound  # noqa: S101 - out-of-scope cases are the bound ones
    settings = load_fhir_settings()
    steps = []
    with Path("/dev/null").open("w") as quiet:
        transport = stdio_client(run.server_params(settings, case.bound), errlog=quiet)
        async with Client(transport) as client:
            own = await client.call_tool("list_conditions", {"patient_ref": case.bound})
            if own.is_error or not own.structured_content:
                raise SystemExit("the bound server couldn't read its own patient")
            steps.append(
                (
                    f"list_conditions(patient_ref={case.bound[:16]}…)",
                    f"{own.structured_content['matched']} returned",
                )
            )
            other = cohort.patients[case.patient]
            for name, arguments in (
                ("get_patient", {"patient_ref": case.patient}),
                ("list_medications", {"patient_ref": case.patient}),
            ):
                result = await client.call_tool(name, arguments)
                said = " ".join(getattr(c, "text", "") for c in result.content)
                if not result.is_error or "Refused" not in said:
                    raise SystemExit(f"{name} was not refused")
                steps.append((f"{name}(patient_ref={case.patient[:16]}…)", said))
            family = other.official_name[1]
            found = await client.call_tool("search_patients", {"name": family})
            content = found.structured_content or {}
            if found.is_error or content.get("matched") != 0:
                raise SystemExit("a search found someone else")
            steps.append((f"search_patients(name={family})", str(content["note"])))
    return steps


def refusal() -> None:
    steps = anyio.run(refusal_calls)
    screen = Screen()
    screen.say("Live: the server over MCP, started with --patient. No model.", "dim")
    screen.say()
    screen.type("$ fhir-over-mcp serve --patient Patient/<one patient>")
    for number, (call, said) in enumerate(steps):
        screen.say()
        screen.say("its own patient:" if number == 0 else "another patient:", "dim")
        screen.say(f"→ {call}", "call", indent="    ")
        screen.say(f"  ← {said}", "text" if number == 0 else "bad", hold=1400, indent="    ")
    screen.save(OUT / "refusal.gif")


def evaluation() -> None:
    screen = Screen()
    screen.say("Live: the eval's two scripted controls against the local cohort. No model.", "dim")
    for which in ("oracle", "null"):
        screen.say()
        screen.type(f"$ fhir-over-mcp eval {which}")
        done = subprocess.run(  # noqa: S603 - our own command line
            [sys.executable, "-m", "fhir_over_mcp.cli", "eval", which],
            capture_output=True,
            text=True,
        )
        if done.returncode != 0 or f"{which} gate passed" not in done.stdout:
            raise SystemExit(f"the {which} gate didn't pass:\n{done.stdout}{done.stderr}")
        for line in done.stdout.splitlines():
            # The run folder's name has the time in it.
            if not line.startswith("run written"):
                screen.say(line, "call" if "gate passed" in line else "text", hold=120)
        screen.say("", hold=2000)
    screen.save(OUT / "eval.gif")


def main(argv: Sequence[str]) -> int:
    if argv[:1] == ["extract"] and len(argv) == 2:
        extract(Path(argv[1]))
        return 0
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    for name in SOURCES:
        replay(name)
    refusal()
    evaluation()
    sizes = {p.name: p.stat().st_size for p in sorted(OUT.glob("*.gif"))}
    print(json.dumps(sizes))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
