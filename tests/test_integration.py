"""Exercise the installed integration through Home Assistant and a loopback module."""

import json
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from pathlib import Path
from shutil import copytree, ignore_patterns

import pytest
import pytest_asyncio
from aiohttp import web
from homeassistant import data_entry_flow
from homeassistant.components.config.config_entries import (
    ConfigManagerFlowIndexView,
    ConfigManagerFlowResourceView,
)
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.setup import async_setup_component

DOMAIN = "auping_connect"
KEY = "1234abcd"
MAC = "02:11:22:33:44:55"
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


@dataclass
class BedModule:
    """Minimal standalone module with real HTTP, including command acknowledgements."""

    host: str = ""
    key: str = KEY
    mac: str = MAC
    config_status: int = 200
    alarm_a_utc: int = 0
    cbu_type: int = 33
    bed_type: int = 37
    sync: int = 0
    acknowledge: bool = True
    reads: int = 0
    commands: list[bytes] = field(default_factory=list)

    async def config(self, request):
        if request.headers.get("X-Key") != self.key:
            return web.Response(status=403)
        self.reads += 1
        return web.json_response(
            {
                "name": "Auping Connect Cabin",
                "mac_address": self.mac.upper(),
                "firmware": "1.05.4",
                "bed_type": self.bed_type,
                "cbu_type": self.cbu_type,
                "sync": self.sync,
                "alarm_a_utc": self.alarm_a_utc,
                "alarm_b_utc": 0,
            },
            status=self.config_status,
        )

    async def move(self, request):
        if request.headers.get("X-Key") != self.key:
            return web.Response(status=403)
        assert request.content_type == "application/json"
        self.commands.append(await request.read())
        return web.json_response({"success": self.acknowledge})


@pytest.fixture
def hass_config_dir(tmp_path):
    """Install the custom component in an isolated Home Assistant config directory."""
    source = Path(__file__).resolve().parents[1] / "custom_components"
    copytree(
        source, tmp_path / "custom_components", ignore=ignore_patterns("__pycache__")
    )
    return str(tmp_path)


@pytest_asyncio.fixture
async def module(aiohttp_server, socket_enabled):
    """Listen only on the current system's loopback interface."""
    module = BedModule()
    app = web.Application()
    app.router.add_get("/api/config", module.config)
    app.router.add_post("/api/cbu/motor/extended", module.move)
    server = await aiohttp_server(app, host="127.0.0.1")
    module.host = server.make_url("/").authority
    return module


async def enter_credentials(hass, module, key=KEY):
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert flow["step_id"] == "user"
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"host": module.host, "api_key": key}
    )


async def add_bed(hass, module, manual=None):
    form = await enter_credentials(hass, module)
    assert form["step_id"] == ("layout" if manual is None else "manual_layout"), form
    layout = {"duration_ms": 1000, **(manual or {})}
    result = await hass.config_entries.flow.async_configure(form["flow_id"], layout)
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY, result
    await hass.async_block_till_done()
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    assert module.commands == []
    return entry


def button_id(hass, suffix):
    entity_id = er.async_get(hass).async_get_entity_id(
        "button", DOMAIN, f"{MAC}_{suffix}"
    )
    assert entity_id is not None, suffix
    assert hass.states.get(entity_id) is not None
    return entity_id


async def press(hass, entity_id):
    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id}, blocking=True
    )


def expect_move(module, cbu, motor, action, duration_ms, channels=3):
    payload = {"CBU": cbu}
    for number in range(1, channels + 1):
        active = number == motor
        payload[f"motor_{number}"] = {
            "Action": action if active else 0,
            "TimeInMs": duration_ms if active else 0,
        }
    assert module.commands[-1] == json.dumps(payload, separators=(",", ":")).encode(
        "ascii"
    )


async def test_setup_action_and_lifecycle(hass, module):
    module.alarm_a_utc = 1893481200  # 2030-01-01 07:00 UTC
    entry = await add_bed(hass, module)
    assert entry.unique_id == MAC
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert any(device.sw_version == "1.05.4" for device in devices)
    alarm = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{MAC}_alarm_a")
    assert hass.states.get(alarm).state == "2030-01-01T07:00:00+00:00"
    back = button_id(hass, "0_back_up")
    stop = button_id(hass, "0_stop")

    await press(hass, back)
    expect_move(module, 0, 2, 1, 1000)
    await hass.services.async_call(
        DOMAIN, "move_for", {"entity_id": back, "duration_ms": 1750}, blocking=True
    )
    expect_move(module, 0, 2, 1, 1750)
    await press(hass, stop)
    expect_move(module, 0, None, 0, 0)
    assert len(module.commands) == 3

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert button_id(hass, "0_back_up") == back
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert hass.states.get(back).state == "unavailable"
    assert len(module.commands) == 3


