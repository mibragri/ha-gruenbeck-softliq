"""Placeholder flow handler so HA can set up entries before Task 11 writes the real flow."""
from __future__ import annotations

from homeassistant.config_entries import ConfigFlow

from .const import DOMAIN


class GruenbeckConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1
