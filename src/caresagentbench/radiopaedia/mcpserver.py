"""Standalone MCP server exposing guarded Radiopaedia cases to a diagnosis agent.

One process serves every case under ``CASE_ROOT`` (default ``data_subset10``);
clients address a case by its integer ``caseid`` (the position of the case
directory in sorted order), passed as the first argument of every tool and
embedded in resource URIs. The server never reveals information that would give
away the ground-truth diagnosis:

- ``discussion.txt``/``LICENSE`` (ground truth) are never read;
- per-study metadata files (``findings.md``, ``series.json``) are never read;
  ``image_urls.txt`` is read only when returning source URLs;
- the studies a doctor ordered ("doctor-decided imaging types") are never
  enumerated: the agent has to name a modality, and an empty result means
  "This examination should not be done.";
- ``Annotated image`` and ``Photograph`` modalities are never served, as
  their pixels may reveal the ground truth (lesion markers, intraoperative
  photographs);
- the case name is never sent to the agent, as the slug encodes the
  ground-truth diagnosis.
"""

from functools import wraps
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.utilities.types import Image
from mcp_types import ToolAnnotations
from pydantic import Field

from caresagentbench.constants import (
    CASE_ROOT,
    ENABLE_FINDINGS,
    ENABLE_HTTP_IMAGE,
    WORKUP_PROMPT,
)
from caresagentbench.log import get_logger
from caresagentbench.radiopaedia.localcase import CaseFolder, MedImgModality

mcp = FastMCP(
    name="medhb",
    instructions="Medical case-level resource retriever.",
)

logger = get_logger(__name__, to_file=True, to_stderr=True)


def wraperror(exc_type: type[Exception] = Exception):
    def decorate(fn):
        @wraps(fn)
        def wrapper(**kwargs):
            try:
                result = fn(**kwargs)
            except AssertionError as e:
                logger.error("ServerError", exc_info=e)
                raise exc_type("Server Error")
            except Exception as e:
                logger.warning("UnknownError", exc_info=e)
                if isinstance(e, exc_type):
                    raise
                raise exc_type(repr(e)) from e
            return result

        return wrapper

    return decorate


# 2. artifacts from each case
SERVED_MODALITIES = MedImgModality.served_modalities()
READONLY_ANNOTATION = ToolAnnotations(read_only_hint=True, idempotent_hint=True)
MODALITY_FIELD = Field(
    description=f"Imaging modality, case-insensitive; one of: {[m.value for m in SERVED_MODALITIES]!r}"
)
VIEW_FILTER_FIELD = Field(
    description=(
        "Optional view filter; case-insensitive substring of the names returned by order_exam"
    )
)
MAX_IMAGE_DIM_FIELD = Field(ge=32, le=2048, description="Max width/height per image")
MAX_IMAGES_FIELD = Field(ge=1, le=16, description="Cap on returned images")
FPS_FIELD = Field(ge=1, le=4, description="Frames per second for video")
VERDICT_FIELD = Field(
    min_length=1,
    description="Final verdict as a specific and concise diagnosis",
)
EVIDENCE_FIELD = Field(
    min_length=1,
    description="Rationale behind the verdict, justifying the conclusion",
)
# optional field
ARTIFACT_INDEX_FIELD = Field(
    ge=0, description="Index of the artifact respecting modality-view filter"
)
TIMESTAMP_FIELD = Field(ge=0, description="Timestamp in seconds for video frames")

CASES = CaseFolder.scan_cases(CASE_ROOT)
logger.warning(f"[init] num_cases={len(CASES)}")
logger.warning(f"[init] served_modalities={[m.value for m in SERVED_MODALITIES]}")
logger.warning(f"[init] image as http={ENABLE_HTTP_IMAGE}")


def get_case(caseid: int) -> CaseFolder:
    """Resolve a positional caseid with an actionable out-of-range error."""
    case = CASES.get(caseid)
    if case is None:
        raise IndexError(
            f"Unknown caseid {caseid}; valid range is 0..{len(CASES) - 1}."
        )
    return case


@mcp.resource("workup://workflow")
def workup() -> str:
    """Step-by-step diagnostic workup prompt for this case."""
    return WORKUP_PROMPT


@mcp.tool(annotations=READONLY_ANNOTATION)
@wraperror(ToolError)
def admit_patient(caseid: int) -> str:
    """Read the patient data and clinical presentation; call this first."""
    _case = get_case(caseid)
    return (
        f"# Patient data\n{_case.patient_data}\n\n# Presentation\n{_case.presentation}"
    )


