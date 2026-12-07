"""Schedule forward-only releases of case records for agent replay.

A replay exposes a case in the order a clinician could have seen it: a record
becomes available at its documented availability time and is released exactly
once, at the first replay step at or after that time. Additional decision
steps are read from a ``<case file>.timestamps`` sidecar.
"""

import re
from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from typing import Self

from .caseparser import (
    Case,
    Event,
    MedicationDetails,
    MedicationOrderContext,
)

IDENTIFIER_PREFIXES = (
    "Exam ID:",
    "Parent exam ID:",
    "Event ID:",
    "Pharmacy record ID:",
    "Order record ID:",
    "- Pharmacy record ID:",
)
RETROSPECTIVE_ORDER_PREFIXES = (
    "Planned/recorded stop (retrospective):",
    "Exported status (retrospective):",
)
INLINE_SOURCE_IDS = re.compile(
    r" \| Specimen ID: \d+| \[emar_detail:row:\d+\]| \[prescriptions:row:\d+\]"
)
ADMINISTERED_STATUSES = frozenset({"Administered", "Delayed Administered"})
DECISION_TIME_SUFFIX = ".timestamps"


@dataclass(frozen=True)
class Presentation:
    """Patient and admission information shown at the start of a replay."""

    sex: str
    age_at_admission: int
    age_is_estimated: bool
    admitted_at: str
    admission_type: str
    admission_location: str
    text: str

    @classmethod
    def from_case(cls, case: Case) -> Self:
        """Build the presentation from the parsed patient and admission.

        Args:
            case: Parsed case JSON.

        Returns:
            The presentation payload, with its leading patient banner removed.
        """
        admission = case.admission
        return cls(
            sex=case.patient.sex,
            age_at_admission=case.patient.age_at_admission,
            age_is_estimated=case.patient.age_is_estimated,
            admitted_at=_timestamp(admission.admittime).isoformat(),
            admission_type=admission.admission_type,
            admission_location=admission.admission_location,
            text=_presentation_text(admission.text),
        )


@dataclass(frozen=True)
class Record:
    """A clinical record released to the agent, with a case-local reference."""

    report_id: str
    kind: str
    name: str
    event_time: str
    available_at: str
    medication_status: str | None
    medication: str | None
    text: str


@dataclass(frozen=True)
class Report:
    """A case event eligible for release on the replay clock."""

    event_time: datetime
    release_at: datetime
    kind: str
    name: str
    text: str
    medication_status: str | None
    medication: str | None

    @classmethod
    def from_event(cls, event: Event) -> Self | None:
        """Build a releasable report, or return None when timing is unknown.

        Args:
            event: One parsed case event.

        Returns:
            The report with source identifiers stripped, or None when the
            event has no exact timestamp or complete availability evidence.
        """
        availability = event.availability
        if (
            event.time_precision != "timestamp"
            or event.event_time is None
            or availability.available_at is None
            or availability.unknown_availability_rows != 0
        ):
            return None

        event_time = _timestamp(event.event_time)
        medication = (
            event.details if isinstance(event.details, MedicationDetails) else None
        )
        return cls(
            event_time=event_time,
            release_at=max(event_time, _timestamp(availability.available_at)),
            kind=event.kind,
            name=event.name,
            text=_record_text(event.text),
            medication_status=medication.event_status if medication else None,
            medication=(medication.medication or event.name) if medication else None,
        )

    def as_record(self, index: int) -> Record:
        """Return the public record for this report at a release position.

        Args:
            index: Zero-based position among all released reports.

        Returns:
            The record with ISO timestamps and a case-local report ID.
        """
        return Record(
            report_id=f"r{index + 1}",
            kind=self.kind,
            name=self.name,
            event_time=self.event_time.isoformat(),
            available_at=self.release_at.isoformat(),
            medication_status=self.medication_status,
            medication=self.medication,
            text=self.text,
        )


@dataclass(frozen=True)
class Order:
    """A documented medication order placed at a decision time."""

    pharmacy_id: str
    medication: str | None
    order_time: datetime
    text: str

    @classmethod
    def from_context(cls, context: MedicationOrderContext) -> Self | None:
        """Build an order from its retrospective pharmacy record.

        Args:
            context: One parsed medication-order context.

        Returns:
            The order with source identifiers stripped, or None when the
            record has no parsable order-placement time.

        Raises:
            ValueError: If the order time is malformed or timezone-aware.
        """
        order_time = _order_time(context)
        if order_time is None:
            return None
        return cls(
            pharmacy_id=context.pharmacy_id,
            medication=context.medication,
            order_time=order_time,
            text=_order_text(context.text),
        )

    def as_record(self, index: int) -> Record:
        """Return the public ground-truth record for this order.

        Args:
            index: Zero-based position among all parsed orders.

        Returns:
            The order with ISO timestamps and a case-local order ID.
        """
        return Record(
            report_id=f"o{index + 1}",
            kind="medication_order",
            name=self.medication or f"Pharmacy record {self.pharmacy_id}",
            event_time=self.order_time.isoformat(),
            available_at=self.order_time.isoformat(),
            medication_status="Ordered",
            medication=self.medication,
            text=self.text,
        )


