"""Serve the bundled card and register it with the dashboard resource loader."""

from __future__ import annotations

from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration
from homeassistant.setup import async_when_setup

from .const import DOMAIN

CARD_PATH = "/auping_connect/auping-bed-card.js"
_SETUP_KEY = f"{DOMAIN}_card_setup"


async def async_setup_card(hass: HomeAssistant) -> None:
    """Run at component startup, including when HA already has open dashboards."""
    integration = await async_get_integration(hass, DOMAIN)
    if hass.data.get(_SETUP_KEY):
        return
    hass.data[_SETUP_KEY] = True
    resource_url = f"{CARD_PATH}?v={integration.manifest['version']}"

    async def notify_frontend(hass: HomeAssistant, _: str) -> None:
        from homeassistant.components.frontend import add_extra_js_url

        # Use the same versioned module for new pages and live sessions.
        # Leave the user's Resources collection and dashboard YAML unchanged.
        add_extra_js_url(hass, resource_url)

    async def serve(hass: HomeAssistant, _: str) -> None:
        from homeassistant.components.http import StaticPathConfig

        path = Path(__file__).with_name("auping-bed-card.js")
        await hass.http.async_register_static_paths(
            [StaticPathConfig(CARD_PATH, str(path), False)]
        )
        if "frontend" in hass.config.components:
            await notify_frontend(hass, "frontend")
        else:
            async_when_setup(hass, "frontend", notify_frontend)

    if "http" in hass.config.components:
        await serve(hass, "http")
    else:
        async_when_setup(hass, "http", serve)
