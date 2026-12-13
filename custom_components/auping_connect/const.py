"""Configuration shared by the standalone Auping Connect integration."""

DOMAIN = "auping_connect"
CONF_BASE = "base"
CONF_SECOND_BASE = "second_base"
CONF_SYNCHRONIZED = "synchronized"
CONF_DURATION = "duration_ms"
CONF_LAYOUT_CODES = "layout_codes"
DEFAULT_DURATION = 1000
MAX_DURATION = 30000
CONF_TRAVEL = "travel_ms"
CONF_START_DELAY = "start_delay_ms"
CONF_SNOOZE = "snooze_minutes"
DEFAULT_SNOOZE = 9
DEFAULT_START_DELAY_MS = {1: 1500, 2: 1500, 3: 1000, 4: 0, 5: 0}
# Initial drawing scales from 1.1.0, now adjustable per section and direction.
DEFAULT_TRAVEL_MS = {1: 8000, 2: 12000, 3: 10000, 4: 6000, 5: 10000}
