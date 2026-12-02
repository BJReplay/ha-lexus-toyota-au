# EV Range and Charging Data Plan

## Current integration state

The client already requests `/oneapi/v3/electric/status` for vehicles marked as EVs or advertising the `evBattery` feature. That response is retained as `snapshot.electric_status` and its values are merged with remote status before parsing.

`LexusAUStatus` already parses:

- battery level from `chargeRemainingAmount`
- electric range from `evTravelableDistance` or `evDistance`
- electric range with climate control from `evDistanceAC`
- an electric range unit from `evDistanceUnit`
- remaining charging time from `remainingChargeTime`

EV-capable vehicles now get sensors for interior temperature, total range, electric range, range with climate control, battery level, remaining charge time, decoded plug and connector states, and raw status-code sensors (disabled by default). The observed `plugStatus` codes map 12 to unplugged, 40 to plugged in and charging, and 45 to plugged in with charging complete. `connectorStatus=2` corresponds to disconnected, while `connectorStatus=5` corresponds to connected in both charging and charging-complete captures. Unmapped values remain `Unknown`; raw status-code entities remain available for users who enable them. Negative values in `plugStatus`, `connectorStatus`, `plugInHistory`, `remainingChargeTime`, `chargeRemainingAmount`, `evTravelableDistance`/`evDistance`, or `evDistanceAC` invalidate and suppress the electric-status response and are not exposed by the normalized model. At plug status 45, the completed realtime response also reported 100% battery, `remainingChargeTime=65535` (unavailable), and `connectorStatus=5`, matching the user's plugged-in, finished-charging observation. The app-reported 1 hour 20 minute estimate matched API `remainingChargeTime=80`, confirming minutes for the observed vehicle. The current interior-temperature reading comes from `remoteHvacInfo.temperaturelevel`; the separate `climate_settings.temperature` value is the HVAC setpoint. The existing `distance_to_empty` value comes from `distanceToEmpty` or `rage`; the user's current sensor reads 521 km, matching the app's petrol-range breakdown, so it is labelled Petrol range. Charging power and charge target are not yet normalized or exposed.

Total range is derived when the vehicle reports petrol and EV ranges with compatible units, so a partially reported range is not presented as total. If petrol range is absent, the EV range is used as total.

The snapshot also retains `ac_reservations` from the AC reservation endpoint. Do not treat this as an EV charging schedule unless the captured response confirms that meaning; it may describe air-conditioning reservations.

The EV realtime flow uses `POST /oneapi/v2/electric/realtime-status` with the Home Assistant-generated device ID in the `device-id` header, then polls `/oneapi/v3/electric/status?realtime-status=<appRequestNo>`. Captures show pending status `9`, followed about 30 seconds later by completed status `0`; the integration now makes that bounded poll and falls back to the standard electric-status request if the realtime request fails.

The Health report contains `maintenanceInformation.maintenanceRequired` and `maintenanceInformation.serviceDue`, which are exposed as a maintenance problem binary sensor and a service-status sensor. The service-history response only reports historical `serviceDate` entries, and the appointments response had no upcoming appointments. Neither confirms a next-service date, so no next-service date sensor is inferred from those fields.

## Observed app behavior

The phone app shows a headline distance to empty of **586 km** and a **79%** charge level. Its detail view breaks that range into **521 km petrol** and **65 km EV**, which add up to the headline total. This confirms the user-facing meaning of total range for this vehicle: petrol range plus EV range. The app does not expose a unit selector; the observed unit is kilometres and is likely regional.

The existing Home Assistant value confirms that `distance_to_empty` is the petrol component for this vehicle. The app's 586 km headline is the sum of that 521 km petrol range and the 65 km EV range. The integration now keeps the petrol-range sensor and reports a separate calculated total.

## Recommended implementation sequence

### 1. Confirm the payload contract

Use sanitized read-only captures for each available powertrain type (BEV, PHEV, and non-plug-in hybrid), including:

