"""Serve forward-only replays of MIMIC admissions.

At startup, load all JSON files in ``MIMIC_CASE_ROOT`` (default ``data3``).
Case IDs are zero-based indices in filename order. Each replay starts at
admission, steps through each report release timestamp, and ends at discharge.
Add manual decision steps per case with a ``<case file>.timestamps`` sidecar
containing one ISO 8601 timestamp per line, or set ``MIMIC_CHECKPOINTS`` to
comma-separated ISO 8601 timestamps to add the same steps to every case.
Resume ground truth includes medication orders placed at the decision point
and administrations released at the next step. Run with
``python -m medhb.mimic.mcpserver`` for stdio, or add ``--http`` for Streamable
HTTP. Run one worker because replay sessions live in memory.
"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.lifespan import lifespan
from mcp_types import ToolAnnotations
from pydantic import Field

from caresagentbench.constants import CASE_ROOT
from caresagentbench.log import get_logger
from caresagentbench.mimic.replay import Replay
from caresagentbench.mimic.session import (
    PatientStep,
    Prediction,
    ReplaySessions,
    ResumeResult,
)

logger = get_logger(__name__, to_file=True, to_stderr=True)

CASES: dict[int, Replay] = {
    caseid: Replay.from_json(path)
    for caseid, path in enumerate(
        sorted(path for path in CASE_ROOT.glob("*.json") if path.is_file())
    )
}
logger.warning(f"[init] num_cases={len(CASES)}")


@lifespan
async def replay_lifespan(_server: FastMCP) -> AsyncIterator[dict[str, ReplaySessions]]:
    """Load case timelines and initialize the session store at startup."""
    yield {"sessions": ReplaySessions()}


mcp = FastMCP(
    name="HIS",
    instructions=(
        "Call start with your assigned caseid for the initial patient presentation. "
        "Keep earlier records in context. Submit your proposed treatment through "
        "resume using the current token. Resume returns the medication orders placed "
        "at the decision point and newly available medication administrations as "
        "ground truth, plus a next step with a TODO. End when done is true."
    ),
    lifespan=replay_lifespan,
    mask_error_details=True,
    tasks=False,
)


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=False, destructive_hint=False, open_world_hint=False
    )
)
async def start(
    ctx: Context,
    caseid: Annotated[int, Field(description="Zero-based index of the assigned case.")],
) -> PatientStep:
    """Open the selected replay and present the data available at admission."""
    case = CASES.get(caseid)
    if case is None:
        raise ToolError(f"Unknown caseid. Use a caseid from 0 to {len(CASES) - 1}.")
    sessions: ReplaySessions = ctx.lifespan_context["sessions"]
    return sessions.start(case)


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )
)
async def resume(
    ctx: Context,
    token: Annotated[str, Field(description="Token from the current patient step.")],
    treatment: Annotated[
        str,
        Field(
            description="Prioritized treatment or decision to defer, with drug and route if applicable."
        ),
    ],
    rationale: Annotated[
        str, Field(description="Reasoning and supporting report IDs.")
    ] = "",
) -> ResumeResult:
    """Commit a treatment prediction and return documented care and the next TODO.

    Ground truth covers orders placed at the current decision point and
    administrations newly available at the next step. An identical retry of the
    most recent submission returns the same result.
    """
    treatment = treatment.strip()
    if not treatment:
        raise ToolError("Provide a treatment plan or a reasoned decision to defer.")

    sessions: ReplaySessions = ctx.lifespan_context["sessions"]
    return await sessions.resume(
        token, Prediction(treatment=treatment, rationale=rationale.strip())
    )
