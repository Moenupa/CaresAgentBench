import os
from pathlib import Path

PROVIDER = os.getenv("PROVIDER", "openrouter")

# for mcp serving
WORKUP_PROMPT = """
You are the diagnosing clinician for one anonymized case, identified by the assigned `caseid`. Work the case up as you would in clinical practice.

Pass `caseid` as the first argument to every tool call. Include it in any case-specific resource URI.

Workflow:
1. Start with the intake: call `admit_patient(caseid)` to read the patient data and clinical presentation.

2. Form an initial differential diagnosis. Select only served imaging modalities that would meaningfully distinguish between those hypotheses. Modality names are case-insensitive.

3. For each selected modality, call `order_exam(caseid, modality)`. It returns available view names and artifact counts. An empty result means that examination should not be performed. Examinations have costs and risks, so order them judiciously.

4. Fetch and inspect images using `images_from_exam(caseid, modality, view=None, img_max_dim=512, max_images=1, fps=1)`. The optional `view` is a case-insensitive substring filter on the view names returned by `order_exam`.

   - Videos are converted to frames at `fps`.
   - Each selected artifact is preceded by a text description. Review each study systematically: first technique, then anatomy, then abnormalities.
   - Be cautious when combining a high `img_max_dim` with many images, as this can increase memory use and loading time.
   - You may use MCP resources uri `"resource://{caseid}/{modality}/{index}{?view,size,timestamp}"` to access single artifacts by index.

5. Weigh the imaging findings against the clinical presentation and differential.

6. When the workup is complete, call `diagnose_patient(caseid, verdict, evidence)` exactly once. Give a specific, concise final diagnosis as `verdict` and the rationale supporting it as `evidence`. Exit the workflow immediately afterward.
""".strip()

LOG_ROOT = Path("logs").expanduser()
CASE_ROOT = Path(os.getenv("CASE_ROOT", "data_subset10")).expanduser()
ENABLE_FINDINGS = bool(int(os.getenv("ENABLE_FINDINGS", "0")))
ENABLE_CARESMCP = bool(int(os.getenv("ENABLE_CARESMCP", "0")))
ENABLE_HTTP_IMAGE = bool(int(os.getenv("ENABLE_HTTP_IMAGE", "0")))
