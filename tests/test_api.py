"""Check wire compatibility and error handling against a local module simulator."""

import json

import pytest
import pytest_asyncio
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from custom_components.auping_connect.api import (
    MAX_ALARM_UTC,
    AupingAuthError,
    AupingClient,
    AupingConnectionError,
    AupingProtocolError,
    ModuleConfig,
    normalize_host,
)


@pytest.fixture
def behavior():
    return {
        "status": 200,
        "body": '{"success":true}',
        "headers": {"Content-Type": "application/json"},
        "requests": [],
    }


@pytest_asyncio.fixture
async def client(behavior, socket_enabled):
    async def handle(request):
        body = await request.read()
        behavior["requests"].append(
            (request.method, request.path, request.headers, body)
        )
        return web.Response(
            status=behavior["status"],
            text=behavior["body"],
            headers=behavior["headers"],
        )

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", handle)
    async with TestServer(app) as server, ClientSession() as session:
        yield AupingClient(session, server.make_url("/").authority, "demokey1")


@pytest.mark.asyncio
async def test_read_only_setup(client, behavior):
    behavior["body"] = json.dumps(
        {
            "name": "Auping Connect DEMO",
            "mac_address": "02:00:00:00:AB:CD",
            "firmware": "1.05.4",
            "cbu_type": 33,
            "bed_type": 37,
            "alarm_a_utc": "1557158400",
            "alarm_b_utc": 0,
            "stored_ap": "private",
        }
    )
    assert await client.get_config() == ModuleConfig(
        "Auping Connect DEMO", "02:00:00:00:ab:cd", "1.05.4", 33, 37, 1557158400, 0
    )
    [(method, path, headers, body)] = behavior["requests"]
    assert (method, path, body) == ("GET", "/api/config", b"")
    assert headers["X-Key"] == "demokey1"


@pytest.mark.asyncio
async def test_timed_movements_and_stop(client, behavior):
    await client.move(1, (2,), 1, 1500)
    await client.move(0, (1, 3), 2, 30000)
    await client.move(2, (), 0, 0)
    requests = behavior["requests"]
    assert len(requests) == 3
    for method, path, headers, _ in requests:
        assert (method, path) == ("POST", "/api/cbu/motor/extended")
        assert headers["X-Key"] == "demokey1"
        assert headers["Content-Type"] == "application/json"
    assert [request[3] for request in requests] == [
        b'{"CBU":1,"motor_1":{"Action":0,"TimeInMs":0},"motor_2":{"Action":1,"TimeInMs":1500},"motor_3":{"Action":0,"TimeInMs":0}}',
        b'{"CBU":0,"motor_1":{"Action":2,"TimeInMs":30000},"motor_2":{"Action":0,"TimeInMs":0},"motor_3":{"Action":2,"TimeInMs":30000}}',
        b'{"CBU":2,"motor_1":{"Action":0,"TimeInMs":0},"motor_2":{"Action":0,"TimeInMs":0},"motor_3":{"Action":0,"TimeInMs":0}}',
    ]


@pytest.mark.asyncio
async def test_five_motor_frame(client, behavior):
    await client.move(2, (4, 5), 1, 2000, channel_count=5)
    await client.move(0, (), 0, 0, channel_count=5)
    move, stop = (json.loads(request[3]) for request in behavior["requests"])
    assert list(move) == ["CBU", "motor_1", "motor_2", "motor_3", "motor_4", "motor_5"]
    assert move["CBU"] == 2
    for motor in range(1, 6):
        assert move[f"motor_{motor}"] == {
            "Action": 1 if motor >= 4 else 0,
            "TimeInMs": 2000 if motor >= 4 else 0,
        }
        assert stop[f"motor_{motor}"] == {"Action": 0, "TimeInMs": 0}
    with pytest.raises(ValueError):
        await client.move(1, (4,), 1, 2000, channel_count=4)
    assert len(behavior["requests"]) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (401, "", AupingAuthError),
        (403, "", AupingAuthError),
        (503, "", AupingConnectionError),
        (307, "", AupingProtocolError),
        (404, "", AupingProtocolError),
        (200, '{"success":false}', AupingProtocolError),
        (200, '{"success":1}', AupingProtocolError),
        (200, "garbled", AupingProtocolError),
        (200, "[]", AupingProtocolError),
    ],
)
async def test_failed_movement_never_replayed(client, behavior, status, body, error):
    behavior.update(status=status, body=body)
    behavior["headers"]["Location"] = "/redirect"
    with pytest.raises(error):
        await client.move(2, (2,), 1, 1000)
    assert len(behavior["requests"]) == 1


