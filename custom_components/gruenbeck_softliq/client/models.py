"""Typed views of cloud answers. Unknown fields are ignored; missing optional fields become None."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, tzinfo
from typing import Any

from .errors import CloudResponseError


def parse_date(value: Any) -> date | None:
    """Date from YYYY-MM-DD or YYYY.MM.DD, else None."""
    if not isinstance(value, str) or not value:
        return None
    for fmt in ("%Y-%m-%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(value[:10], fmt).date()
        except ValueError:
            continue
    return None


def parse_hhmm(value: Any) -> time | None:
    """Regeneration times are "HH:MM"; "--:--" means not set."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError:
        return None


def _parse_tz(value: Any) -> tzinfo | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.strptime(value, "%z").tzinfo
    except ValueError:
        return None


def _local_datetime(value: Any, tz: tzinfo | None) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None and tz is not None:
        return parsed.replace(tzinfo=tz)
    return parsed


def _utc_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _num(value: Any) -> float | None:
    return (
        float(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool)
        else None
    )


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _str(value: Any) -> str | None:
    return str(value) if value not in (None, "") else None


@dataclass(frozen=True)
class DeviceError:
    """One error reported by the softener."""

    code: int | None
    message: str
    description: str
    type: str
    resolved: bool
    date: datetime | None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DeviceError:
        """Error from its cloud form."""
        return cls(
            code=_int(data.get("errorCode")),
            message=str(data.get("message") or ""),
            description=str(data.get("description") or ""),
            type=str(data.get("type") or ""),
            resolved=bool(data.get("isResolved")),
            date=_utc_datetime(data.get("date")),
        )


@dataclass(frozen=True)
class DailyUsage:
    """One day of the history. Water in litres, salt in grams (measured 06.12.2026)."""

    day: date
    value: float


def parse_history(data: Any) -> list[DailyUsage]:
    """Daily values sorted by day; unreadable entries are skipped."""
    if not isinstance(data, list):
        raise CloudResponseError(200, "history is not a list")
    entries = []
    for item in data:
        if not isinstance(item, dict):
            continue
        day, value = parse_date(item.get("date")), _num(item.get("value"))
        if day is not None and value is not None:
            entries.append(DailyUsage(day, value))
    return sorted(entries, key=lambda entry: entry.day)


@dataclass(frozen=True)
class SoftenerDevice:
    """One softener as the REST API describes it."""

    id: str
    serial: str
    name: str
    series: str
    has_error: bool
    next_regeneration: datetime | None
    startup: date | None
    last_service: date | None
    raw_water: float | None
    soft_water: float | None
    hardness_unit: int | None
    software_version: str | None
    hardware_version: str | None
    mode: int | None
    errors: tuple[DeviceError, ...]

    @property
    def unresolved_errors(self) -> tuple[DeviceError, ...]:
        """Errors not marked as resolved."""
        return tuple(error for error in self.errors if not error.resolved)

    @classmethod
    def from_json(cls, data: Any) -> SoftenerDevice:
        """Softener from its cloud form; the softliQ.SE uses other field names."""
        if (
            not isinstance(data, dict)
            or not data.get("id")
            or not data.get("serialNumber")
        ):
            raise CloudResponseError(200, "device without id or serial number")
        se = "softliq.se" in str(data.get("series", "")).lower()

        def pick(normal: str, se_key: str) -> Any:
            if se and data.get(se_key) is not None:
                return data.get(se_key)
            return data.get(normal)

        tz = _parse_tz(data.get("timeZone"))
        return cls(
            id=str(data["id"]),
            serial=str(data["serialNumber"]),
            name=str(
                data.get("name") or data.get("series") or "softliQ"
            ),  # never the serial: it ends up in titles and logs
            series=str(data.get("series") or ""),
            has_error=bool(data.get("hasError")),
            next_regeneration=_local_datetime(pick("nextRegeneration", "regMo1"), tz),
            startup=parse_date(pick("startup", "startUp")),
            last_service=parse_date(data.get("lastService")),
            raw_water=_num(data.get("rawWater")),
            soft_water=_num(data.get("softWater")),
            hardness_unit=_int(data.get("unit")),
            software_version=_str(pick("softwareVersion", "swVersion")),
            hardware_version=_str(pick("hardwareVersion", "hwVersionCl")),
            mode=_int(pick("mode", "regMode")),
            errors=tuple(
                DeviceError.from_json(e)
                for e in data.get("errors") or []
                if isinstance(e, dict)
            ),
        )
