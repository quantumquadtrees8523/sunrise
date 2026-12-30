"""Names and settings in one place. The domain is a working name: change it here only."""

DOMAIN = "sunrise"
NAME = "Sunrise"
VERSION = "0.10.1"
MIN_HA_VERSION = "2026.10.0"

LLM_API_ID = DOMAIN  # MCP endpoint: /api/mcp/sunrise
LLM_API_NAME = NAME

DATA_FOLDER = DOMAIN  # <config>/sunrise/, outside custom_components
SHIPPED_SKILLS = "bundled_skills"  # inside this integration: the product's copies

ACT_CUTOFF_S = 6.0  # how long `act` waits for a device to show the change
RELOAD_WAIT_S = 3.0  # after a reload, before reading the entry and its entities back

# Locks, alarms and garage doors move only with the person's yes in the same conversation (rule S2).
GUARDED_DOMAINS = ("lock", "alarm_control_panel")
GUARDED_DEVICE_CLASSES = ("garage", "door", "gate")
# A discovered integration that can make any of these is accepted only with the owner's yes for that device.
# Covers count because doors and gates are covers, and which kind it is only shows once it's added.
GUARDED_PLATFORMS = (*GUARDED_DOMAINS, "cover", "climate", "water_heater", "valve")

# Where a device Home Assistant found by itself (its Discovered list) came from. Not user, reauth,
# reconfigure, import, ignore or system: those aren't discoveries waiting for a yes.
DISCOVERY_SOURCES = ("zeroconf", "dhcp", "ssdp", "bluetooth", "homekit", "usb", "mqtt", "integration_discovery",
                     "discovery", "hassio", "hardware", "esphome")
# The parts of Home Assistant that find devices of any brand by themselves, all the time (default_config loads them).
DISCOVERERS = ("zeroconf", "ssdp", "dhcp", "bluetooth", "usb")

# Options (Settings > Devices & services > Sunrise > Configure). Off: the read tools see only what's exposed to
# voice assistants, like everything else Sunrise does (access.py).
CONF_READ_UNEXPOSED = "read_unexposed"
READ_UNEXPOSED_DEFAULT = True

# Lights that follow people (follow.py). Off until an administrator turns it on, here or by asking.
CONF_FOLLOW = "lights_follow"
FOLLOW_DEFAULT = False
CONF_FOLLOW_ROOMS = "lights_follow_rooms"  # area ids; none means every room

# The house's place for keys and passwords, when it has one: Console's vault (its tool `vault`, its settings tab Keys),
# from this version of Console on. Sunrise keeps no secret itself; a refused one is pointed there (store.SecretRefused).
VAULT_INTEGRATION = "console"
VAULT_SINCE = "0.41.0"

# The opt-in cloud mode seam (see cloud.py). Off by default and nothing implements it yet.
CONF_CLOUD_MODE = "cloud_mode"
CLOUD_MODE_DEFAULT = False
