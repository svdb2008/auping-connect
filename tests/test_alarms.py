"""Verify the native wake-up controls through Home Assistant and a local HTTP server."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from aiohttp import web
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized, UnknownUser
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from test_integration import DOMAIN, KEY, MAC, BedModule, add_bed

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("enable_custom_integrations"),
]


@dataclass
class AlarmModule(BedModule):
    alarm_b_utc: int = 0
    alarm_calls: list[dict[str, str]] = field(default_factory=list)
    drop_ack: bool = False

    async def config(self, request):
        response = await super().config(request)
        if response.status != 200:
            return response
        data = json.loads(response.text)
        data["alarm_b_utc"] = self.alarm_b_utc
        return web.json_response(data)

    async def alarm(self, request):
        assert request.headers["X-Key"] == KEY
        query = dict(request.query)
        self.alarm_calls.append(query)
        if self.drop_ack:
            request.transport.abort()
            return web.Response()
        if self.acknowledge:
            if query["cbu"] in ("0", "1"):
                self.alarm_a_utc = int(query["time"])
            if query["cbu"] in ("0", "2"):
                self.alarm_b_utc = int(query["time"])
        return web.json_response({"success": self.acknowledge})


@pytest_asyncio.fixture
async def alarm_module(aiohttp_server, socket_enabled):
    module = AlarmModule()
    app = web.Application()
    app.router.add_get("/api/config", module.config)
    app.router.add_get("/api/config/alarm", module.alarm)
    server = await aiohttp_server(app, host="127.0.0.1")
    module.host = server.make_url("/").authority
    return module


def device_id_for(hass, entry):
    return dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0].id


async def alarm_service(hass, action, device_id, **kwargs):
    await hass.services.async_call(
        DOMAIN, action, {"device_id": device_id, **kwargs}, blocking=True
    )


async def test_set_and_clear_alarm_readbacks(hass, alarm_module):
    entry = await add_bed(hass, alarm_module)
    device_id = device_id_for(hass, entry)
    when = (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0)
    for side, cbu in (("left", 1), ("right", 2), ("bed", 0)):
        await alarm_service(
            hass, "set_alarm", device_id, side=side, time=when.isoformat()
        )
        query = alarm_module.alarm_calls[-1]
        assert set(query) == {"utc", "time", "cbu", "motor"}
        assert abs(int(query["utc"]) - int(datetime.now(UTC).timestamp())) < 5
        assert query["time"] == str(int(when.timestamp()))
        assert query["cbu"] == str(cbu) and query["motor"] == "2"
        for slot, selected in (("a", cbu != 2), ("b", cbu != 1)):
            sensor = er.async_get(hass).async_get_entity_id(
                "sensor", DOMAIN, f"{MAC}_alarm_{slot}"
            )
            assert hass.states.get(sensor).state == (
                when.isoformat() if selected else "unknown"
            )
        await alarm_service(hass, "clear_alarm", device_id, side=side)
        assert alarm_module.alarm_calls[-1] == {
            "utc": alarm_module.alarm_calls[-1]["utc"],
            "time": "0",
            "cbu": str(cbu),
        }
        assert (alarm_module.alarm_a_utc, alarm_module.alarm_b_utc) == (0, 0)
    assert len(alarm_module.alarm_calls) == 6


async def test_alarm_rejections_and_ambiguous_network_result(hass, alarm_module):
    alarm_module.sync = 1
    entry = await add_bed(hass, alarm_module)
    device_id = device_id_for(hass, entry)
    for action, target, kwargs in (
        ("clear_alarm", device_id, {"side": "right"}),
        ("clear_alarm", "unknown", {}),
        ("set_alarm", device_id, {"time": "2000-01-01T10:00:00Z"}),
        ("set_alarm", device_id, {"time": "2050-01-01T10:00:00Z"}),
    ):
        with pytest.raises(HomeAssistantError):
            await alarm_service(hass, action, target, **kwargs)
    alarm_module.config_status = 503
    with pytest.raises(HomeAssistantError):
        await alarm_service(hass, "clear_alarm", device_id)
    assert not alarm_module.alarm_calls
    alarm_module.config_status = 200
    alarm_module.acknowledge = False
    with pytest.raises(HomeAssistantError):
        await alarm_service(hass, "clear_alarm", device_id)
    assert len(alarm_module.alarm_calls) == 1
    alarm_module.drop_ack = True
    with pytest.raises(HomeAssistantError):
        await alarm_service(hass, "clear_alarm", device_id)
    assert len(alarm_module.alarm_calls) == 2


async def test_local_alarm_uses_ha_zone_and_checks_dst(hass, alarm_module):
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = await add_bed(hass, alarm_module)
    device_id = device_id_for(hass, entry)
    await alarm_service(hass, "set_alarm", device_id, time="2030-01-01 07:00:00")
    assert alarm_module.alarm_a_utc == int(
        datetime(2030, 1, 1, 6, tzinfo=UTC).timestamp()
    )
    for local in ("2030-03-31 02:30:00", "2030-10-27 02:30:00"):
        with pytest.raises(HomeAssistantError):
            await alarm_service(hass, "set_alarm", device_id, time=local)
    assert len(alarm_module.alarm_calls) == 1


async def test_alarm_actions_respect_bed_control_permissions(
    hass, alarm_module, hass_read_only_user
):
    entry = await add_bed(hass, alarm_module)
    device_id = device_id_for(hass, entry)
    for action, fields in (
        ("set_alarm", {"time": "2030-01-01T10:00:00Z"}),
        ("clear_alarm", {}),
    ):
        for user_id, error in (
            (hass_read_only_user.id, Unauthorized),
            ("unknown", UnknownUser),
        ):
            with pytest.raises(error):
                await hass.services.async_call(
                    DOMAIN,
                    action,
                    {"device_id": device_id, "side": "left", **fields},
                    context=Context(user_id=user_id),
                    blocking=True,
                )
    assert not alarm_module.alarm_calls