@pytest.mark.asyncio
async def test_wrong_device(client, behavior):
    behavior["body"] = '{"name":"Printer","mac_address":"02:00:00:00:00:01"}'
    with pytest.raises(AupingProtocolError):
        await client.get_config()


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [-1, MAX_ALARM_UTC + 1, "9999999999999999", False])
async def test_invalid_alarm_readback_keeps_other_slot_usable(client, behavior, value):
    behavior["body"] = json.dumps(
        {
            "name": "Auping Connect Test",
            "mac_address": "02:00:00:00:00:01",
            "alarm_a_utc": value,
            "alarm_b_utc": str(MAX_ALARM_UTC),
        }
    )
    config = await client.get_config()
    assert config.alarm_a_utc is None
    assert config.alarm_b_utc == MAX_ALARM_UTC
    assert len(behavior["requests"]) == 1


@pytest.mark.asyncio
async def test_config_error_with_identity_is_not_valid_status(client, behavior):
    behavior["body"] = json.dumps(
        {
            "success": False,
            "name": "Auping Connect Test",
            "mac_address": "02:00:00:00:00:01",
        }
    )
    with pytest.raises(AupingProtocolError):
        await client.get_config()
    assert len(behavior["requests"]) == 1


@pytest.mark.asyncio
async def test_invalid_movements_are_not_sent(client, behavior):
    for args in (
        (3, (2,), 1, 1000),
        (1, (4,), 1, 1000),
        (1, (), 1, 1000),
        (1, (True,), 1, 1000),
        (1, (2,), True, 1000),
        (1, (2,), 3, 1000),
        (1, (2,), 2, 0),
        (1, (2,), 2, 30001),
        (1, (2,), 2, 100.5),
        (1, (), 0, 1000),
    ):
        with pytest.raises(ValueError):
            await client.move(*args)
    assert behavior["requests"] == []


@pytest.mark.parametrize(
    ("input_host", "expected"),
    [
        ("HTTP://Connect.Local:80/", "connect.local"),
        ("192.0.2.3", "192.0.2.3"),
        ("bed.local.:8080", "bed.local:8080"),
        ("2001:db8::1", "[2001:db8::1]"),
        ("[2001:db8::1]:8080", "[2001:db8::1]:8080"),
    ],
)
def test_host_formats(input_host, expected):
    assert normalize_host(input_host) == expected


@pytest.mark.parametrize(
    "host",
    [
        "",
        "https://bed",
        "http://name:password@bed",
        "bed:65536",
        "bed:0",
        "bed/path",
        "bed?x=1",
        "bed#frag",
        "a..b",
        "-bed",
        "256.0.0.3",
    ],
)
def test_invalid_hosts(host):
    with pytest.raises(ValueError):
        normalize_host(host)


@pytest.mark.asyncio
async def test_favourite_uses_one_ordered_frame_per_recall(client, behavior):
    await client.raise_for_times(0, {3: 600, 2: 1200})
    await client.raise_for_times(1, {5: 1, 3: 0, 4: 30000, 1: 2300}, channel_count=5)
    frames = []
    for method, path, headers, body in behavior["requests"]:
        assert (method, path) == ("POST", "/api/cbu/motor/extended")
        assert headers["X-Key"] == "demokey1"
        frames.append(body)
    assert frames == [
        (
            b'{"CBU":0,"motor_1":{"Action":0,"TimeInMs":0},'
            b'"motor_2":{"Action":1,"TimeInMs":1200},"motor_3":{"Action":1,"TimeInMs":600}}'
        ),
        (
            b'{"CBU":1,"motor_1":{"Action":1,"TimeInMs":2300},'
            b'"motor_2":{"Action":0,"TimeInMs":0},"motor_3":{"Action":0,"TimeInMs":0},'
            b'"motor_4":{"Action":1,"TimeInMs":30000},"motor_5":{"Action":1,"TimeInMs":1}}'
        ),
    ]


@pytest.mark.asyncio
async def test_favourite_rejects_invalid_input_without_movement(client, behavior):
    for times in (
        {},
        [],
        {1: 0},
        {2: 0, 3: 0},
        {0: 1},
        {4: 1},
        {True: 100},
        {2: -1},
        {2: 30001},
        {2: 1.5},
        {2: "1000"},
        {2: True},
        {"2": 100},
    ):
        with pytest.raises(ValueError):
            await client.raise_for_times(1, times)
    for cbu, channels in ((3, 3), (False, 3), (0, 4), (0, 5.0)):
        with pytest.raises(ValueError):
            await client.raise_for_times(cbu, {1: 1}, channel_count=channels)
    assert behavior["requests"] == []
