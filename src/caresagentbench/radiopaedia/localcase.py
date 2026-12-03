import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from fastmcp.utilities.types import Image

from ..log import get_logger
from ..utils import evenly_sample, get_image, get_video_length
from .local import FolderABC, MedImgModality
from .localseries import SeriesFolder
from .localstudy import StudyFolder

logger = get_logger(__name__)


@dataclass
class CaseFolder(FolderABC):
    casename: str

    @property
    def name(self) -> str:
        return self.casename

    def sanity_check(self) -> None:
        assert self.path.exists() and self.path.is_dir()
        _ = self.discussion
        _ = self.license
        _ = self.patient_data
        _ = self.presentation

        assert len(self.studies) > 0
        for study_folder in self.studies:
            study_folder.sanity_check()

    @classmethod
    def from_path(cls, path: Path) -> "CaseFolder":
        assert path.exists() and path.is_dir()

        return cls(parent=path.parent, casename=path.name)

    @property
    def presentation(self) -> str:
        return (self.path / "presentation.txt").read_text()

    @property
    def patient_data(self) -> str:
        return (self.path / "patient_data.txt").read_text()

    @property
    def license(self) -> str:
        # contains license information
        return (self.path / "LICENSE").read_text()

    @property
    def discussion(self) -> str:
        # contains Ground Truth
        return (self.path / "discussion.txt").read_text()

    @property
    def studies(self) -> list[StudyFolder]:
        l = []
        for p in self.path.iterdir():
            if p.is_dir():
                try:
                    l.append(StudyFolder.from_path(p))
                except ValueError:
                    logger.info(f"Skipped study from {p}")

        return l

    def get_study_by_id(self, study_id: int) -> StudyFolder:
        for study in self.studies:
            if study.id_ == study_id:
                return study
        logger.error(f"Study not found: {study_id} not in case {self.name!r}")
        raise ValueError("Study not found")

    def get_studies_by_modality(self, modality: MedImgModality) -> list[StudyFolder]:
        return [study for study in self.studies if study.modality == modality]

    def get_series_by_modality(
        self, modality: MedImgModality, view: str | None
    ) -> list[SeriesFolder]:
        series_list = []
        if view is None:
            for study in self.get_studies_by_modality(modality):
                series_list.extend(study.series)
        else:
            token = view.strip().casefold()

            for study in self.get_studies_by_modality(modality):
                per_study_series = [
                    s for s in study.series if token in s.view_key.casefold()
                ]
                series_list.extend(per_study_series)

        return sorted(series_list, key=lambda s: s.id_)

    def get_artifact_count(
        self, modality: MedImgModality, view: str | None
    ) -> dict[str, int]:
        counts: defaultdict[str, int] = defaultdict(int)
        for s in self.get_series_by_modality(modality, view):
            # TODO: count images by extensions
            # they can be either mp4 or other extension (we naively count all non-mp4 as images)
            counts[s.view_key] += len(s.images)

        # return a dict like: view_key -> "images: X"
        return dict(counts)

    def get_artifacts_by_modality(
        self,
        modality: MedImgModality,
        view: str | None,
        n_samples: int | None = None,
    ) -> list[Path]:
        paths = [
            img
            for series in self.get_series_by_modality(modality, view)
            for img in series.images
        ]
        return evenly_sample(paths, n_samples)

    def sample_artifacts_by_modality(
        self,
        modality: MedImgModality,
        view: str | None = None,
        n_samples: int | None = None,
        img_max_dim: int = 512,
        fps: int = 2,
        return_url: bool = False,
    ) -> list[str | Image]:
        """Summarize the matching series, then return sampled artifacts."""
        series_list = self.get_series_by_modality(modality, view)
        series_artifacts = [(series, series.images) for series in series_list]
        all_paths = [path for _, paths in series_artifacts for path in paths]
        if not all_paths:
            return []

        sampled_paths = evenly_sample(all_paths, n_samples)

        artifact_positions: dict[Path, tuple[int, int, int, str]] = {}
        for series_index, (series, paths) in enumerate(series_artifacts, start=1):
            for position, path in enumerate(paths, start=1):
                artifact_positions[path] = (
                    series_index,
                    position,
                    len(paths),
                    series.view_key,
                )

        summary = f"Modality: {modality.value}. "
        if view is not None:
            summary += f" View filter: {view!r}."
        if len(sampled_paths) < len(all_paths):
            summary += f" Returning {len(sampled_paths)}/{len(all_paths)} artifacts."

        results: list[str | Image] = [summary]

        for path in sampled_paths:
            series_index, position, series_count, view_key = artifact_positions[path]
            description = (
                f"Series {series_index}, view {view_key!r}: "
                f"artifact {position} of {series_count}"
            )

            if return_url:
                results.append(description)
                results.append(
                    self.fetch_artifact_url(
                        modality, view, all_paths.index(path), artifacts=all_paths
                    )
                )
                continue

            artifact = get_image(path, img_max_dim, fps)
            if isinstance(artifact, list):
                duration = get_video_length(path)
                results.append(
                    f"{description} (video, {duration:g} seconds, {fps} fps). "
                    f"Resized to fit within {img_max_dim} pixels."
                )
                results.extend(Image(data=frame, format="jpeg") for frame in artifact)
            else:
                results.append(
                    f"{description} (image). Resized to fit within {img_max_dim} pixels."
                )
                results.append(Image(data=artifact, format="jpeg"))
        return results

    def fetch_artifact(
        self,
        modality: MedImgModality,
        view: str | None,
        index: int,
        *,
        max_dim: int | None = None,
        fps: int = 2,
        timestamp: float | None = None,
        force_singleframe: bool = False,
    ) -> bytes | list[bytes]:
        artifacts = self.get_artifacts_by_modality(modality, view)
        if index >= len(artifacts) or index < 0:
            raise IndexError(
                f"Artifact index {index} out of range [0,{len(artifacts)})"
                f" for modality={modality.value}, view={view!r}."
            )

        artifact = artifacts[index]
        result = get_image(artifact, max_dim, fps=fps, framesec=timestamp)
        # if artifact == video, enforce single frame by using timestamp
        if force_singleframe and isinstance(result, list):
            if timestamp is None:
                raise ValueError(
                    "Expected a frame timestamp for video artifact."
                    f" Range: [0,{get_video_length(artifact):g}]"
                )

            assert result, (
                f"Requested {artifact!r}(timestamp={timestamp}) but no frames returned."
            )
            return result[0]
        return result

    def fetch_artifact_url(
        self,
        modality: MedImgModality,
        view: str | None,
        index: int,
        *,
        artifacts: list[Path] | None = None,
    ) -> str:
        """Return the source URL for one artifact from its study manifest.

        This function bypasses all local work and directly returns the raw artifact URL.
        """
        artifacts = artifacts or self.get_artifacts_by_modality(modality, view)
        if index >= len(artifacts) or index < 0:
            raise IndexError(
                f"Artifact index {index} out of range [0,{len(artifacts)})"
                f" for modality={modality.value}, view={view!r}."
            )

        artifact = artifacts[index]
        study = StudyFolder.from_path(artifact.parents[1])
        image_id = int(artifact.stem.rsplit("-", maxsplit=1)[-1])
        return study.get_url_from_id(image_id)

    @staticmethod
    def scan_cases(root: Path, offset: int = 0) -> "dict[int, CaseFolder]":
        """Index case directories under ``caseroot`` into positional case IDs."""
        cases = {}

        # Only directories are cases, so caseids stay contiguous even when the
        # root also contains stray files.
        case_dirs = sorted(p for p in root.iterdir() if p.is_dir())

        for pos, case_dir in enumerate(case_dirs, start=offset):
            case = CaseFolder(root, case_dir.name)
            cases[pos] = case

            # Full case inventory (incl. guarded modalities) for hindsight.
            if pos < 5:
                logger.info(
                    {
                        modality.value: [
                            {"id": s.id_, "view": s.view, "images": len(s.images)}
                            for s in case.get_series_by_modality(modality, None)
                        ]
                        for modality in MedImgModality
                    }
                )

        if not cases:
            print(f"No cases found in {root}.", file=sys.stderr)
            sys.exit(1)

        return cases

    @staticmethod
    def check_cases(paths: list[Path]) -> list[tuple[str, bool, str]]:
        """Run sanity checks on case directories.

        Returns a list of ``(case_name, passed, message)`` tuples. The message
        never carries error details (which could leak ground truth); they are
        logged instead.
        """
        from collections import Counter

        results: list[tuple[str, bool, str]] = []
        for path in paths:
            try:
                case = CaseFolder.from_path(path)
                case.sanity_check()
                n_studies = len(case.studies)
                n_series = sum(len(s.series) for s in case.studies)
                c = Counter(s.modality.value for s in case.studies)
                most_common_count = c.most_common()[0] if c else ("N/A", 0)
                if most_common_count[-1] <= 1:
                    most_common_count = None
                else:
                    most_common_count = "@".join(str(x) for x in most_common_count)
                results.append(
                    (
                        case.name,
                        True,
                        f"studies={n_studies}, series={n_series}, {most_common_count or ''}",
                    )
                )
            except Exception as e:
                logger.error(f"Failed to sanity check case {path.name!r}", exc_info=e)
                results.append((path.name, False, repr(e)))
        return results