async def test_duplicate_and_invalid_credentials(hass, module):
    rejected = await enter_credentials(hass, module, "deadbeef")
    assert rejected["type"] is data_entry_flow.FlowResultType.FORM
    assert rejected["errors"]["base"] == "invalid_auth"
    hass.config_entries.flow.async_abort(rejected["flow_id"])
    await add_bed(hass, module)
    duplicate = await enter_credentials(hass, module)
    assert duplicate["type"] is data_entry_flow.FlowResultType.ABORT
    assert duplicate["reason"] == "already_configured"
    assert module.commands == []


async def test_service_rejection_and_offline_setup_retry(hass, module):
    entry = await add_bed(hass, module)
    module.acknowledge = False
    with pytest.raises(HomeAssistantError):
        await press(hass, button_id(hass, "0_back_up"))
    assert len(module.commands) == 2
    expect_move(module, 0, None, 0, 0)
    assert await hass.config_entries.async_unload(entry.entry_id)
    # Neither the movement nor the recovery Stop was acknowledged. Unloading
    # makes one last Stop attempt for both sides without retrying movement.
    assert len(module.commands) == 3 and module.commands[2] == module.commands[1]
    module.config_status = 503
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert len(module.commands) == 3
    expect_move(module, 0, None, 0, 0)


async def test_split_bed_routes_sides_independently(hass, module):
    await add_bed(hass, module)
    for cbu in (1, 2, 0):
        await press(hass, button_id(hass, f"{cbu}_back_up"))
        expect_move(module, cbu, 2, 1, 1000)


async def test_manual_royal_five_motor_layout(hass, module):
    module.cbu_type = module.bed_type = 255
    await add_bed(
        hass, module, {"base": "royal5", "second_base": "none", "synchronized": False}
    )
    await press(hass, button_id(hass, "0_feet_down"))
    expect_move(module, 0, 5, 2, 1000, channels=5)
    await press(hass, button_id(hass, "0_stop"))
    expect_move(module, 0, None, 0, 0, channels=5)


async def test_synchronized_bed_has_only_joint_controls(hass, module):
    module.sync = 1
    entry = await add_bed(hass, module)
    buttons = [
        entity
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if entity.domain == "button"
    ]
    assert buttons and all(
        entity.unique_id.startswith(f"{MAC}_0_") for entity in buttons
    )


async def test_timed_service_rejects_stop_and_multiple_targets(hass, module):
    await add_bed(hass, module)
    back = button_id(hass, "0_back_up")
    legs = button_id(hass, "0_legs_down")
    stop = button_id(hass, "0_stop")
    for targets in ([back, legs], stop):
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                DOMAIN,
                "move_for",
                {"entity_id": targets, "duration_ms": 100},
                blocking=True,
            )
    assert module.commands == []


async def test_offline_poll_and_recovery(hass, module):
    entry = await add_bed(hass, module)
    back = button_id(hass, "0_back_up")
    module.config_status = 503
    await entry.runtime_data.async_refresh()
    assert hass.states.get(back).state == "unavailable"
    module.config_status = 200
    await entry.runtime_data.async_refresh()
    assert hass.states.get(back).state != "unavailable"
    assert module.commands == []


async def test_reconfigure_changes_layout_and_duration(hass, module):
    entry = await add_bed(hass, module)
    old_left = button_id(hass, "1_back_up")
    module.cbu_type, module.bed_type = 31, 30  # Single 1M
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    form = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"host": module.host}
    )
    assert form["step_id"] == "layout"
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"duration_ms": 600}
    )
    assert result["type"] is data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert er.async_get(hass).async_get(old_left) is None
    assert module.commands == []
    await press(hass, button_id(hass, "0_back_up"))
    expect_move(module, 0, 2, 1, 600)


