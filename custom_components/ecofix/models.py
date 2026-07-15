"""Data models and price calculations for Ecofix."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo


@dataclass(frozen=True, slots=True)
class EcofixAuthSession:
    """An Ecofix Serverpod session returned after Firebase authentication."""

    user_id: str
    key_id: int
    key: str

    @property
    def token(self) -> str:
        """Return the token format expected by Serverpod."""
        return f"{self.key_id}:{self.key}"


@dataclass(frozen=True, slots=True)
class EcofixProject:
    """One Ecofix electricity delivery project."""

    project_id: int
    reference: str
    gsrn: str
    product_name: str
    address: str
    status: str
    is_dynamic: bool
    start: datetime | None
    rate_card_group_id: int | None

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> EcofixProject | None:
        """Parse a project, ignoring entries without a single usable GSRN."""
        gsrn = str(raw.get("connectionpointGsrns") or "").strip()
        if not (len(gsrn) == 18 and gsrn.isdigit()):
            return None

        address = raw.get("address") or {}
        street_line = " ".join(
            part
            for part in (
                str(address.get("street") or "").strip(),
                str(address.get("streetNumber") or "").strip(),
                str(address.get("busNumber") or "").strip(),
            )
            if part
        )
        city_line = " ".join(
            part
            for part in (
                str(address.get("zipCode") or "").strip(),
                str(address.get("city") or "").strip(),
            )
            if part
        )
        address_label = ", ".join(part for part in (street_line, city_line) if part)

        product_type = raw.get("productType") or {}
        product_name = str(
            product_type.get("en")
            or product_type.get("nl")
            or product_type.get("fr")
            or "Ecofix"
        ).strip()

        try:
            project_id = int(raw["id"])
        except (KeyError, TypeError, ValueError):
            return None

        start: datetime | None = None
        if raw_start := raw.get("startDate"):
            try:
                parsed_start = datetime.fromisoformat(
                    str(raw_start).replace("Z", "+00:00")
                )
                if parsed_start.tzinfo is not None:
                    start = parsed_start.astimezone(UTC)
            except ValueError:
                pass

        try:
            rate_card_group_id = int(raw["rateCardGroupId"])
        except (KeyError, TypeError, ValueError):
            rate_card_group_id = None

        return cls(
            project_id=project_id,
            reference=str(raw.get("reference") or ""),
            gsrn=gsrn,
            product_name=product_name,
            address=address_label or f"Delivery point ending {gsrn[-4:]}",
            status=str(raw.get("projectStatus") or ""),
            is_dynamic=bool(raw.get("isDynamic")),
            start=start,
            rate_card_group_id=rate_card_group_id,
        )

    @property
    def selectable(self) -> bool:
        """Return whether this is an active dynamic-price project."""
        return self.is_dynamic and self.status.lower() == "activated"


@dataclass(frozen=True, slots=True)
class PricePoint:
    """One quarter-hour Ecofix price."""

    start: datetime
    price: Decimal

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> PricePoint:
        """Parse an API price point and require an aware timestamp."""
        timestamp = str(raw["time"])
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("Ecofix returned a timezone-naive price timestamp")
        return cls(
            start=parsed.astimezone(UTC),
            price=Decimal(str(raw["price"])),
        )


@dataclass(frozen=True, slots=True)
class PriceWindow:
    """A consecutive price window."""

    start: datetime
    end: datetime
    average: Decimal


@dataclass(frozen=True, slots=True)
class MeasurementPoint:
    """One timestamped Ecofix measurement or cost value."""

    start: datetime
    value: Decimal

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> MeasurementPoint:
        """Parse a timestamped decimal value."""
        parsed = datetime.fromisoformat(str(raw["time"]).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("Ecofix returned a timezone-naive measurement")
        return cls(
            start=parsed.astimezone(UTC),
            value=Decimal(str(raw["value"])),
        )


@dataclass(frozen=True, slots=True)
class EnergySeries:
    """Energy quantity, billed value, and interval measurements."""

    total: Decimal
    price: Decimal
    values: tuple[MeasurementPoint, ...]

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> EnergySeries:
        """Parse an Ecofix consumption or injection series."""
        return cls(
            total=Decimal(str(raw.get("total") or 0)),
            price=Decimal(str(raw.get("price") or 0)),
            values=tuple(
                MeasurementPoint.from_dict(item)
                for item in raw.get("values", [])
                if isinstance(item, dict)
            ),
        )


@dataclass(frozen=True, slots=True)
class MeterData:
    """Consumption, injection, and net cost for one requested period."""

    aggregation: str
    period_start: datetime | None
    period_end: datetime | None
    is_estimated: bool
    cost_values: tuple[MeasurementPoint, ...]
    consumption: EnergySeries
    injection: EnergySeries

    @classmethod
    def from_dict(
        cls,
        raw: dict[str, Any],
        *,
        period_start: datetime | None = None,
        period_end: datetime | None = None,
    ) -> MeterData:
        """Parse a meter-data response."""
        cost = raw.get("cost") or {}
        return cls(
            aggregation=str(raw.get("aggregation") or ""),
            period_start=period_start,
            period_end=period_end,
            is_estimated=bool(cost.get("isEstimated")),
            cost_values=tuple(
                MeasurementPoint.from_dict(item)
                for item in cost.get("values", [])
                if isinstance(item, dict)
            ),
            consumption=EnergySeries.from_dict(raw.get("consumption") or {}),
            injection=EnergySeries.from_dict(raw.get("injection") or {}),
        )

    @property
    def net_cost(self) -> Decimal:
        """Return consumption cost after the injection credit."""
        return self.consumption.price + self.injection.price


@dataclass(frozen=True, slots=True)
class MonthlyCostInfo:
    """Ecofix month-to-date and expected monthly cost summary."""

    actual: Decimal
    expected: Decimal
    difference_absolute: Decimal
    difference_percentage: Decimal

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> MonthlyCostInfo:
        """Parse monthly cost information."""
        return cls(
            actual=Decimal(str(raw.get("actualCosts") or 0)),
            expected=Decimal(str(raw.get("expectedCosts") or 0)),
            difference_absolute=Decimal(str(raw.get("differenceAbsolute") or 0)),
            difference_percentage=Decimal(str(raw.get("differencePercentage") or 0)),
        )


@dataclass(frozen=True, slots=True)
class PeakPowerPoint:
    """One monthly Ecofix peak-power result."""

    start: datetime
    end: datetime
    quantity: Decimal
    peak_type: str

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> PeakPowerPoint:
        """Parse a peak-power record."""
        start = datetime.fromisoformat(str(raw["fromUtc"]).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(raw["toUtc"]).replace("Z", "+00:00"))
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("Ecofix returned a timezone-naive peak period")
        return cls(
            start=start.astimezone(UTC),
            end=end.astimezone(UTC),
            quantity=Decimal(str(raw["quantity"])),
            peak_type=str(raw.get("peakPowerType") or ""),
        )


@dataclass(frozen=True, slots=True)
class EcofixPriceData:
    """All price and account data shared by Ecofix entities."""

    personal: tuple[PricePoint, ...]
    public: tuple[PricePoint, ...]
    meter_latest_day: MeterData | None = None
    monthly_cost: MonthlyCostInfo | None = None
    peak_power: tuple[PeakPowerPoint, ...] = ()


def local_midnight_utc(day: date, timezone: ZoneInfo) -> datetime:
    """Convert local midnight for an Ecofix calendar day to UTC."""
    return datetime.combine(day, time.min, tzinfo=timezone).astimezone(UTC)


def points_for_local_day(
    points: tuple[PricePoint, ...], day: date, timezone: ZoneInfo
) -> tuple[PricePoint, ...]:
    """Return points whose starts belong to a local calendar day."""
    return tuple(
        point for point in points if point.start.astimezone(timezone).date() == day
    )


def point_at(points: tuple[PricePoint, ...], when: datetime) -> PricePoint | None:
    """Return the point covering an aware instant."""
    when_utc = when.astimezone(UTC)
    for index, point in enumerate(points):
        end = (
            points[index + 1].start
            if index + 1 < len(points)
            else point.start + timedelta(minutes=15)
        )
        if point.start <= when_utc < end:
            return point
    return None


def next_point(points: tuple[PricePoint, ...], when: datetime) -> PricePoint | None:
    """Return the first price starting after an aware instant."""
    when_utc = when.astimezone(UTC)
    return next((point for point in points if point.start > when_utc), None)


def average_price(points: tuple[PricePoint, ...]) -> Decimal | None:
    """Return an unrounded arithmetic mean."""
    if not points:
        return None
    return sum((point.price for point in points), Decimal(0)) / Decimal(len(points))


def cheapest_window(
    points: tuple[PricePoint, ...], slots: int = 4
) -> PriceWindow | None:
    """Return the cheapest consecutive quarter-hour window."""
    if len(points) < slots:
        return None

    best: PriceWindow | None = None
    expected_step = timedelta(minutes=15)
    for index in range(len(points) - slots + 1):
        candidate = points[index : index + slots]
        if any(
            candidate[offset].start - candidate[offset - 1].start != expected_step
            for offset in range(1, len(candidate))
        ):
            continue
        average = average_price(candidate)
        if average is None:
            continue
        window = PriceWindow(
            start=candidate[0].start,
            end=candidate[-1].start + expected_step,
            average=average,
        )
        if best is None or window.average < best.average:
            best = window
    return best


def deduplicate_points(points: list[PricePoint]) -> tuple[PricePoint, ...]:
    """Sort price points and keep the last value for duplicate timestamps."""
    by_start = {point.start: point for point in points}
    return tuple(by_start[start] for start in sorted(by_start))
