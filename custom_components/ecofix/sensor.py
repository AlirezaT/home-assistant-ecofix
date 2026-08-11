"""Sensor platform for Ecofix prices."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import EcofixConfigEntry
from .const import (
    ATTR_PRICES,
    ATTR_SOURCE,
    CONF_GSRN,
    CONF_PRODUCT_NAME,
    CURRENCY,
    DOMAIN,
    ENERGY_UNIT,
    INJECTION_MULTIPLIER,
    INJECTION_OFFSET,
    INJECTION_RATE_CARD_MONTH,
    PORTAL_URL,
    PRICE_UNIT,
    RESIDENTIAL_VAT_MULTIPLIER,
    SOURCE_CONTRACT_FORMULA,
    SOURCE_PERSONAL,
    SOURCE_PUBLIC,
)
from .coordinator import EcofixCoordinator
from .models import (
    EcofixPriceData,
    PricePoint,
    average_price,
    cheapest_window,
    effective_personal_points,
    is_contract_formula_point,
    next_point,
    point_at,
    points_for_local_day,
)

ValueFn = Callable[[EcofixPriceData, datetime, ZoneInfo], Any]
AttributesFn = Callable[[EcofixPriceData, datetime, ZoneInfo], dict[str, Any]]

_INJECTION_MULTIPLIER = Decimal(INJECTION_MULTIPLIER)
_INJECTION_OFFSET = Decimal(INJECTION_OFFSET)
_VAT_MULTIPLIER = Decimal(RESIDENTIAL_VAT_MULTIPLIER)


@dataclass(frozen=True, kw_only=True)
class EcofixSensorEntityDescription(SensorEntityDescription):
    """Describe an Ecofix price sensor."""

    value_fn: ValueFn
    object_id: str | None = None
    attributes_fn: AttributesFn = lambda _data, _now, _timezone: {}


def _local_day(now: datetime, timezone: ZoneInfo, offset: int = 0) -> date:
    return now.astimezone(timezone).date() + timedelta(days=offset)


def _day_points(
    data: EcofixPriceData,
    now: datetime,
    timezone: ZoneInfo,
    offset: int = 0,
) -> tuple[PricePoint, ...]:
    return points_for_local_day(
        effective_personal_points(data),
        _local_day(now, timezone, offset),
        timezone,
    )


def _minimum(
    data: EcofixPriceData, now: datetime, timezone: ZoneInfo, offset: int
) -> Decimal | None:
    points = _day_points(data, now, timezone, offset)
    return min((point.price for point in points), default=None)


def _maximum(
    data: EcofixPriceData, now: datetime, timezone: ZoneInfo, offset: int
) -> Decimal | None:
    points = _day_points(data, now, timezone, offset)
    return max((point.price for point in points), default=None)


def _average(
    data: EcofixPriceData, now: datetime, timezone: ZoneInfo, offset: int
) -> Decimal | None:
    return average_price(_day_points(data, now, timezone, offset))


def _current_personal(
    data: EcofixPriceData, now: datetime, _timezone: ZoneInfo
) -> Decimal | None:
    point = point_at(effective_personal_points(data), now)
    return point.price if point else None


def _current_public(
    data: EcofixPriceData, now: datetime, _timezone: ZoneInfo
) -> Decimal | None:
    point = point_at(data.public, now)
    return point.price if point else None


def _injection_price(raw_market_price: Decimal) -> Decimal:
    """Calculate residential injection compensation including 6% VAT."""
    return (
        raw_market_price * _INJECTION_MULTIPLIER + _INJECTION_OFFSET
    ) * _VAT_MULTIPLIER


def _current_injection(
    data: EcofixPriceData, now: datetime, _timezone: ZoneInfo
) -> Decimal | None:
    point = point_at(data.public, now)
    return _injection_price(point.price) if point else None


def _next_personal(
    data: EcofixPriceData, now: datetime, _timezone: ZoneInfo
) -> Decimal | None:
    point = next_point(effective_personal_points(data), now)
    return point.price if point else None


def _api_personal_price_metadata() -> dict[str, Any]:
    return {
        ATTR_SOURCE: SOURCE_PERSONAL,
        "price_type": "all_in_consumption",
        "vat_included": True,
        "estimated": False,
        "components": "energy, network costs, levies, taxes and VAT",
        "price_details": (
            "All-in consumption price supplied by Ecofix, including energy, "
            "network costs, levies, taxes and VAT."
        ),
    }


def _fallback_personal_price_metadata(data: EcofixPriceData) -> dict[str, Any]:
    formula = data.contract_formula
    if formula is None:
        return _api_personal_price_metadata()
    attributes: dict[str, Any] = {
        ATTR_SOURCE: SOURCE_CONTRACT_FORMULA,
        "price_type": "estimated_contract_energy",
        "vat_included": True,
        "estimated": True,
        "components": "dynamic energy, green energy contribution and VAT",
        "excluded_components": (
            "network costs, levies, taxes, capacity tariff and fixed fees"
        ),
        "formula": formula.description,
        "contract_code": formula.contract_code,
        "region": formula.region,
        "verified_rate_cards": formula.verification_period,
        "price_details": (
            "Estimated contract energy price used only where Ecofix personal "
            "prices are unavailable."
        ),
        "note": (
            "This fallback is not an all-in invoice price; API personal prices "
            "always take precedence."
        ),
    }
    if formula.rate_card_group_id is not None:
        attributes["rate_card_group_id"] = formula.rate_card_group_id
    return attributes


def _personal_point_metadata(
    data: EcofixPriceData, point: PricePoint | None
) -> dict[str, Any]:
    if point is not None and is_contract_formula_point(data, point):
        return _fallback_personal_price_metadata(data)
    return _api_personal_price_metadata()


def _raw_price_metadata() -> dict[str, Any]:
    return {
        ATTR_SOURCE: SOURCE_PUBLIC,
        "price_type": "raw_market",
        "vat_included": False,
        "components": "Belpex day-ahead market price only",
        "price_details": "Raw Belpex day-ahead market price excluding VAT.",
    }


def _injection_price_metadata() -> dict[str, Any]:
    return {
        ATTR_SOURCE: SOURCE_CONTRACT_FORMULA,
        "price_type": "all_in_injection_compensation",
        "vat_included": True,
        "estimated": True,
        "rate_card_month": INJECTION_RATE_CARD_MONTH,
        "formula": "((Belpex × 0.884) − 0.005 EUR/kWh) × 1.06",
        "price_details": ("Estimated all-in injection compensation including VAT."),
        "note": "Contract-formula estimate; invoicing uses metered quarter-hour allocation.",
    }


def _price_period_attributes(
    points: tuple[PricePoint, ...],
    now: datetime,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    attributes = dict(metadata)
    point = point_at(points, now)
    if point is not None:
        attributes.update(
            {
                "period_start": point.start.isoformat(),
                "period_end": (point.start + timedelta(minutes=15)).isoformat(),
            }
        )
    return attributes


def _personal_period_attributes(
    data: EcofixPriceData, now: datetime, _timezone: ZoneInfo
) -> dict[str, Any]:
    points = effective_personal_points(data)
    point = point_at(points, now)
    return _price_period_attributes(points, now, _personal_point_metadata(data, point))


def _next_attributes(
    data: EcofixPriceData, now: datetime, _timezone: ZoneInfo
) -> dict[str, Any]:
    points = effective_personal_points(data)
    point = next_point(points, now)
    attributes = _personal_point_metadata(data, point)
    if point is not None:
        attributes.update(
            {
                "period_start": point.start.isoformat(),
                "period_end": (point.start + timedelta(minutes=15)).isoformat(),
            }
        )
    return attributes


def _cheapest_window_average(
    data: EcofixPriceData, now: datetime, timezone: ZoneInfo
) -> Decimal | None:
    window = cheapest_window(_day_points(data, now, timezone), slots=4)
    return window.average if window else None


def _cheapest_window_start(
    data: EcofixPriceData, now: datetime, timezone: ZoneInfo
) -> datetime | None:
    window = cheapest_window(_day_points(data, now, timezone), slots=4)
    return window.start if window else None


def _cheapest_window_attributes(
    data: EcofixPriceData, now: datetime, timezone: ZoneInfo
) -> dict[str, Any]:
    window = cheapest_window(_day_points(data, now, timezone), slots=4)
    if window is None:
        return {ATTR_SOURCE: SOURCE_PERSONAL}
    return {
        ATTR_SOURCE: SOURCE_PERSONAL,
        "window_start": window.start.isoformat(),
        "window_end": window.end.isoformat(),
        "average_price": float(window.average),
    }


def _series_attributes(
    points: tuple[PricePoint, ...],
    _now: datetime,
    metadata: dict[str, Any],
    transform: Callable[[Decimal], Decimal],
) -> dict[str, Any]:
    """Return a Recorder-safe today-and-tomorrow quarter-hour series."""
    attributes = dict(metadata)
    attributes.update(
        {
            "resolution_minutes": 15,
            "forecast_count": len(points),
            ATTR_PRICES: [
                {
                    "time": point.start.isoformat(),
                    "price": float(transform(point.price)),
                }
                for point in points
            ],
        }
    )
    return attributes


def _forecast_attributes(
    data: EcofixPriceData, now: datetime, _timezone: ZoneInfo
) -> dict[str, Any]:
    points = effective_personal_points(data)
    fallback_flags = [is_contract_formula_point(data, point) for point in points]
    fallback_count = sum(fallback_flags)
    if points and fallback_count == len(points):
        metadata = _fallback_personal_price_metadata(data)
    elif fallback_count:
        metadata = _fallback_personal_price_metadata(data)
        metadata.update(
            {
                ATTR_SOURCE: "mixed",
                "price_type": "mixed_api_and_estimated_contract_price",
                "note": (
                    "Ecofix API values take precedence; only missing intervals use "
                    "the contract-formula estimate."
                ),
            }
        )
    else:
        metadata = _api_personal_price_metadata()

    attributes = _series_attributes(points, now, metadata, lambda price: price)
    attributes["api_price_count"] = len(points) - fallback_count
    attributes["fallback_price_count"] = fallback_count
    for item, estimated in zip(attributes[ATTR_PRICES], fallback_flags, strict=True):
        item["source"] = SOURCE_CONTRACT_FORMULA if estimated else SOURCE_PERSONAL
        item["estimated"] = estimated
    return attributes


def _injection_forecast_attributes(
    data: EcofixPriceData, now: datetime, _timezone: ZoneInfo
) -> dict[str, Any]:
    return _series_attributes(
        data.public,
        now,
        _injection_price_metadata(),
        _injection_price,
    )


def _raw_forecast_attributes(
    data: EcofixPriceData, now: datetime, _timezone: ZoneInfo
) -> dict[str, Any]:
    return _series_attributes(
        data.public,
        now,
        _raw_price_metadata(),
        lambda price: price,
    )


def _meter_attributes(
    data: EcofixPriceData, now: datetime, timezone: ZoneInfo
) -> dict[str, Any]:
    if data.meter_latest_day is None:
        return {}
    attributes = {
        "aggregation": data.meter_latest_day.aggregation,
        "estimated": data.meter_latest_day.is_estimated,
    }
    if data.meter_latest_day.period_start:
        period_start = data.meter_latest_day.period_start
        data_date = period_start.astimezone(timezone).date()
        attributes.update(
            {
                "period_start": period_start.isoformat(),
                "data_date": data_date.isoformat(),
                "days_behind": (now.astimezone(timezone).date() - data_date).days,
            }
        )
    if data.meter_latest_day.period_end:
        attributes["period_end"] = data.meter_latest_day.period_end.isoformat()
    return attributes


def _latest_day_consumption(
    data: EcofixPriceData, _now: datetime, _timezone: ZoneInfo
) -> Decimal | None:
    return (
        abs(data.meter_latest_day.consumption.total) if data.meter_latest_day else None
    )


def _latest_day_injection(
    data: EcofixPriceData, _now: datetime, _timezone: ZoneInfo
) -> Decimal | None:
    return abs(data.meter_latest_day.injection.total) if data.meter_latest_day else None


def _latest_day_consumption_cost(
    data: EcofixPriceData, _now: datetime, _timezone: ZoneInfo
) -> Decimal | None:
    return data.meter_latest_day.consumption.price if data.meter_latest_day else None


def _latest_day_injection_credit(
    data: EcofixPriceData, _now: datetime, _timezone: ZoneInfo
) -> Decimal | None:
    return abs(data.meter_latest_day.injection.price) if data.meter_latest_day else None


def _latest_day_net_cost(
    data: EcofixPriceData, _now: datetime, _timezone: ZoneInfo
) -> Decimal | None:
    return data.meter_latest_day.net_cost if data.meter_latest_day else None


def _monthly_actual(
    data: EcofixPriceData, _now: datetime, _timezone: ZoneInfo
) -> Decimal | None:
    return data.monthly_cost.actual if data.monthly_cost else None


def _monthly_expected(
    data: EcofixPriceData, _now: datetime, _timezone: ZoneInfo
) -> Decimal | None:
    return data.monthly_cost.expected if data.monthly_cost else None


def _monthly_cost_attributes(
    data: EcofixPriceData, _now: datetime, _timezone: ZoneInfo
) -> dict[str, Any]:
    if data.monthly_cost is None:
        return {}
    return {
        "difference_absolute": float(data.monthly_cost.difference_absolute),
        "difference_percentage": float(data.monthly_cost.difference_percentage),
    }


def _peak_values_by_month(
    data: EcofixPriceData,
    timezone: ZoneInfo,
    peak_type: str,
    *,
    monthly_maximum: bool,
) -> tuple[tuple[str, Decimal], ...]:
    """Consolidate Ecofix peak records into at most 12 calendar months."""
    grouped: dict[str, tuple[Decimal, datetime]] = {}
    for point in data.peak_power:
        if point.peak_type.casefold() != peak_type.casefold():
            continue
        month = point.start.astimezone(timezone).strftime("%Y-%m")
        current = grouped.get(month)
        if current is None or (
            point.quantity > current[0] if monthly_maximum else point.end > current[1]
        ):
            grouped[month] = (point.quantity, point.end)
    return tuple((month, grouped[month][0]) for month in sorted(grouped)[-12:])


def _monthly_peak_values(
    data: EcofixPriceData, timezone: ZoneInfo
) -> tuple[tuple[str, Decimal], ...]:
    return _peak_values_by_month(data, timezone, "PeakPower", monthly_maximum=True)


def _billing_peak_values(
    data: EcofixPriceData, timezone: ZoneInfo
) -> tuple[tuple[str, Decimal], ...]:
    return _peak_values_by_month(
        data, timezone, "RollingMonthPeak", monthly_maximum=False
    )


def _peak_history_attributes(
    values: tuple[tuple[str, Decimal], ...],
    *,
    peak_type: str,
    calculation: str,
) -> dict[str, Any]:
    if not values:
        return {}
    return {
        "latest_month": values[-1][0],
        "months_available": len(values),
        "peak_type": peak_type,
        "calculation": calculation,
        "history_unit": "kW",
        "history": [{"month": month, "value": float(value)} for month, value in values],
    }


def _latest_peak_value(
    data: EcofixPriceData, _now: datetime, timezone: ZoneInfo
) -> Decimal | None:
    values = _monthly_peak_values(data, timezone)
    return values[-1][1] if values else None


def _latest_peak_attributes(
    data: EcofixPriceData, _now: datetime, timezone: ZoneInfo
) -> dict[str, Any]:
    return _peak_history_attributes(
        _monthly_peak_values(data, timezone),
        peak_type="monthly_peak",
        calculation=(
            "Highest quarter-hour average demand in each completed calendar month."
        ),
    )


def _billing_peak_value(
    data: EcofixPriceData, _now: datetime, timezone: ZoneInfo
) -> Decimal | None:
    values = _billing_peak_values(data, timezone)
    return values[-1][1] if values else None


def _billing_peak_attributes(
    data: EcofixPriceData, _now: datetime, timezone: ZoneInfo
) -> dict[str, Any]:
    return _peak_history_attributes(
        _billing_peak_values(data, timezone),
        peak_type="rolling_month_peak",
        calculation=(
            "Rolling 12-month average supplied by Ecofix and used for billing."
        ),
    )


PRICE_SENSOR_COMMON: dict[str, Any] = {
    "native_unit_of_measurement": PRICE_UNIT,
    "state_class": SensorStateClass.MEASUREMENT,
    "suggested_display_precision": 5,
}

ENERGY_SENSOR_COMMON: dict[str, Any] = {
    "device_class": SensorDeviceClass.ENERGY,
    "native_unit_of_measurement": ENERGY_UNIT,
    "state_class": SensorStateClass.TOTAL,
    "suggested_display_precision": 3,
}

COST_SENSOR_COMMON: dict[str, Any] = {
    "device_class": SensorDeviceClass.MONETARY,
    "native_unit_of_measurement": CURRENCY,
    "state_class": SensorStateClass.TOTAL,
    "suggested_display_precision": 2,
}

SENSOR_DESCRIPTIONS: tuple[EcofixSensorEntityDescription, ...] = (
    EcofixSensorEntityDescription(
        key="current_price",
        translation_key="current_price",
        icon="mdi:currency-eur",
        value_fn=_current_personal,
        attributes_fn=_personal_period_attributes,
        **PRICE_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="next_price",
        translation_key="next_price",
        icon="mdi:clock-fast",
        value_fn=_next_personal,
        attributes_fn=_next_attributes,
        **PRICE_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="lowest_price_today",
        translation_key="lowest_price_today",
        icon="mdi:arrow-down-bold",
        entity_registry_enabled_default=False,
        value_fn=lambda data, now, timezone: _minimum(data, now, timezone, 0),
        **PRICE_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="highest_price_today",
        translation_key="highest_price_today",
        icon="mdi:arrow-up-bold",
        entity_registry_enabled_default=False,
        value_fn=lambda data, now, timezone: _maximum(data, now, timezone, 0),
        **PRICE_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="average_price_today",
        translation_key="average_price_today",
        icon="mdi:approximately-equal",
        entity_registry_enabled_default=False,
        value_fn=lambda data, now, timezone: _average(data, now, timezone, 0),
        **PRICE_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="lowest_price_tomorrow",
        translation_key="lowest_price_tomorrow",
        icon="mdi:arrow-down-bold-outline",
        entity_registry_enabled_default=False,
        value_fn=lambda data, now, timezone: _minimum(data, now, timezone, 1),
        **PRICE_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="highest_price_tomorrow",
        translation_key="highest_price_tomorrow",
        icon="mdi:arrow-up-bold-outline",
        entity_registry_enabled_default=False,
        value_fn=lambda data, now, timezone: _maximum(data, now, timezone, 1),
        **PRICE_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="average_price_tomorrow",
        translation_key="average_price_tomorrow",
        icon="mdi:approximately-equal",
        entity_registry_enabled_default=False,
        value_fn=lambda data, now, timezone: _average(data, now, timezone, 1),
        **PRICE_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="cheapest_one_hour_average",
        translation_key="cheapest_one_hour_average",
        icon="mdi:timer-star-outline",
        value_fn=_cheapest_window_average,
        attributes_fn=_cheapest_window_attributes,
        **PRICE_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="cheapest_one_hour_start",
        translation_key="cheapest_one_hour_start",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-star-four-points-outline",
        value_fn=_cheapest_window_start,
        attributes_fn=_cheapest_window_attributes,
    ),
    EcofixSensorEntityDescription(
        key="price_forecast",
        translation_key="price_forecast",
        icon="mdi:chart-timeline-variant",
        value_fn=_current_personal,
        attributes_fn=_forecast_attributes,
        **PRICE_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="current_injection_price",
        translation_key="current_injection_price",
        object_id="ecofix_current_injection_price_all_in",
        icon="mdi:transmission-tower-export",
        value_fn=_current_injection,
        attributes_fn=lambda data, now, _timezone: _price_period_attributes(
            data.public, now, _injection_price_metadata()
        ),
        **PRICE_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="injection_price_forecast",
        translation_key="injection_price_forecast",
        object_id="ecofix_injection_price_forecast",
        icon="mdi:solar-power-variant",
        value_fn=_current_injection,
        attributes_fn=_injection_forecast_attributes,
        **PRICE_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="raw_market_price_forecast",
        translation_key="raw_market_price_forecast",
        object_id="ecofix_raw_market_price_forecast",
        icon="mdi:chart-timeline-variant",
        entity_registry_enabled_default=False,
        value_fn=_current_public,
        attributes_fn=_raw_forecast_attributes,
        **PRICE_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="latest_day_consumption",
        translation_key="latest_day_consumption",
        object_id="ecofix_latest_day_consumption",
        icon="mdi:transmission-tower-import",
        value_fn=_latest_day_consumption,
        attributes_fn=_meter_attributes,
        **ENERGY_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="latest_day_injection",
        translation_key="latest_day_injection",
        object_id="ecofix_latest_day_injection",
        icon="mdi:transmission-tower-export",
        value_fn=_latest_day_injection,
        attributes_fn=_meter_attributes,
        **ENERGY_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="latest_day_consumption_cost",
        translation_key="latest_day_consumption_cost",
        object_id="ecofix_latest_day_consumption_cost",
        icon="mdi:cash-minus",
        value_fn=_latest_day_consumption_cost,
        attributes_fn=_meter_attributes,
        **COST_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="latest_day_injection_credit",
        translation_key="latest_day_injection_credit",
        object_id="ecofix_latest_day_injection_credit",
        icon="mdi:cash-plus",
        value_fn=_latest_day_injection_credit,
        attributes_fn=_meter_attributes,
        **COST_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="latest_day_net_cost",
        translation_key="latest_day_net_cost",
        object_id="ecofix_latest_day_net_cost",
        icon="mdi:cash-sync",
        value_fn=_latest_day_net_cost,
        attributes_fn=_meter_attributes,
        **COST_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="monthly_actual_cost",
        translation_key="monthly_actual_cost",
        object_id="ecofix_monthly_actual_cost",
        icon="mdi:calendar-check",
        value_fn=_monthly_actual,
        attributes_fn=_monthly_cost_attributes,
        **COST_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="monthly_expected_cost",
        translation_key="monthly_expected_cost",
        object_id="ecofix_monthly_expected_cost",
        icon="mdi:calendar-clock",
        value_fn=_monthly_expected,
        attributes_fn=_monthly_cost_attributes,
        **COST_SENSOR_COMMON,
    ),
    EcofixSensorEntityDescription(
        key="latest_monthly_peak",
        translation_key="latest_monthly_peak",
        object_id="ecofix_latest_monthly_peak",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement="kW",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=3,
        icon="mdi:flash-triangle",
        value_fn=_latest_peak_value,
        attributes_fn=_latest_peak_attributes,
    ),
    EcofixSensorEntityDescription(
        key="billing_peak",
        translation_key="billing_peak",
        object_id="ecofix_billing_peak",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement="kW",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=3,
        icon="mdi:chart-bell-curve-cumulative",
        value_fn=_billing_peak_value,
        attributes_fn=_billing_peak_attributes,
    ),
    EcofixSensorEntityDescription(
        key="public_current_price",
        translation_key="public_current_price",
        icon="mdi:transmission-tower",
        entity_registry_enabled_default=False,
        value_fn=_current_public,
        attributes_fn=lambda data, now, _timezone: _price_period_attributes(
            data.public, now, _raw_price_metadata()
        ),
        **PRICE_SENSOR_COMMON,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EcofixConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Ecofix sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        EcofixSensor(coordinator, entry, description)
        for description in SENSOR_DESCRIPTIONS
    )


class EcofixSensor(CoordinatorEntity[EcofixCoordinator], SensorEntity):
    """One clock-derived Ecofix price sensor."""

    _attr_has_entity_name = True
    _attr_attribution = "Data provided by Ecofix Gas & Power"

    def __init__(
        self,
        coordinator: EcofixCoordinator,
        entry: EcofixConfigEntry,
        description: EcofixSensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        gsrn = str(entry.data[CONF_GSRN])
        self._attr_unique_id = f"{gsrn}_{description.key}"
        if description.object_id:
            self.entity_id = f"sensor.{description.object_id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, gsrn)},
            name="Ecofix",
            manufacturer="Ecofix Gas & Power",
            model=str(entry.data.get(CONF_PRODUCT_NAME, "Ecofix")),
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=PORTAL_URL,
        )

    @property
    def native_value(self) -> Any:
        """Return a value calculated from the cached forecast and wall clock."""
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(
            self.coordinator.data,
            dt_util.utcnow(),
            self.coordinator.timezone,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return compact metadata or the dedicated forecast series."""
        if self.coordinator.data is None:
            return {}
        return self.entity_description.attributes_fn(
            self.coordinator.data,
            dt_util.utcnow(),
            self.coordinator.timezone,
        )

    @property
    def available(self) -> bool:
        """Require both a healthy coordinator and a meaningful value."""
        return super().available and self.native_value is not None