async def test_command_auth_recovery(hass, module):
    entry = await add_bed(hass, module)
    back = button_id(hass, "0_back_up")
    module.key = "beefabcd"
    with pytest.raises(HomeAssistantError):
        await press(hass, back)
    await hass.async_block_till_done()
    [flow] = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"api_key": module.key}
    )
    assert result["type"] is data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert module.commands == []
    await press(hass, button_id(hass, "0_back_up"))
    expect_move(module, 0, 2, 1, 1000)


async def test_changed_module_identity_disables_controls(hass, module):
    entry = await add_bed(hass, module)
    back = button_id(hass, "0_back_up")
    module.mac = "02:11:22:33:44:99"
    await entry.runtime_data.async_refresh()
    assert hass.states.get(back).state == "unavailable"
    assert module.commands == []


async def test_zeroconf_flow_and_serialized_forms(hass, module, hass_client):
    """Use the same HTTP handlers and form schema serialization as the HA frontend."""
    assert await async_setup_component(
        hass, "http", {"http": {"server_host": "127.0.0.1"}}
    )
    hass.http.register_view(ConfigManagerFlowIndexView(hass.config_entries.flow))
    hass.http.register_view(ConfigManagerFlowResourceView(hass.config_entries.flow))
    http = await hass_client()
    path = "/api/config/config_entries/flow"
    loopback = IPv4Address("127.0.0.1")
    info = ZeroconfServiceInfo(
        name="Auping Connect Cabin._http._tcp.local.",
        type="_http._tcp.local.",
        ip_address=loopback,
        ip_addresses=[loopback],
        port=int(module.host.split(":")[1]),
        hostname="connect.local.",
        properties={},
    )
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "zeroconf"}, data=info
    )
    form_url = f"{path}/{flow['flow_id']}"
    response = await http.get(form_url)
    assert response.status == 200
    form = await response.json()
    assert form["step_id"] == "user"
    fields = {field["name"]: field for field in form["data_schema"]}
    assert fields["host"]["default"] == module.host
    assert fields["api_key"]["selector"]["text"]["type"] == "password"
    assert module.reads == 0
    response = await http.post(form_url, json={"host": module.host, "api_key": KEY})
    assert response.status == 200
    form = await response.json()
    assert form["step_id"] == "layout"
    assert form["data_schema"][0]["selector"]["number"]["unit_of_measurement"] == "ms"
    response = await http.post(form_url, json={"duration_ms": 600})
    assert response.status == 200
    assert (await response.json())["type"] == "create_entry"
    await hass.async_block_till_done()
    [entry] = hass.config_entries.async_entries(DOMAIN)
    duplicate = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "zeroconf"}, data=info
    )
    assert duplicate["type"] is data_entry_flow.FlowResultType.ABORT
    assert duplicate["reason"] == "already_configured"

    response = await http.post(
        path, json={"handler": DOMAIN, "entry_id": entry.entry_id}
    )
    assert response.status == 200
    form = await response.json()
    assert form["step_id"] == "reconfigure"
    fields = {field["name"]: field for field in form["data_schema"]}
    assert fields["host"]["default"] == module.host
    assert "default" not in fields["api_key"]
    assert KEY not in json.dumps(form)
    await http.delete(f"{path}/{form['flow_id']}")

    entry.async_start_reauth(hass)
    await hass.async_block_till_done()
    [reauth] = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    response = await http.get(f"{path}/{reauth['flow_id']}")
    assert response.status == 200
    form = await response.json()
    assert form["step_id"] == "reauth_confirm"
    fields = {field["name"]: field for field in form["data_schema"]}
    assert fields["api_key"]["selector"]["text"]["type"] == "password"
    assert "default" not in fields["api_key"]
    assert KEY not in json.dumps(form)
    assert module.commands == []


async def test_action_editor_describes_module_actions(hass, module):
    """The action editor must offer the same selectors the handlers accept."""
    from homeassistant.helpers.service import async_get_all_descriptions

    await add_bed(hass, module)
    actions = (await async_get_all_descriptions(hass))[DOMAIN]
    assert set(actions) == {
        "move_for",
        "hold",
        "release",
        "lower_fully",
        "save_favourite",
        "recall_favourite",
        "mark_flat",
        "set_alarm",
        "clear_alarm",
    }
    assert "number" in actions["move_for"]["fields"]["duration_ms"]["selector"]
    assert "datetime" in actions["set_alarm"]["fields"]["time"]["selector"]
    assert "device" in actions["clear_alarm"]["fields"]["device_id"]["selector"]
