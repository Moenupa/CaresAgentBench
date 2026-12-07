import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self

if TYPE_CHECKING:
    from matplotlib.axes import Axes


@dataclass
class View:
    mode: str
    as_of: str | None
    sort_by: str
    time_basis: str
    notes: list[str]


@dataclass
class Patient:
    sex: str
    age_at_admission: int
    age_is_estimated: bool
    age_basis: str


@dataclass
class Admission:
    source_table: str
    admittime: str
    admission_type: str
    admission_location: str
    insurance: str
    language: str
    marital_status: str
    race: str
    edregtime: str | None
    text: str


@dataclass
class Availability:
    first_known_available_at: str | None
    available_at: str | None
    unknown_availability_rows: int
    basis: str


@dataclass
class EventSource:
    table: str
    event_ids: list[str]
    detail_row_ids: list[str]
    raw_rows: int


@dataclass
class LabDetails:
    specimen_id: str


@dataclass
class MicrobiologyDetails:
    micro_specimen_id: str
    specimen_type: str


@dataclass
class MedicationDetails:
    emar_id: str
    emar_seq: str
    medication: str
    event_status: str
    event_kind: str
    recorded_time: str | None
    scheduled_time: str | None
    pharmacy_id: str | None
    poe_id: str


EventDetails = LabDetails | MicrobiologyDetails | MedicationDetails

_DETAILS_BY_KIND = {
    "lab": LabDetails,
    "microbiology": MicrobiologyDetails,
    "medication": MedicationDetails,
}


@dataclass
class Event:
    report_id: str
    kind: str
    name: str
    event_time: str | None
    event_date: str | None
    time_precision: str
    availability: Availability
    text: str
    details: EventDetails
    source: EventSource

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> Self:
        details_type = _DETAILS_BY_KIND.get(data["kind"])
        if details_type is None:
            raise ValueError("Unsupported case event kind")

        return cls(
            **(
                data
                | {
                    "availability": Availability(**data["availability"]),
                    "details": details_type(**data["details"]),
                    "source": EventSource(**data["source"]),
                }
            )  # ty: ignore[invalid-argument-type]
        )


@dataclass
class Diagnosis:
    seq_num: int
    role: str
    icd_code: str
    icd_version: int
    description: str


@dataclass
class FinalDiagnoses:
    event_time: str | None
    available_at: str | None
    source_table: str
    items: list[Diagnosis]
    text: str

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(**(data | {"items": [Diagnosis(**item) for item in data["items"]]}))  # ty: ignore[invalid-argument-type]


@dataclass
class Discharge:
    source_table: str
    dischtime: str
    discharge_location: str
    deathtime: str | None
    hospital_expire_flag: int


@dataclass
class MedicationOrderSource:
    table: str
    event_ids: list[str]
    prescription_row_ids: list[str]
    prescription_rows: int


@dataclass
class MedicationOrderContext:
    pharmacy_id: str
    medication: str | None
    text: str
    source: MedicationOrderSource

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(**(data | {"source": MedicationOrderSource(**data["source"])}))  # ty: ignore[invalid-argument-type]


@dataclass
class Retrospective:
    final_diagnoses: FinalDiagnoses
    discharge: Discharge
    medication_order_context: list[MedicationOrderContext]

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            final_diagnoses=FinalDiagnoses._from_dict(data["final_diagnoses"]),
            discharge=Discharge(**data["discharge"]),
            medication_order_context=[
                MedicationOrderContext._from_dict(order)
                for order in data["medication_order_context"]
            ],
        )


@dataclass
class TimelineRecord:
    """One timeline entry with parsed timestamp roles."""

    kind: str
    name: str
    times: dict[str, datetime]
    date_only: date | None = None


def _timeline_record(
    kind: str,
    name: str,
    timestamps: dict[str, str | None],
    *,
    date_value: str | None = None,
) -> TimelineRecord:
    """Parse ISO timestamp strings into a timeline record.

    Args:
        kind: Record category, used for colors and date-span grouping.
        name: Row label within the category.
        timestamps: Timestamp role to ISO string, in marker precedence order.
        date_value: Calendar date for date-only records without a timestamp.

    Returns:
        The record with timestamps parsed to datetimes.
    """
    return TimelineRecord(
        kind=kind,
        name=name,
        times={
            role: datetime.fromisoformat(value)
            for role, value in timestamps.items()
            if value is not None
        },
        date_only=date.fromisoformat(date_value) if date_value is not None else None,
    )


