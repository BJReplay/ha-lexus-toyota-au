"""Protocol constants captured from the Lexus Australia Android app."""

AUTH_BASE_URL = "https://login.lexusdriverslogin.com.au"
OPENIDM_BASE_URL = "https://login.lexusdriverslogin.com.au"
API_BASE_URL = "https://onecdn.telematicsct.com.au"

AUTHENTICATE_PATH = "/json/realms/root/realms/tmca/authenticate?authIndexType=service&authIndexValue=signin_2.0"
AUTHORIZE_PATH = "/oauth2/realms/root/realms/tmca/authorize"
ACCESS_TOKEN_PATH = "/oauth2/realms/root/realms/tmca/access_token"
PASSWORD_CHECK_PATH = "/openidm/endpoint/passwordService?_action=checkPassword"

ACCOUNT_PATH = "/oneapi/v4/account"
VEHICLE_GUID_PATH = "/oneapi/v2/vehicle/guid"
REMOTE_STATUS_PATH = "/v1/remote/route/status"
REMOTE_ENGINE_STATUS_PATH = "/v1/remote/route/engine-status"
CLIMATE_SETTINGS_PATH = "/v1/remote/route/climate-settings"
AC_RESERVATION_PATH = "/v1/remote/route/ac-reservation"
ELECTRIC_STATUS_PATH = "/oneapi/v3/electric/status"
TELEMETRY_V2_PATH = "/oneapi/v2/telemetry"
VEHICLE_HEALTH_PATH = "/oneapi/v1/vehiclehealth/status"

# Existing command routes remain provisional until current write captures are available.
REMOTE_REFRESH_PATH = "/v1/global/remote/refresh-status"
REMOTE_COMMAND_PATH = "/v1/global/remote/command"

CLIENT_ID = "oneapp"
REDIRECT_URI = "com.toyota.oneapp:/oauth2Callback"
TOKEN_BASIC_AUTH = "Basic b25lYXBwOm9uZWFwcA=="
AUTH_API_VERSION = "resource=2.1, protocol=1.0"
FORGEROCK_VERSION = "2025.05.05"

APP_VERSION = "13.6.0"
USER_AGENT = "okhttp/5.3.2"
AUTH_USER_AGENT = USER_AGENT
OS_NAME = "Android"
OS_VERSION = "15"
LOCALE = "en-AU"
DEVICE_TIMEZONE = "AEST"
DEVICE_TYPE = "android"
DEVICE_MODEL = "Home Assistant"
APP_LABEL = "com.au.lexus.oneapp"
BRAND = "L"
CHANNEL = "ONEAPP"
X_API_KEY = "j5YG2eT7pQ1Qx50UfcdYroPvhpEpyF8D9XUYoHe0"

COMMAND_DOOR_LOCK = "door-lock"
COMMAND_DOOR_UNLOCK = "door-unlock"
COMMAND_ENGINE_START = "engine-start"
COMMAND_ENGINE_STOP = "engine-stop"
COMMAND_HAZARD_ON = "hazard-on"
COMMAND_HAZARD_OFF = "hazard-off"
COMMAND_TRUNK_LOCK = "trunk-lock"
COMMAND_TRUNK_UNLOCK = "trunk-unlock"
COMMAND_HEADLIGHT_ON = "headlight-on"
COMMAND_HEADLIGHT_OFF = "headlight-off"
COMMAND_SOUND_HORN = "sound-horn"
COMMAND_BUZZER_WARNING = "buzzer-warning"
COMMAND_VALUE_ON = 1
COMMAND_VALUE_OFF = 2
