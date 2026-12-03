import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from ..log import get_logger
from .local import FolderABC, MedImgModality
from .localseries import SeriesFolder
from .series import SeriesSpec, StudySpec

logger = get_logger(__name__)

STUDY_REGEX = r"^study-(\d+)-([\w\s-]+)$"


@dataclass
class StudyFolder(FolderABC):
    id_: int
    suffix: str

    @property
    def case_dir(self) -> Path:
        return self.parent

    @property
    def name(self) -> str:
        # strip trailing hyphens if modality is missing
        return f"study-{self.id_}-{self.suffix}".strip("-")

    @property
    def modality(self) -> MedImgModality:
        return MedImgModality.from_str(self.suffix)

    def sanity_check(self) -> None:
        assert self.path.exists() and self.path.is_dir(), (
            f"[SANITY] Study {self.path} is not a directory"
        )

        _ = self.findings
        metadata = self.series_metadata
        series_folders = self.series

        assert len(series_folders) == len(metadata), (
            f"[SANITY] Got {len(series_folders)} series in {self.path}. Expected {len(metadata)}."
        )

        for series_folder in series_folders:
            spec = metadata.get(series_folder.id_)
            assert spec is not None, (
                f"[SANITY] Got series {series_folder.path}. Expected None."
            )
            assert series_folder.name == spec.dirname, (
                f"[SANITY] Got series name {series_folder.name}. Expected {spec.dirname}"
            )
            # Attach spec so SeriesFolder can validate image IDs
            series_folder.spec = spec
            series_folder.sanity_check()

    @property
    def series_metadata(self) -> dict[int, SeriesSpec]:
        metadata_file = self.path / "series.json"
        study_spec = StudySpec.from_path(metadata_file)
        return {s.series_id: s for s in study_spec.series}

    @classmethod
    def from_path(cls, study_dir: Path) -> "StudyFolder":
        match = re.match(STUDY_REGEX, study_dir.name)
        if match is None:
            logger.error(f"Invalid study dir: {study_dir.name}")
            raise ValueError("Invalid study directory name")

        id_ = int(match.group(1))
        obj = cls(parent=study_dir.parent, id_=id_, suffix=match.group(2))
        _ = obj.modality
        return obj

    @property
    def series(self) -> list[SeriesFolder]:
        return [SeriesFolder.from_path(p) for p in self.path.iterdir() if p.is_dir()]

    @property
    def findings(self) -> str:
        path = self.path / "findings.md"
        return path.read_text() if path.exists() else ""

    def get_url_from_id(self, image_id: int) -> str:
        """Return the manifest URL for an image ID in this study."""
        manifest = self.path / "image_urls.txt"
        for url in manifest.read_text(encoding="utf-8").splitlines():
            path_parts = [part for part in urlparse(url).path.split("/") if part]
            if len(path_parts) >= 3 and path_parts[:2] == ["images", str(image_id)]:
                return url

        raise ValueError(f"Image URL not found for image ID {image_id}.")

    def get_series_by_id(self, series_id: int) -> SeriesFolder:
        for series in self.series:
            if series.id_ == series_id:
                return series
        logger.error(f"Series with ID {series_id} not found in study {self.path}")
        raise ValueError("Series not found")
