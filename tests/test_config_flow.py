"""Verify rediscovery and reconfiguration for an existing paired module."""

from dataclasses import replace
from ipaddress import IPv4Address

import pytest
from homeassistant import data_entry_flow
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from test_integration import DOMAIN, KEY, add_bed, hass_config_dir, module

__all__ = ["hass_config_dir", "module"]
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


def discovery(module):
    ip = IPv4Address("127.0.0.1")
    return ZeroconfServiceInfo(
        name="Auping Connect Cabin._http._tcp.local.",
        type="_http._tcp.local.",
        ip_address=ip,
        ip_addresses=[ip],
        port=int(module.host.split(":")[1]),
        hostname="Connect.Local.",
        properties={},
    )


async def discover(hass, info):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "zeroconf"}, data=info
    )


async def test_repeated_discovery_with_changed_properties_joins_pending_setup(
    hass, module
):
    info = discovery(module)
    first = await discover(hass, info)
    assert first["type"] is data_entry_flow.FlowResultType.FORM
    duplicate = await discover(hass, replace(info, properties={"state": "ready"}))
    assert duplicate["reason"] == "already_in_progress"
    assert [
        flow["flow_id"]
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    ] == [first["flow_id"]]
    assert module.reads == 0 and not module.commands


async def test_discovery_matches_hostname_and_port_together(hass, module):
    entry = await add_bed(hass, module)
    info = discovery(module)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "host": f"connect.local:{info.port}"}
    )
    reads = module.reads
    assert (await discover(hass, info))["reason"] == "already_configured"
    other = await discover(hass, replace(info, port=80))
    assert other["type"] is data_entry_flow.FlowResultType.FORM
    assert module.reads == reads and not module.commands


async def test_changed_address_recovery_requires_matching_verified_module(hass, module):
    entry = await add_bed(hass, module)
    old_host = "127.0.0.1:1"
    entry_id = entry.entry_id
    options = {"snooze_minutes": {"1": 8}}
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "host": old_host}, options=options
    )
    module.key = "newkey88"
    before = module.reads
    form = await discover(hass, discovery(module))
    assert module.reads == before and not module.commands
    form = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"host": module.host, "api_key": KEY}
    )
    assert form["errors"] == {"base": "invalid_auth"}
    assert entry.data["host"] == old_host
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"host": module.host, "api_key": module.key}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert hass.config_entries.async_entries(DOMAIN) == [entry]
    assert entry.entry_id == entry_id and entry.options == options
    assert (entry.data["host"], entry.data["api_key"]) == (module.host, module.key)
    assert entry.runtime_data.last_update_success and not module.commands


async def test_unchanged_reconfiguration_keeps_calibration_reference(hass, module):
    entry = await add_bed(hass, module)
    runtime = entry.runtime_data
    runtime.motion.mark_flat(0)
    form = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    await hass.config_entries.flow.async_configure(
        form["flow_id"], {"host": module.host}
    )
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"duration_ms": entry.data["duration_ms"]}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.runtime_data is runtime
    assert entry.runtime_data.motion.position(1) == {2: 0, 3: 0}
    assert not module.commands
