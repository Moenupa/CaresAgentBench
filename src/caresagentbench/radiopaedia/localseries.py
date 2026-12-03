import re
from dataclasses import dataclass
from pathlib import Path

from ..log import get_logger
from .local import FolderABC
from .series import SeriesSpec

logger = get_logger(__name__)


SERIES_REGEX = r"^(\d+)(?:-([\w-]+))?$"
IMAGE_REGEX = r"^(\d{4})-(\d+)\.\w+$"


def _parse_image_filename(filename: str) -> tuple[int, int] | None:
    """Parse a ``{position:04d}-{image_id}.{ext}`` filename.

    Returns ``(position, image_id)`` or ``None`` if the filename does not
    match the expected pattern.
    """
    m = re.match(IMAGE_REGEX, filename)
    if m is None:
        return None
    return int(m.group(1)), int(m.group(2))


@dataclass
class SeriesFolder(FolderABC):
    id_: int
    view: str
    spec: SeriesSpec | None = None

    @property
    def name(self) -> str:
        # strip trailing hyphen if the view is missing
        return f"{self.id_}-{self.view or ''}".strip("-")

    def sanity_check(self) -> None:
        assert self.path.exists() and self.path.is_dir(), (
            f"[SANITY] Series {self.path} is not a directory"
        )
        assert self.images, f"[SANITY] Series {self.path!r} has no images"
        assert self.spec, f"[SANITY] Series {self.path!r} has no spec"

        expected_ids: list[int] = self.spec.image_ids
        # id(position) = first + position, so first = anchor - position
        first: int | None = (
            self.spec.anchor_image_id - self.spec.position
            if self.spec.anchor_image_id is not None
            else None
        )
        actual_ids: list[int] = []
        for each_file in self.images:
            parsed = _parse_image_filename(each_file.name)
            assert parsed is not None, f"[SANITY] Invalid image filename: {each_file!r}"
            position, image_id = parsed
            assert first is None or position == image_id - first, (
                f"[SANITY] Got {each_file!r}. Expected position={position}."
            )
            actual_ids.append(image_id)

        if actual_ids != expected_ids:
            raise AssertionError(
                f"[SANITY] Series {self.id_}:"
                f" missing={len(set(expected_ids) - set(actual_ids))},"
                f" extra={len(set(actual_ids) - set(expected_ids))}"
            )

    @property
    def view_key(self) -> str:
        return self.view or f"series-{self.id_}"

    @property
    def images(self) -> list[Path]:
        matching: list[Path] = []
        for p in self.path.iterdir():
            if not p.is_file():
                continue
            parsed = _parse_image_filename(p.name)
            if parsed is None:
                continue
            if self.spec is not None:
                _position, image_id = parsed
                if image_id not in self.spec.image_ids:
                    continue
            matching.append(p)
        return sorted(matching)

    @classmethod
    def from_path(cls, path: Path) -> "SeriesFolder":
        """Create a SeriesFolder instance from a directory path."""
        # use regex to match path.name
        key_match = re.match(SERIES_REGEX, path.name)
        if not key_match:
            raise ValueError(f"Path {path} does not match series folder pattern")
        series_id, view = key_match.groups()
        return cls(path.parent, id_=int(series_id), view=view)
