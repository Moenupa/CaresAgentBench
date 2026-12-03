import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from pathlib import Path


@dataclass
class FolderABC(ABC):
    parent: Path

    @property
    @abstractmethod
    def name(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def sanity_check(self) -> None:
        raise NotImplementedError

    @property
    def path(self) -> Path:
        return self.parent / self.name


class MedImgModality(StrEnum):
    # expert-annotated image
    ANNOTATED_IMAGE = "AnnotatedImage"
    # photograph could from surgury
    PHOTOGRAPH = "Photograph"

    # 10 medical imaging modalities, checked, no significant leak
    CT = "ct"
    DSA = "dsa"
    FLUOROSCOPY = "Fluoroscopy"
    ILLUSTRATION = "Illustration"
    MAMMOGRAPHY = "mammography"
    MRI = "mri"
    NUCLEAR_MEDICINE = "NuclearMedicine"
    PATHOLOGY = "pathology"
    ULTRASOUND = "ultrasound"
    X_RAY = "x-ray"

    @classmethod
    def from_str(
        cls, s: str, whitelist: "list[MedImgModality] | None" = None
    ) -> "MedImgModality":
        whitelist = whitelist or MedImgModality.served_modalities()

        token = s.strip().casefold()
        for member in cls:
            if MedImgModality.matches(member, token) and member in whitelist:
                return member
        raise ValueError(
            f"Unknown modality {s!r}. Expected one of: {[i.value for i in whitelist]!r}"
        )

    @staticmethod
    def matches(mod: "MedImgModality", other: str) -> bool:
        # 1. remove any space from 'other'
        # 2. case insensitive
        # 3. ignore '-' and '_'
        # 4. use re to match them.
        return re.sub(r"[-_]", "", mod.value.casefold()) == re.sub(
            r"[-_\s]", "", other.casefold()
        )

    @staticmethod
    @cache
    def served_modalities() -> list["MedImgModality"]:
        selected_mods = os.getenv("MOD")
        if selected_mods is None or not selected_mods.strip():
            # return all
            served = [member for member in MedImgModality]
        else:
            served = [MedImgModality(m) for m in selected_mods.split(",") if m]
        return served


if __name__ == "__main__":
    MedImgModality.served_modalities()
    MedImgModality.served_modalities()
    MedImgModality.served_modalities()