@mcp.tool(annotations=READONLY_ANNOTATION)
@wraperror(ToolError)
def order_exam(
    caseid: int,
    modality: Annotated[str, MODALITY_FIELD],
) -> dict[str, int]:
    """Probe a modality: list available acquisition views/submodalities and their image counts.

    An empty result means this examination should not be done. \
    Be aware that examinations bear costs and risks, and should be ordered judiciously.
    """
    _case = get_case(caseid)
    mod = MedImgModality.from_str(modality)
    return _case.get_artifact_count(mod, None)


@mcp.tool(annotations=READONLY_ANNOTATION)
@wraperror(ToolError)
def images_from_exam(
    caseid: int,
    modality: Annotated[str, MODALITY_FIELD],
    view: Annotated[str | None, VIEW_FILTER_FIELD] = None,
    img_max_dim: Annotated[int, MAX_IMAGE_DIM_FIELD] = 512,
    max_images: Annotated[int, MAX_IMAGES_FIELD] = 1,
    fps: Annotated[int, FPS_FIELD] = 1,
) -> list[str | Image]:
    """Fetch images of a modality with an optional view filter, downscaled to fit within img_max_dim.

    ``view`` filters series by substring match. Artifacts are evenly sampled
    down to ``max_images``; videos are converted to frames at ``fps``. A text
    description precedes each selected artifact and its frames.
    With ENABLE_HTTP_IMAGE enabled, source URLs are returned without processing.
    """
    mod = MedImgModality.from_str(modality)
    return get_case(caseid).sample_artifacts_by_modality(
        mod,
        view,
        max_images,
        img_max_dim,
        fps,
        return_url=ENABLE_HTTP_IMAGE,
    )


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
@wraperror(ToolError)
def diagnose_patient(
    caseid: int,
    verdict: Annotated[str, VERDICT_FIELD],
    evidence: Annotated[str, EVIDENCE_FIELD],
) -> dict[str, str]:
    """Record the final diagnosis verdict.

    Call exactly once, when the workup is complete. Exit the workflow immediately afterward.
    """
    verdict = verdict.strip()
    evidence = evidence.strip()
    if not verdict:
        raise ToolError("The verdict must not be empty.")
    if not evidence:
        raise ToolError("The evidence must not be empty.")
    case = get_case(caseid)
    results = {
        "predicted_verdict": verdict,
        "predicted_evidence": evidence,
        "gt": case.name,
        "discussion": case.discussion,
    }
    return results


@mcp.resource(
    "resource://{caseid}/{modality}/{index}{?view,size,timestamp}",
    mime_type="text/plain" if ENABLE_HTTP_IMAGE else "image/jpeg",
)
@wraperror(ToolError)
def image(
    caseid: int,
    modality: Annotated[str, MODALITY_FIELD],
    index: Annotated[int, ARTIFACT_INDEX_FIELD],
    view: Annotated[str | None, VIEW_FILTER_FIELD] = None,
    size: Annotated[int | None, MAX_IMAGE_DIM_FIELD] = None,
    timestamp: Annotated[float | None, TIMESTAMP_FIELD] = None,
) -> bytes | str:
    """Fetch one case artifact as JPEG.

    Optionally select a view, maximum image dimension, and video timestamp.
    - `index` is 0-indexed position of the artifact within the filtered modality-view (from order_exam).
    - `size` is max width/height of the artifact.
    - `timestamp` is the frame (in seconds) to fetch, if it is a video.
    With ENABLE_HTTP_IMAGE enabled, return the unprocessed source URL instead.
    """
    mod = MedImgModality.from_str(modality)
    if ENABLE_HTTP_IMAGE:
        return get_case(caseid).fetch_artifact_url(mod, view, index)
    artifact_bytes = get_case(caseid).fetch_artifact(
        mod, view, index, max_dim=size, timestamp=timestamp, force_singleframe=True
    )
    assert not isinstance(artifact_bytes, list), (
        "Expected a single image, but got a list of frames."
    )

    return artifact_bytes


# 3. findings from each case, i.e. expert interpretation, therefore leaks ground truth.
logger.warning(f"[init] expose findings={ENABLE_FINDINGS}")
if ENABLE_FINDINGS:

    @mcp.resource(
        "case://{caseid}/findings/{modality}",
        mime_type="text/markdown",
        description="Findings of the specified modality for the case.",
    )
    def findings(caseid: int, modality: Annotated[str, MODALITY_FIELD]) -> str:
        """Return expert findings for the case's studies in the requested modality."""
        case = get_case(caseid)
        mod = MedImgModality.from_str(modality)
        return "\n\n".join(
            [study.findings for study in case.get_studies_by_modality(mod)]
        )
