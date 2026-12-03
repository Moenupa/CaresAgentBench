"""Series layouts of Radiopaedia case studies.

A case contains one or a few studies; each study contains one or a few
series, and each series is a stack of image slices, a single image, or a
video. The layout is parsed from a standalone study page (see study.py)
and cached as series.json inside the study's section directory.
"""

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


@dataclass
class SeriesSpec:
    """One image series of a case study.

    Slice image ids are contiguous per series: id(position) = first + position,
    so first = anchor_image_id - position and the full id range follows from
    the scrollbar count. Single images have count=1; video series have
    video=True, count=1, and their mp4 URL and poster image id are filled in
    from the live viewer (video_url, anchor_image_id).
    """

    series_id: int
    caption: str
    count: int  # total number of slices
    position: int  # slice index of anchor_image_id when parsed
    anchor_image_id: int | None  # image id displayed at `position`
    video: bool = False
    video_url: str | None = None  # mp4 URL for video series

    @property
    def image_ids(self) -> list[int]:
        if self.anchor_image_id is None:
            return []
        first = self.anchor_image_id - self.position
        return list(range(first, first + self.count))

    @property
    def dirname(self) -> str:
        slug = slugify(self.caption)
        return f"{self.series_id}-{slug}" if slug else str(self.series_id)


@dataclass
class StudySpec:
    """Series layout of one case-study section, as parsed from its study page."""

    study_id: str
    modality: str | None
    series: list[SeriesSpec] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict) -> "StudySpec":
        return cls(
            study_id=data["study_id"],
            modality=data["modality"],
            series=[SeriesSpec(**series) for series in data["series"]],
        )

    @classmethod
    def from_path(cls, path: Path) -> "StudySpec":
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def dump_to(self, path: Path) -> None:
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