@dataclass
class Case:
    schema_version: str
    subject_id: str
    hadm_id: str
    view: View
    patient: Patient
    admission: Admission
    events: list[Event]
    retrospective: Retrospective

    @classmethod
    def from_json(cls, json_path: Path) -> Self:
        """Load a case from a UTF-8 JSON file.

        Args:
            json_path: Path to the case file.

        Returns:
            The case with nested records parsed into dataclasses.
        """
        with json_path.open(encoding="utf-8") as file:
            data = json.load(file)

        return cls(
            schema_version=data["schema_version"],
            subject_id=data["subject_id"],
            hadm_id=data["hadm_id"],
            view=View(**data["view"]),
            patient=Patient(**data["patient"]),
            admission=Admission(**data["admission"]),
            events=[Event._from_dict(event) for event in data["events"]],
            retrospective=Retrospective._from_dict(data["retrospective"]),
        )

    def decision_cutoffs(self) -> list[datetime]:
        """Generate cutoffs at admission and inpatient result availability.

        A lab or microbiology report triggers a cutoff when all included rows
        have a known availability time. Reports with the same availability
        timestamp share a cutoff.

        Returns:
            Unique cutoff timestamps in chronological order.
        """
        admitted_at = datetime.fromisoformat(self.admission.admittime)
        discharged_at = datetime.fromisoformat(self.retrospective.discharge.dischtime)
        cutoffs = {admitted_at}
        for event in self.events:
            if event.kind not in {"lab", "microbiology"}:
                continue

            availability = event.availability
            if (
                availability.available_at is None
                or availability.unknown_availability_rows
            ):
                continue

            available_at = datetime.fromisoformat(availability.available_at)
            if admitted_at <= available_at < discharged_at:
                cutoffs.add(available_at)

        return sorted(cutoffs)

    def timeline_records(self) -> list[TimelineRecord]:
        """Build every record shown on the timeline.

        Records appear in row order: hospital stay entries, clinical events
        sorted by kind and name, then retrospective medication orders.
        Timestamp roles keep insertion order, so the first role wins when
        several roles share a time.

        Returns:
            Parsed records, including date-only and untimed entries.
        """
        records: list[TimelineRecord] = []

        if self.admission.edregtime is not None:
            records.append(
                _timeline_record(
                    "Hospital stay",
                    "ED registration",
                    {"Event time": self.admission.edregtime},
                )
            )
        records.append(
            _timeline_record(
                "Hospital stay", "Admission", {"Event time": self.admission.admittime}
            )
        )
        discharge = self.retrospective.discharge
        records.append(
            _timeline_record(
                "Hospital stay", "Discharge", {"Event time": discharge.dischtime}
            )
        )
        if discharge.deathtime is not None:
            records.append(
                _timeline_record(
                    "Hospital stay", "Death", {"Event time": discharge.deathtime}
                )
            )
        diagnoses = self.retrospective.final_diagnoses
        if (
            diagnoses.items
            or diagnoses.event_time is not None
            or diagnoses.available_at is not None
        ):
            records.append(
                _timeline_record(
                    "Hospital stay",
                    f"Final diagnoses ({len(diagnoses.items)})",
                    {
                        "Event time": diagnoses.event_time,
                        "Availability proxy": diagnoses.available_at,
                    },
                )
            )

        for event in sorted(self.events, key=lambda event: (event.kind, event.name)):
            event_time = (
                event.event_time if event.time_precision == "timestamp" else None
            )
            timestamps = {
                "Event time": event_time,
                "Availability proxy": event.availability.available_at,
                "First known availability": event.availability.first_known_available_at,
            }
            if isinstance(event.details, MedicationDetails):
                timestamps["Recorded time"] = event.details.recorded_time
                timestamps["Scheduled time"] = event.details.scheduled_time
            records.append(
                _timeline_record(
                    event.kind,
                    event.name,
                    timestamps,
                    date_value=event.event_date if event_time is None else None,
                )
            )

        order_fields = {
            "Order time": "Order time",
            "Entered": "Entered time",
            "Verified": "Verified time",
            "Planned/recorded start": "Order start",
            "Planned/recorded stop (retrospective)": "Order stop",
        }
        for order in self.retrospective.medication_order_context:
            order_times: dict[str, str | None] = {}
            for line in order.text.splitlines():
                field, _, value = line.partition(": ")
                if field not in order_fields:
                    continue
                try:
                    datetime.fromisoformat(value)
                except ValueError:
                    continue  # These fields come from report text and can be missing.
                order_times[order_fields[field]] = value
            records.append(
                _timeline_record(
                    "Medication order",
                    f"Order: {order.medication or order.pharmacy_id}",
                    order_times,
                )
            )

        return records

    def plot(self, *, ax: Axes | None = None) -> Axes:
        """Plot the case timeline, including events without exact timestamps.

        Date-only events span their calendar day. Records with no date or time
        are counted in their row labels. Coincident times within a record share
        a marker, with event and availability times taking precedence.

        Args:
            ax: Axes to draw on. If omitted, create a figure sized to the rows.

        Returns:
            The axes containing the timeline.
        """
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
        import seaborn as sns
        from matplotlib.lines import Line2D
        from matplotlib.ticker import AutoMinorLocator

        rows: dict[tuple[str, str], int] = {}
        points: list[tuple[datetime, int, str, str]] = []
        delays: list[tuple[datetime, datetime, int]] = []
        dates: dict[str, list[tuple[datetime, int]]] = defaultdict(list)
        untimed: Counter[int] = Counter()

        for record in self.timeline_records():
            row = rows.setdefault((record.kind, record.name), len(rows))
            if record.date_only is not None:
                start = datetime.combine(record.date_only, datetime.min.time())
                dates[record.kind].append((start, row))
            elif not record.times:
                untimed[row] += 1

            roles: dict[datetime, str] = {}
            for role, time in record.times.items():
                roles.setdefault(time, role)

            event_time = record.times.get("Event time")
            availability_time = record.times.get("Availability proxy")
            if event_time is not None and availability_time is not None:
                if event_time == availability_time:
                    roles[event_time] = "Event and availability"
                else:
                    delays.append((event_time, availability_time, row))
            points.extend(
                (time, row, record.kind, role) for time, role in roles.items()
            )

        if ax is None:
            _, ax = plt.subplots(
                figsize=(12, max(3, len(rows) * 0.20 + 1.4)), layout="constrained"
            )

        if delays:
            starts, ends, levels = zip(*delays, strict=True)
            ax.hlines(levels, starts, ends, color="0.65", linewidth=1)

        kind_order = list(dict.fromkeys(kind for kind, _ in rows))
        colors = dict(
            zip(
                kind_order,
                sns.color_palette("colorblind", len(kind_order)),
                strict=True,
            )
        )
        for kind, spans in dates.items():
            starts, levels = zip(*spans, strict=True)
            ends = [start + timedelta(days=1) for start in starts]
            ax.hlines(levels, starts, ends, colors=colors[kind], linewidth=3)

        times, levels, kinds, time_types = zip(*points, strict=True)
        timestamp_styles: dict[str, str] = {
            "Event time": "o",
            "Availability proxy": "X",
            "Event and availability": "D",
            "First known availability": "^",
            "Recorded time": "s",
            "Scheduled time": "v",
            "Order time": "p",
            "Entered time": "P",
            "Verified time": "h",
            "Order start": ">",
            "Order stop": "<",
        }
        present_time_types = set(time_types)
        sns.scatterplot(
            data={
                "Time": times,
                "Row": levels,
                "Event kind": kinds,
                "Timestamp": time_types,
            },
            x="Time",
            y="Row",
            hue="Event kind",
            style="Timestamp",
            hue_order=kind_order,
            palette=colors,
            style_order=[
                role for role in timestamp_styles if role in present_time_types
            ],
            markers={role: marker for role, marker in timestamp_styles.items()},
            s=45,
            ax=ax,
        )
        locator = mdates.AutoDateLocator()
        ax.xaxis.set_major_locator(locator)
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))
        ax.xaxis.set_minor_locator(AutoMinorLocator(2))
        ax.set(xlabel="Time", ylabel="", ylim=(len(rows) - 0.5, -0.5))
        ax.set_yticks(
            list(rows.values()),
            [
                f"{name} ({untimed[row]} untimed)" if untimed[row] else name
                for (_, name), row in rows.items()
            ],
            fontsize=8,
        )
        ax.tick_params(axis="y", length=0, pad=3)
        ax.tick_params(axis="x", which="minor", length=0)
        ax.set_axisbelow(True)
        ax.grid(axis="x", alpha=0.25)
        ax.grid(axis="x", which="minor", alpha=0.13, linewidth=0.6)
        ax.grid(axis="y", alpha=0.08, linewidth=0.6)
        handles, labels = ax.get_legend_handles_labels()
        legend_labels = {
            "Event kind": "Record category (color)",
            "lab": "Laboratory test reports",
            "medication": "Medication administration records (eMAR)",
            "microbiology": "Microbiology reports (including cultures)",
            "Medication order": "Medication orders (retrospective)",
            "Timestamp": "Time markers and lines",
        }
        labels = [legend_labels.get(label, label) for label in labels]
        if dates:
            handles.append(Line2D([], [], color="0.35", linewidth=3))
            labels.append("Date only (bar spans the full day)")
        if delays:
            handles.append(Line2D([], [], color="0.65", linewidth=1))
            labels.append("Gap from event to estimated availability")
        ax.legend(
            handles,
            labels,
            loc="upper left",
            bbox_to_anchor=(1, 1),
            frameon=False,
            fontsize=8,
            labelspacing=0.13,
        )
        sns.despine(ax=ax, left=True)
        return ax
