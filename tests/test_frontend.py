"""Verify dashboard resource discovery and delivery after HA starts serving requests."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from aiohttp import ClientSession
from custom_components.auping_connect.frontend import async_setup_card
from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL, UrlManager
from homeassistant.components.http import HomeAssistantHTTP
from homeassistant.components.http.cors import setup_cors
from homeassistant.components.lovelace import LovelaceData
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.lovelace.dashboard import LovelaceStorage
from homeassistant.components.lovelace.resources import (
    ResourceStorageCollection,
    ResourceYAMLCollection,
)
from homeassistant.components.lovelace.websocket import (
    websocket_lovelace_resources_impl,
)
from homeassistant.const import EVENT_COMPONENT_LOADED
from homeassistant.setup import EventComponentLoaded, async_setup_component
from test_integration import DOMAIN, hass_config_dir

__all__ = ["hass_config_dir"]


@pytest.fixture
def disable_http_server():
    """Keep the loopback test server available in this module."""
    yield


def loaded(hass, domain):
    hass.config.components.add(domain)
    hass.bus.async_fire(EVENT_COMPONENT_LOADED, EventComponentLoaded(component=domain))


@pytest.mark.asyncio
@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    "mode,late",
    [("storage", False), ("storage", True), ("yaml", True), ("yaml", False)],
)
async def test_dashboard_card_resources(
    hass, hass_config_dir, socket_enabled, mode, late
):
    component = Path(hass_config_dir) / "custom_components" / DOMAIN
    version = json.loads((component / "manifest.json").read_text())["version"]
    path = "/auping_connect/auping-bed-card.js"
    url = f"{path}?v={version}"
    http = HomeAssistantHTTP(
        hass,
        ssl_certificate=None,
        ssl_peer_certificate=None,
        ssl_key=None,
        server_host=["127.0.0.1"],
        server_port=0,
        trusted_proxies=[],
        ssl_profile="modern",
    )
    hass.http = http
    setup_cors(http.app, [])
    notify = Mock()
    module_urls = UrlManager(notify, [])
    hass.data[DATA_EXTRA_MODULE_URL] = module_urls
    dashboard = LovelaceStorage(hass, None)
    unrelated = {"type": "module", "url": "/local/user-defined-card.js"}
    if mode == "storage":
        resources = ResourceStorageCollection(hass, dashboard)
        if late:
            # Seed the Store, leaving the collection lazy until the integration loads.
            rows = [
                dict(unrelated, id="keep"),
                {"id": "existing", "type": "module", "url": url},
            ]
            await resources.store.async_save({"items": rows})
    else:
        yaml_resources = [unrelated]
        if not late:
            yaml_resources.append({"type": "module", "url": url})
        resources = ResourceYAMLCollection(yaml_resources)
    hass.data[LOVELACE_DATA] = LovelaceData(mode, {None: dashboard}, resources, {})

    if not late:
        assert await async_setup_component(hass, DOMAIN, {})
        assert not module_urls.urls
    await http.async_bind()
    try:
        await http.start()
        port = http._server.sockets[0].getsockname()[1]
        loaded(hass, "http")
        loaded(hass, "lovelace")
        loaded(hass, "frontend")
        if late:
            assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
        await async_setup_card(hass)

        # Open clients get a live module notification. A fresh dashboard asks
        # this WebSocket handler for its actual resource list on every page load.
        notify.assert_called_once_with("added", url)
        assert module_urls.urls == {url}
        connection = Mock()
        await websocket_lovelace_resources_impl(hass, connection, {"id": 1})
        ws_id, result = connection.send_result.call_args.args
        assert ws_id == 1
        if mode == "storage":
            assert result == (rows if late else [])
        else:
            assert result == yaml_resources

        async with (
            ClientSession() as client,
            client.get(f"http://127.0.0.1:{port}{url}") as response,
        ):
            assert response.status == 200
            assert response.content_type in {
                "application/javascript",
                "text/javascript",
            }
            assert "max-age=" not in response.headers.get("Cache-Control", "")
            javascript = await response.read()
            assert b"customElements.define(" in javascript
            assert javascript == (component / "auping-bed-card.js").read_bytes()
    finally:
        await http.stop()