@dataclass(frozen=True)
class Replay:
    """Release-ordered reports and exclusive report boundaries per step."""

    presentation: Presentation
    times: tuple[datetime, ...]
    reports: tuple[Report, ...]
    ends: tuple[int, ...]
    orders: tuple[Order, ...] = ()

    @classmethod
    def from_json(cls, path: Path) -> Self:
        """Schedule one replay step per distinct release timestamp.

        Reports already available at admission form the initial step.
        Additional checkpoints apply only when they fall within the admission.
        Retrospective medication orders are kept separately for ground truth.

        Args:
            case: Parsed case JSON.
            checkpoints: Additional ISO 8601 decision times.

        Returns:
            The replay with synchronized step times and report boundaries.
        """
        case = Case.from_json(path)
        checkpoints = {value.isoformat() for value in load_checkpoints(path)}

        admitted_at = _timestamp(case.admission.admittime)
        discharged_at = _timestamp(case.retrospective.discharge.dischtime)
        if discharged_at <= admitted_at:
            raise ValueError("Discharge must occur after admission.")

        extra_times = tuple(_timestamp(value) for value in checkpoints)
        if any(current >= following for current, following in pairwise(extra_times)):
            raise ValueError("Checkpoints must increase strictly.")

        reports = [
            report
            for event in case.events
            if (report := Report.from_event(event)) is not None
        ]
        reports.sort(key=lambda report: (report.release_at, report.event_time))
        orders = tuple(
            sorted(
                (
                    order
                    for context in case.retrospective.medication_order_context
                    if (order := Order.from_context(context)) is not None
                ),
                key=lambda order: (order.order_time, order.pharmacy_id),
            )
        )
        release_times = [report.release_at for report in reports]
        times = tuple(
            sorted(
                {
                    admitted_at,
                    discharged_at,
                    *(
                        time
                        for time in extra_times
                        if admitted_at < time < discharged_at
                    ),
                    *(
                        time
                        for time in release_times
                        if admitted_at < time < discharged_at
                    ),
                }
            )
        )
        ends = tuple(bisect_right(release_times, time) for time in times)
        return cls(
            presentation=Presentation.from_case(case),
            times=times,
            reports=tuple(reports[: ends[-1]]),
            ends=ends,
            orders=orders,
        )

    def new_records(self, step: int) -> tuple[Record, ...]:
        """Return the records becoming available at this step.

        Args:
            step: Zero-based replay step.

        Returns:
            Records released after the previous step and by this one.
        """
        start = self.ends[step - 1] if step else 0
        end = self.ends[step]
        return tuple(
            report.as_record(index)
            for index, report in enumerate(self.reports[start:end], start=start)
        )

    def orders_at(self, step: int) -> tuple[Record, ...]:
        """Return medication orders placed at this replay step.

        These are the documented decisions made at a manual decision point;
        they are ground truth, not records released to the agent.

        Args:
            step: Zero-based replay step being answered.

        Returns:
            The orders whose placement time equals the step time, with
            case-local order IDs.
        """
        when = self.times[step]
        return tuple(
            order.as_record(index)
            for index, order in enumerate(self.orders)
            if order.order_time == when
        )


def load_checkpoints(path: Path) -> list[datetime]:
    """Load manually specified decision times beside a case file.

    The sidecar file is named ``<case file name>.timestamps``. Each non-blank
    line holds one ISO 8601 timestamp without a timezone; lines starting with
    ``#`` are comments. Entries may be unordered or duplicated.

    Args:
        path: Path to the admission case JSON file.

    Returns:
        The decision times in file order, or an empty tuple when there is no
        sidecar file.

    Raises:
        ValueError: If a line is not a timestamp without a timezone.
    """
    sidecar = path.with_suffix(path.suffix + DECISION_TIME_SUFFIX)
    if not sidecar.is_file():
        raise ValueError(f"Empty: {sidecar}")

    values = []
    for line in sidecar.read_text().split():
        value = line.strip()
        if not value or value.startswith("#"):
            continue

        values.append(_timestamp(value))
    return sorted(values)


def _timestamp(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value)
    if timestamp.tzinfo is not None:
        raise ValueError("Use MIMIC timestamps without a timezone.")
    return timestamp


def _order_time(context: MedicationOrderContext) -> datetime | None:
    """Return the order-placement time from a pharmacy record's text.

    Args:
        context: One parsed medication-order context.

    Returns:
        The parsed order time, or None when the record has no order-time field.

    Raises:
        ValueError: If the order-time field is malformed or timezone-aware.
    """
    for line in context.text.splitlines():
        field, separator, value = line.partition(": ")
        if field != "Order time" or not separator:
            continue
        try:
            return _timestamp(value)
        except ValueError as error:
            raise ValueError(
                f"Invalid order time in pharmacy record {context.pharmacy_id}: "
                f"{value!r}"
            ) from error
    return None


def _presentation_text(text: str) -> str:
    return re.sub(r"^Patient [^\n]+\n", "", text)


def _record_text(text: str) -> str:
    return "\n".join(
        INLINE_SOURCE_IDS.sub("", line)
        for line in text.splitlines()
        if not line.lstrip().startswith(IDENTIFIER_PREFIXES)
    )


def _order_text(text: str) -> str:
    """Strip source IDs and retrospective outcome fields from an order."""
    return "\n".join(
        line
        for line in _record_text(text).splitlines()
        if not line.lstrip().startswith(RETROSPECTIVE_ORDER_PREFIXES)
    )