- remote status and electric status responses
- field names, nesting, units, timestamps, and null/zero behavior
- petrol and EV range units for each supported vehicle, and whether they are directly compatible for addition
- any explicit total-range, plug-connected, charging-state, charging-power, charge-limit, or completion-time fields
- capability flags that determine whether the electric endpoint is supported

Keep sample responses as redacted fixtures. Do not infer fields from another Lexus region or another vehicle model.

### 2. Keep normalized values and calculations safe

Total range, petrol range (`distance_to_empty`), electric range, range-with-climate, battery percentage, and remaining charge time are separate typed values. For plug-in vehicles, total range is derived from petrol plus EV range only when the units match. A BEV without petrol-range data uses its EV range. Missing or ambiguous range data remains unavailable rather than becoming a partial sum.

Add charging-state fields only after confirming their semantics. Likely candidates include plugged-in, actively charging, charging power, target charge, and estimated completion time, but these must not be assumed to exist. Missing data should remain unavailable rather than becoming zero or `off`.

The existing `distance_to_empty` entity key is retained for compatibility, but its translated display name is Petrol range. Validate the calculation against other supported powertrains before applying it universally, and retain the component values as separate sensors.

### 3. Expose useful Home Assistant entities

For vehicles with confirmed support, the integration now adds sensors for:

- Total range (derived from petrol plus EV range for supported plug-in vehicles)
- Petrol range (`distance_to_empty`)
- Electric range
- Electric range with climate control, when reported
- Battery level
- Remaining charge time, when reported
- Plug and connector states plus raw plug, plug-in history, and connector status codes; the raw-code entities are disabled by default and unmapped states remain `Unknown`
- Cabin temperature and climate setpoint, when their respective read endpoints report them

Use Home Assistant distance, percentage, and duration device classes and compatible units where the API supplies enough information. Preserve the API's unit rather than hardcoding kilometres from this one observation; the app's displayed unit appears regional, and Home Assistant can handle standard distance units. Add a charging binary sensor only for a confirmed boolean state; use a sensor for a richer state or charge power. Keep EV-only entities absent for unsupported vehicles rather than creating permanently empty entities.

The captured `POST /v1/remote/route/wake` has no request or response body and returns HTTP 200. It is exposed as an explicit Wake vehicle button; it does not automatically trigger a refresh because the vehicle wake is asynchronous. Use the existing Refresh vehicle button after the vehicle has had time to wake.

On Home Assistant startup, the first coordinator snapshot uses the ordinary electric-status GET instead of waiting for realtime polling. After platforms are set up, a background refresh performs the normal realtime POST and bounded poll; later refreshes keep the existing behavior.

### 4. Validate before expanding

Add fixture-based parser tests for BEV, PHEV, and non-EV payloads; missing optional fields; zero versus missing values; alternate supported units; and data split across the status and electric-status responses. Verify that optional endpoint failure does not break the core vehicle snapshot.

Range, battery, and charge-time sensors are implemented. The plug-state enum covers the observed unplugged, charging, and plugged-in/charging-complete values; the connector enum distinguishes disconnected and connected, not charging activity. Negative values in the observed charge-status, battery, or electric-range fields invalidate and suppress an electric-status response. Plug-in history and all three raw code sensors remain available but are disabled by default; existing user-enabled entities are not forcibly disabled by this default. Add charge power and charge target only as their payload contracts are confirmed. Keep polling cadence aligned with the existing coordinator and do not increase polling solely to make charging status appear more real-time without evidence that the backend supports it.

The captured `/oneapi/v2/telemetry` response also provides `nextService` as a distance value and unit; the integration exposes this as a distance-to-next-service sensor. This is not a service date. A date sensor should only be added after a captured Status/Health or service-history response confirms the corresponding date field.

## Open questions

- Are petrol and EV range units consistent across supported vehicles and regions, and do they follow account/app region?
- Does the same petrol-plus-EV total calculation apply to other supported plug-in models?
- Does the electric-status response report plugged-in/charging state, charge power, or a target/completion estimate?
- Which capability flag reliably distinguishes supported vehicles from those that merely return an empty electric-status response?
