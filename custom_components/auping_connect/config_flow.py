"""Connect a paired bridge and confirm which motor controls to expose."""

from __future__ import annotations

import re
from typing import Any

import probatio as vol
from homeassistant import config_entries
from homeassistant.const import CONF_API_KEY, CONF_HOST
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .api import (
    AupingAuthError,
    AupingClient,
    AupingConnectionError,
    AupingProtocolError,
    ModuleConfig,
    normalize_host,
)
from .calibration import calibration_key, fitted_motors, timing
from .const import (
    CONF_BASE,
    CONF_DURATION,
    CONF_LAYOUT_CODES,
    CONF_SECOND_BASE,
    CONF_START_DELAY,
    CONF_SYNCHRONIZED,
    CONF_TRAVEL,
    DEFAULT_DURATION,
    DOMAIN,
    MAX_DURATION,
)
from .layout import controls_for_layout, detect_layout, validate_layout
from .wake_settings import CONF_ALARM_SETTINGS

PROFILES = {
    "1m": "1M",
    "2m": "2M",
    "3m": "3M",
    "royal2": "Royal 2M",
    "royal5": "Royal 5M",
}
PASSWORD = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)
DURATION = selector.NumberSelector(
    selector.NumberSelectorConfig(
        min=1,
        max=MAX_DURATION,
        step=1,
        mode=selector.NumberSelectorMode.BOX,
        unit_of_measurement="ms",
    )
)


def _seconds_selector(minimum: float) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum,
            max=MAX_DURATION / 1000,
            step=0.1,
            mode=selector.NumberSelectorMode.BOX,
            unit_of_measurement="s",
        )
    )


TRAVEL_SECONDS = _seconds_selector(0.1)
DELAY_SECONDS = _seconds_selector(0.0)


class AupingConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Use the code under the Share QR in the original Auping Connect app."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> AupingOptionsFlow:
        """Create the travel time calibration dialog."""
        return AupingOptionsFlow()

    def __init__(self) -> None:
        self.connection: dict[str, str] = {}
        self.module: ModuleConfig
        self.detected: dict | None = None
        self.discovery_host = ""

    @callback
    def is_matching(self, other_flow: AupingConfigFlow) -> bool:
        """Recognize updated mDNS announcements for the same HTTP endpoint."""
        return bool(
            self.discovery_host and self.discovery_host == other_flow.discovery_host
        )

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> FlowResult:
        """Show the discovered module and ask for its sharing code."""
        address = str(discovery_info.ip_address)
        if ":" in address:
            address = f"[{address}]"
        port = discovery_info.port or 80
        self.discovery_host = normalize_host(f"{address}:{port}")
        self._async_abort_entries_match({CONF_HOST: self.discovery_host})
        hostname = discovery_info.hostname.rstrip(".").lower()
        self._async_abort_entries_match(
            {CONF_HOST: hostname if port == 80 else f"{hostname}:{port}"}
        )
        if self.hass.config_entries.flow.async_has_matching_flow(self):
            return self.async_abort(reason="already_in_progress")
        self.context["title_placeholders"] = {
            "name": discovery_info.name.split("._http.", 1)[0]
        }
        return await self.async_step_user()

    async def async_step_user(self, user_input: dict | None = None) -> FlowResult:
        return await self._connection_step("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict | None = None
    ) -> FlowResult:
        return await self._connection_step("reconfigure", user_input)

    async def async_step_reauth(self, entry_data: dict) -> FlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict | None = None
    ) -> FlowResult:
        return await self._connection_step("reauth_confirm", user_input)

    async def _connection_step(self, step: str, user_input: dict | None) -> FlowResult:
        entry = None
        if step == "reconfigure":
            entry = self._get_reconfigure_entry()
        elif step == "reauth_confirm":
            entry = self._get_reauth_entry()
        default_host = entry.data[CONF_HOST] if entry else self.discovery_host
        errors = {}
        if user_input is not None:
            default_host = user_input.get(CONF_HOST, default_host)
            key = user_input.get(CONF_API_KEY, "").strip()
            if step == "reconfigure" and not key:
                key = entry.data[CONF_API_KEY]
            if re.fullmatch(r"[!-~]{8}", key) is None:
                errors[CONF_API_KEY] = "key_length"
            else:
                try:
                    host = normalize_host(default_host)
                    client = AupingClient(async_get_clientsession(self.hass), host, key)
                    self.module = await client.get_config()
                except ValueError:
                    errors[CONF_HOST] = "invalid_host"
                except AupingAuthError:
                    errors["base"] = "invalid_auth"
                except AupingConnectionError:
                    errors["base"] = "cannot_connect"
                except AupingProtocolError:
                    errors["base"] = "invalid_module"
                else:
                    existing = await self.async_set_unique_id(self.module.mac)
                    self.connection = {CONF_HOST: host, CONF_API_KEY: key}
                    if entry is None:
                        if (
                            self.source == config_entries.SOURCE_ZEROCONF
                            and existing is not None
                            and existing.source != config_entries.SOURCE_IGNORE
                            and existing.data[CONF_HOST] != host
                        ):
                            # The owner supplied a working key at the new address;
                            # only the module's actual MAC identifies the saved bed.
                            return self.async_update_reload_and_abort(
                                existing,
                                data_updates=self.connection,
                                reason="reconfigure_successful",
                            )
                        self._abort_if_unique_id_configured()
                    else:
                        self._abort_if_unique_id_mismatch()
                    if step == "reauth_confirm":
                        return self.async_update_reload_and_abort(
                            entry, data_updates=self.connection
                        )
                    self.detected = detect_layout(self.module)
                    if self.detected is None:
                        return await self.async_step_manual_layout()
                    return await self.async_step_layout()
        fields = {}
        if step != "reauth_confirm":
            fields[vol.Required(CONF_HOST, default=default_host)] = str
        fields[
            (vol.Optional if step == "reconfigure" else vol.Required)(CONF_API_KEY)
        ] = PASSWORD
        return self.async_show_form(
            step_id=step, data_schema=vol.Schema(fields), errors=errors
        )

    def _saved(self) -> dict:
        if self.source == config_entries.SOURCE_RECONFIGURE:
            return dict(self._get_reconfigure_entry().data)
        return {}

    async def async_step_layout(self, user_input: dict | None = None) -> FlowResult:
        """Confirm the layout reported by the module without running any motors."""
        assert self.detected is not None
        base = PROFILES[self.detected[CONF_BASE]]
        second = self.detected[CONF_SECOND_BASE]
        if second == "none":
            summary = f"Single {base}"
        else:
            mode = (
                "synchronized"
                if self.detected[CONF_SYNCHRONIZED]
                else "independently adjustable"
            )
            summary = f"{base} + {PROFILES[second]} ({mode})"
        duration = self._saved().get(CONF_DURATION, DEFAULT_DURATION)
        errors = {}
        if user_input is not None:
            duration = user_input[CONF_DURATION]
            if float(duration).is_integer() and 1 <= duration <= MAX_DURATION:
                return self._finish(self.detected, int(duration))
            errors[CONF_DURATION] = "invalid_duration"
        return self.async_show_form(
            step_id="layout",
            errors=errors,
            data_schema=vol.Schema(
                {vol.Required(CONF_DURATION, default=duration): DURATION}
            ),
            description_placeholders={"layout": summary},
        )

    async def async_step_manual_layout(
        self, user_input: dict | None = None
    ) -> FlowResult:
        """Allow the owner to describe layouts whose firmware codes are unknown."""
        previous: dict[str, Any] = self._saved()
        errors = {}
        if user_input is not None:
            previous.update(user_input)
            layout = {
                key: user_input[key]
                for key in (CONF_BASE, CONF_SECOND_BASE, CONF_SYNCHRONIZED)
            }
            duration = user_input[CONF_DURATION]
            try:
                validate_layout(**layout)
            except ValueError:
                errors["base"] = "invalid_layout"
            else:
                if float(duration).is_integer() and 1 <= duration <= MAX_DURATION:
                    return self._finish(layout, int(duration))
                errors[CONF_DURATION] = "invalid_duration"
        profile_choices = [
            {"value": key, "label": name} for key, name in PROFILES.items()
        ]
        base_field = (
            vol.Required(CONF_BASE, default=previous[CONF_BASE])
            if CONF_BASE in previous
            else vol.Required(CONF_BASE)
        )
        return self.async_show_form(
            step_id="manual_layout",
            errors=errors,
            data_schema=vol.Schema(
                {
                    base_field: selector.SelectSelector(
                        selector.SelectSelectorConfig(options=profile_choices)
                    ),
                    vol.Required(
                        CONF_SECOND_BASE, default=previous.get(CONF_SECOND_BASE, "none")
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                {"value": "none", "label": "No second base"},
                                *profile_choices,
                            ]
                        )
                    ),
                    vol.Required(
                        CONF_SYNCHRONIZED,
                        default=previous.get(CONF_SYNCHRONIZED, False),
                    ): bool,
                    vol.Required(
                        CONF_DURATION,
                        default=previous.get(CONF_DURATION, DEFAULT_DURATION),
                    ): DURATION,
                }
            ),
        )

    def _finish(self, layout: dict, duration: int) -> FlowResult:
        data = {
            **self.connection,
            **layout,
            CONF_DURATION: duration,
            CONF_LAYOUT_CODES: [
                self.module.cbu_type,
                self.module.bed_type,
                self.module.sync,
            ],
        }
        if self.source == config_entries.SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            options = dict(entry.options)
            if any(entry.data.get(k) != v for k, v in layout.items()):
                # Automatic movement must be configured for the new physical layout.
                options.pop(CONF_ALARM_SETTINGS, None)
            return self.async_update_reload_and_abort(
                entry,
                options=options,
                data_updates=data,
                reload_even_if_entry_is_unchanged=False,
            )
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=self.module.name, data=data)


