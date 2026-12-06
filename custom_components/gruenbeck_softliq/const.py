"""Constants of the Home Assistant side."""

from typing import Final

DOMAIN: Final = "gruenbeck_softliq"
OLD_DOMAIN: Final = "gruenbeck_cloud"
CONF_DEVICE_ID: Final = "device_id"
CONF_TOKENS: Final = "tokens"
EVENT_ERROR: Final = f"{DOMAIN}_error"
ISSUE_LIVE_FAULT: Final = "live_fault"


def live_fault_issue_id(entry_id: str) -> str:
    """Id of the repair issue of one entry."""
    return f"{ISSUE_LIVE_FAULT}_{entry_id}"


OPERATION_MODES: Final = {1: "eco", 2: "comfort", 3: "power", 4: "individual"}
REGENERATION_MODES: Final = {0: "automatic", 1: "fixed"}
HARDNESS_UNITS: Final = {1: "°dH", 2: "°fH", 3: "°e", 4: "mol/m³", 5: "ppm"}


HARDNESS_UNIT_OPTIONS: Final = {1: "dh", 2: "fh", 3: "e", 4: "mol_m3", 5: "ppm"}
REGENERATION_STEPS: Final = {
    0: "inactive",
    10: "fill_salt_tank",
    20: "salting",
    30: "displacement",
    40: "backwashing",
    50: "backwashing",
    60: "washing_out",
}
WEEKDAYS: Final = ("mo", "tu", "we", "th", "fr", "sa", "su")


def hardness_unit(code: int | None) -> str | None:
    """Unit symbol of a hardness unit code; a missing code is °dH."""
    return HARDNESS_UNITS.get(code or 1)
