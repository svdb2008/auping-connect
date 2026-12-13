"""Local HTTP client for the standalone Auping Connect module."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

_TIMEOUT = ClientTimeout(total=5)
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_MAC = re.compile(r"(?:[a-fA-F0-9]{2}:){5}[a-fA-F0-9]{2}")
MAX_ALARM_UTC = 2**31 - 1


class AupingError(Exception):
    """Base error for communication with the Connect module."""


class AupingAuthError(AupingError):
    """The module rejected the sharing key."""


class AupingConnectionError(AupingError):
    """The module is unavailable."""


class AupingProtocolError(AupingError):
    """The module returned an unexpected response or rejected the command."""


async def _single_attempt(request, handler):
    """Prevent aiohttp from replaying a state-changing GET after disconnection."""
    try:
        return await handler(request)
    except ClientError as err:
        raise AupingConnectionError(
            "Alarm request failed before acknowledgement"
        ) from err


def normalize_host(raw: str) -> str:
    """Return a validated HTTP authority for a hostname or IP address."""
    host = raw.strip().lower().removeprefix("http://").removesuffix("/")
    if ":" in host and not host.startswith("[") and host.count(":") > 1:
        # A bare IPv6 literal has no port. Brackets distinguish explicit ports.
        if "%" in host:
            raise ValueError("Use an IPv6 address without a scope ID")
        return f"[{IPv6Address(host)}]"
    authority = re.fullmatch(r"(\[[a-f0-9:.]+\]|[a-z0-9.-]+)(?::([0-9]{1,5}))?", host)
    if authority is None:
        raise ValueError("Enter a hostname or IP address with an optional port")
    name, port_text = authority.groups()
    if name.startswith("["):
        name = f"[{IPv6Address(name[1:-1])}]"
    elif re.fullmatch(r"[0-9.]+", name):
        name = str(IPv4Address(name))
    else:
        name = name.removesuffix(".")
        if len(name) > 253 or not all(
            _DNS_LABEL.fullmatch(label) for label in name.split(".")
        ):
            raise ValueError("Invalid hostname")
    port = int(port_text) if port_text else 80
    if not 1 <= port <= 65535:
        raise ValueError("Invalid port")
    return name if port == 80 else f"{name}:{port}"


@dataclass(frozen=True)
class ModuleConfig:
    """The identification and status fields needed by Home Assistant."""

    name: str
    mac: str
    firmware: str | None = None
    cbu_type: int | None = None
    bed_type: int | None = None
    alarm_a_utc: int | None = None
    alarm_b_utc: int | None = None
    sync: int | None = None


def _integer(value: Any) -> int | None:
    """Read an optional firmware integer, including its decimal string form."""
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,16}", value):
        return int(value)
    return None


def _alarm_epoch(value: Any) -> int | None:
    """Keep the zero sentinel and timestamps representable by the native alarm."""
    epoch = _integer(value)
    return epoch if epoch is not None and 0 <= epoch <= MAX_ALARM_UTC else None


class AupingClient:
    """Access an already paired module using the app's sharing key."""

    def __init__(self, session: ClientSession, host: str, key: str) -> None:
        self._session = session
        self._base_url = f"http://{normalize_host(host)}"
        self._headers = {"X-Key": key, "Accept": "application/json"}

    async def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        alarm_query: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        headers = self._headers
        body = None
        if payload is not None:
            # Some Connect firmware requires this exact key order and no whitespace.
            body = json.dumps(payload, separators=(",", ":")).encode("ascii")
            headers = {**headers, "Content-Type": "application/json"}
        try:
            async with self._session.request(
                method,
                self._base_url + path,
                headers=headers,
                data=body,
                params=alarm_query,
                middlewares=(_single_attempt,) if alarm_query is not None else None,
                timeout=_TIMEOUT,
                allow_redirects=False,
                raise_for_status=False,
            ) as response:
                if response.status in (401, 403):
                    raise AupingAuthError("Sharing key rejected")
                if response.status >= 500:
                    raise AupingConnectionError(
                        f"Module returned HTTP {response.status}"
                    )
                if response.status != 200:
                    raise AupingProtocolError(f"Unexpected HTTP {response.status}")
                data = await response.json(content_type=None)
        except (TimeoutError, ClientError) as err:
            raise AupingConnectionError(
                "Could not communicate with the module"
            ) from err
        except ValueError as err:
            raise AupingProtocolError("Module returned invalid JSON") from err
        if not isinstance(data, dict):
            raise AupingProtocolError("Expected a JSON object")
        return data

    async def set_alarm(self, cbu: int, alarm_utc: int) -> None:
        """Set a one-time native backrest alarm, or clear it with a zero time."""
        now = int(time.time())
        if type(cbu) is not int or cbu not in (0, 1, 2):
            raise ValueError("Invalid bedside")
        if type(alarm_utc) is not int or (
            alarm_utc != 0 and not now < alarm_utc <= MAX_ALARM_UTC
        ):
            raise ValueError(
                "Alarm time is outside the module's supported future dates"
            )
        query = {"utc": str(now), "time": str(alarm_utc), "cbu": str(cbu)}
        if alarm_utc:
            query["motor"] = "2"
        data = await self._request("GET", "/api/config/alarm", alarm_query=query)
        if data.get("success") is not True:
            raise AupingProtocolError("The module did not acknowledge the alarm change")

    async def get_config(self) -> ModuleConfig:
        """Read module identity and status without moving the bed."""
        data = await self._request("GET", "/api/config")
        if data.get("success") is False:
            raise AupingProtocolError("The module rejected the configuration read")
        name = data.get("name")
        mac = data.get("mac_address")
        firmware = data.get("firmware")
        if not isinstance(name, str) or not name.strip():
            raise AupingProtocolError("Missing module name")
        if not isinstance(mac, str) or not _MAC.fullmatch(mac):
            raise AupingProtocolError("Invalid module MAC address")
        cbu_type = _integer(data.get("cbu_type"))
        bed_type = _integer(data.get("bed_type"))
        if (
            cbu_type is None
            and bed_type is None
            and not name.strip().lower().startswith("auping connect")
        ):
            raise AupingProtocolError("Unexpected device configuration")
        return ModuleConfig(
            name=name.strip(),
            mac=mac.lower(),
            firmware=firmware if isinstance(firmware, str) else None,
            cbu_type=cbu_type,
            bed_type=bed_type,
            alarm_a_utc=_alarm_epoch(data.get("alarm_a_utc")),
            alarm_b_utc=_alarm_epoch(data.get("alarm_b_utc")),
            sync=_integer(data.get("sync")),
        )

    async def move(
        self,
        cbu: int,
        motors: Iterable[int],
        action: int,
        duration_ms: int,
        *,
        channel_count: int = 3,
    ) -> None:
        """Send one hardware-timed movement or stop every motor on the target."""
        if type(action) is not int or action not in (0, 1, 2):
            raise ValueError("Invalid action")
        if type(duration_ms) is not int:
            raise ValueError("Duration must be a whole number of milliseconds")
        if action == 0 and duration_ms != 0:
            raise ValueError("Stop requires a zero duration")
        await self._write_motor_frame(
            cbu, action, ((motor, duration_ms) for motor in motors), channel_count
        )

    async def raise_for_times(
        self, cbu: int, times: dict[int, int], *, channel_count: int = 3
    ) -> None:
        """Raise each selected motor for its own duration in a single request."""
        if not isinstance(times, dict) or not times:
            raise ValueError("Provide at least one motor number and duration")
        await self._write_motor_frame(cbu, 1, times.items(), channel_count)

    async def _write_motor_frame(
        self,
        cbu: int,
        action: int,
        motor_times: Iterable[tuple[int, int]],
        channel_count: int,
    ) -> None:
        times = {}
        for motor, duration in motor_times:
            if type(motor) is not int:
                raise ValueError("Invalid motor")
            if type(duration) is not int or duration < 0:
                raise ValueError("Each duration must be a nonnegative integer")
            times[motor] = duration
        if action and not any(times.values()):
            raise ValueError("Select at least one motor with a positive duration")
        sign = -1 if action == 2 else 1
        await self.move_signed(
            cbu, {m: sign * ms for m, ms in times.items()}, channel_count=channel_count
        )

    async def move_signed(
        self, cbu: int, times: dict[int, int], *, channel_count: int
    ) -> None:
        """Send a single frame with independent directions and motor run times."""
        if type(cbu) is not int or cbu not in (0, 1, 2):
            raise ValueError("Invalid bedside")
        if type(channel_count) is not int or channel_count not in (3, 5):
            raise ValueError("Invalid channel count")
        channels = range(1, channel_count + 1)
        if any(
            type(motor) is not int
            or motor not in channels
            or type(ms) is not int
            or abs(ms) > 30000
            for motor, ms in times.items()
        ):
            raise ValueError("Invalid motor or run time")
        payload: dict[str, Any] = {"CBU": cbu}
        for motor in channels:
            duration = times.get(motor, 0)
            payload[f"motor_{motor}"] = {
                "Action": 1 if duration > 0 else 2 if duration < 0 else 0,
                "TimeInMs": abs(duration),
            }
        data = await self._request("POST", "/api/cbu/motor/extended", payload)
        if data.get("success") is not True:
            raise AupingProtocolError("Module did not acknowledge the command")