class AupingOptionsFlow(config_entries.OptionsFlowWithReload):
    """Edit measured travel times and reload the module's timing estimates."""

    def __init__(self) -> None:
        self._initial_values: dict[str, float] = {}
        self._layout: tuple[str, str, bool] | None = None

    async def async_step_init(self, user_input: dict | None = None) -> FlowResult:
        entry = self.config_entry
        layout = (
            entry.data[CONF_BASE],
            entry.data[CONF_SECOND_BASE],
            entry.data[CONF_SYNCHRONIZED],
        )
        controls = controls_for_layout(*layout)
        travel = dict(entry.options.get(CONF_TRAVEL, {}))
        delays = dict(entry.options.get(CONF_START_DELAY, {}))
        fields = {}
        errors = {}
        if (
            user_input is not None
            and self._layout is not None
            and self._layout != layout
        ):
            # A reconfiguration can reassign the same numbered channel to another
            # actuator. Show the current bed before accepting any old field values.
            user_input = None
            self._initial_values.clear()
            errors["base"] = "layout_changed"
        self._layout = layout
        submitted = {}
        for side, motor in fitted_motors(controls):
            key = calibration_key(side, motor)
            saved_up, saved_down, saved_delay = timing(entry.options, side, motor)
            up_field = f"motor_{key}_up"
            down_field = f"motor_{key}_down"
            delay_field = f"motor_{key}_start_delay"
            for field, ms, number_selector in (
                (up_field, saved_up, TRAVEL_SECONDS),
                (delay_field, saved_delay, DELAY_SECONDS),
                (down_field, saved_down, TRAVEL_SECONDS),
            ):
                current = ms / 1000
                seconds = (user_input or {}).get(field, current)
                # Preserve a quick edit to a number entity if this form left its field untouched.
                if seconds == self._initial_values.get(field):
                    seconds = current
                self._initial_values[field] = current
                submitted[field] = seconds
                fields[vol.Required(field, default=seconds)] = number_selector
                if user_input is not None and not (seconds * 10).is_integer():
                    errors[field] = "travel_time_step"
            if user_input is None or any(
                field in errors for field in (up_field, down_field, delay_field)
            ):
                continue
            up = round(submitted[up_field] * 1000)
            down = round(submitted[down_field] * 1000)
            delay = round(submitted[delay_field] * 1000)
            if not 0 <= delay < up:
                errors[delay_field] = "start_delay_range"
            travel[key] = [up, down]
            delays[key] = delay
        if user_input is not None and not errors:
            options = {**entry.options, CONF_TRAVEL: travel, CONF_START_DELAY: delays}
            if (
                options != entry.options
                and entry.state is config_entries.ConfigEntryState.LOADED
                and not entry.runtime_data.stationary(0)
            ):
                errors["base"] = "bed_moving"
            else:
                return self.async_create_entry(data=options)
        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(fields), errors=errors
        )
