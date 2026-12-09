"""Protocol constants shared by the Toyota and Lexus Australia clients."""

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
REMOTE_WAKE_PATH = "/v1/remote/route/wake"
AC_RESERVATION_PATH = "/v1/remote/route/ac-reservation"
ELECTRIC_STATUS_PATH = "/oneapi/v3/electric/status"
ELECTRIC_REALTIME_STATUS_PATH = "/oneapi/v2/electric/realtime-status"
TELEMETRY_V2_PATH = "/oneapi/v2/telemetry"
TELEMETRY_V3_PATH = "/oneapi/v3/telemetry"
TELEMETRY_TIRE_PRESSURE_PATH = "/oneapi/v1/telemetry/tires/pressure"
VEHICLE_ALERTS_PATH = "/oneapi/v1/vehicle-alerts"
VEHICLE_HEALTH_PATH = "/oneapi/v1/vehiclehealth/status"
VEHICLE_HEALTH_REPORT_PATH = "/oneapi/v1/vehiclehealth/report"
TOYOTA_GRAPHQL_URL = "https://api.telematicsct.com.au/graphql"
TOYOTA_GRAPHQL_API_KEY = "da2-y6shvorpabak5ddayvx2nyqz6i"
TOYOTA_GRAPHQL_OPERATION_NAME = "GetVehicleStatus"
TOYOTA_GRAPHQL_QUERY = """query GetVehicleStatus($vin: String!) {
  getVehicleStatus(vin: $vin) {
    vin
    lastUpdateDateTime
    vehicleState {
      lastUpdateDateTime
      driverPosition
      doors {
        driverSide { lock { status } position { status } }
        passengerSide { lock { status } position { status } }
        rearDriverSide { lock { status } position { status } }
        rearPassengerSide { lock { status } position { status } }
      }
      windows {
        driverSide { position { status } }
        passengerSide { position { status } }
        rearDriverSide { position { status } }
        rearPassengerSide { position { status } }
      }
      hatch { lock { status } position { status } }
      hood { position { status } }
      moonroof { position { status } }
      lamps { head { status } tail { status } hazard { status } }
      sensors { intrusion { status } inclination { status } }
      interiorCheck { rearSeatRemainder { status } humanDetection { status } }
      trunk { lock { status } position { status } }
      tailgate { lock { status } position { status } }
      glassHatch { position { status } }
      tires {
        rearRight { psi displayLowTirePressureWarning bar kpa }
        lastUpdateDateTime
        inVehicleSettings
        frontLeft { psi kpa bar displayLowTirePressureWarning }
        frontRight { psi kpa bar displayLowTirePressureWarning }
        rearLeft { psi kpa bar displayLowTirePressureWarning }
        spare { psi kpa bar displayLowTirePressureWarning }
      }
      engine { lastUpdateBy startTime stopTime running lastUpdateDateTime status }
    }
    tripdetails {
      lastUpdateDateTime
      tripA { value unit }
      tripB { unit value }
      tripCount { unit value }
    }
    location { latitude longitude lastUpdateDateTime }
    telemetry {
      lastUpdateDateTime
      odo { unit value }
      fugage { unit value }
      range { unit value }
      totalAverageFuelConsumption { unit value }
      averageFuelConsumptionSinceStart { unit value }
    }
    electric {
      lastUpdateDateTime
      battery {
        chargeRemainingAmount { unit value }
        powerSupplyPossibleTime { unit value }
        travelableDistance { unit value }
        travelableDistanceSubtractionRate { unit value }
        travelableDistanceAC { unit value }
        mileageDuringTrip { unit value }
        cruisingRangeSubtractionRate { unit value }
        averageConsumptionSinceStart { unit value }
        plugInEnergy { unit value }
        stateOfChargeDisplay { unit value }
      }
      charging {
        chargeType
        chargingStatus
        chargingState
        remainingChargeTime { unit value }
        remainingChargeTimeTo80Percent { unit value }
        acChargePowerTotal { unit value }
        dcChargePowerTotal { unit value }
        actualChargingRate { unit value }
        connector { status plugInInfo plugStatus }
        chargeSettings {
          schedules { enabled settingId startTime endTime daysOfTheWeek status nextChargeSettingId }
          maxACCurrent { value setting }
          maxDCPower { value setting }
          electricSupplyModeLimit { value setting }
          targetLimit { value unit }
          acCurrentSelections { key enabled }
          dcPowerSelections { key enabled }
          electricSupplyLimitSelections { key enabled }
          lastUpdateDateTime
        }
        maxChargeCurrent { value setting }
        dcChargingPowerSetting { value setting }
        limitSelectionNumbers
        limitSelectionValues
        lastUpdateDateTime
      }
      gasoline {
        powerSupplyPossibleTime { unit value }
        travelableDistance { unit value }
      }
    }
  }
}"""

REMOTE_REFRESH_PATH = "/v1/remote/route/refresh-status"
REMOTE_COMMAND_PATH = "/v1/remote/route/command"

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
