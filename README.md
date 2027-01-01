# Lexus / Toyota AU integration for Home Assistant

<p align="center">
  <img src="https://github.com/BJReplay/ha-lexus-toyota-au/blob/main/images/Lexus-Logo.png?raw=true" alt="Lexus logo" height="44" />
  &nbsp;&nbsp;&nbsp;
  <img src="https://github.com/BJReplay/ha-lexus-toyota-au/blob/main/images/Toyota-Logo.png?raw=true" alt="Toyota logo" height="44" />
  &nbsp;&nbsp;&nbsp;
  <img src="https://github.com/BJReplay/ha-lexus-toyota-au/blob/main/images/ha.jpg?raw=true" alt="Home Assistant logo" height="44" />
</p>

[![Marketplace](https://img.shields.io/badge/HACS-Default-orange.svg?style=for-the-badge&logo=homeassistant&logoColor=white)](https://hacs.xyz/docs/marketplace/)
![Australia region](https://img.shields.io/badge/Region-Australia-0A84FF?style=for-the-badge)
![New Zealand region](https://img.shields.io/badge/Region-New_Zealand-0A84FF?style=for-the-badge)
![Cloud polling](https://img.shields.io/badge/IoT%20Class-cloud_polling-1f6feb?style=for-the-badge)
[![GitHub Release](https://img.shields.io/github/v/release/BJReplay/ha-lexus-toyota-au?style=for-the-badge)](https://github.com/BJReplay/ha-lexus-toyota-au/releases/latest)
[![hacs_downloads](https://img.shields.io/github/downloads/BJReplay/ha-lexus-toyota-au/latest/total?style=for-the-badge)](https://github.com/BJReplay/ha-lexus-toyota-au/releases/latest)
[![Endpoint Badge](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2FBJReplay%2Fha-lexus-toyota-au%2Frefs%2Fheads%2Fmain%2F.github%2Fbadges%2Fmax-downloads.json&style=for-the-badge)](https://github.com/BJReplay/ha-lexus-toyota-au/releases/latest)
[![GitHub License](https://img.shields.io/github/license/BJReplay/ha-lexus-toyota-au?style=for-the-badge&color=brightgreen)](https://github.com/BJReplay/ha-lexus-toyota-au?tab=Apache-2.0-1-ov-file)
[![GitHub commit activity](https://img.shields.io/github/commit-activity/y/BJReplay/ha-lexus-toyota-au?style=for-the-badge&color=0A84FF)](https://github.com/BJReplay/ha-lexus-toyota-au/commits/main/)
[![Tests](https://img.shields.io/github/actions/workflow/status/BJReplay/ha-lexus-toyota-au/tests.yml?branch=main&label=tests&style=for-the-badge)](https://github.com/BJReplay/ha-lexus-toyota-au/actions/workflows/tests.yml)
[![Maintenance](https://img.shields.io/maintenance/yes/2027?style=for-the-badge&color=brightgreen)](https://github.com/BJReplay/ha-lexus-toyota-au/commits/main/)
<!-- ha-marketplace:exclude-start -->
[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=BJReplay&repository=ha-lexus-toyota-au&category=integration)
<!-- ha-marketplace:exclude-end -->
This repository provides a Home Assistant custom integration for Lexus and Toyota Connected Australia services. It turns supported vehicle cloud features into native Home Assistant entities so you can use your vehicle in dashboards, scenes, scripts, notifications, automations, and history views such as tracking state changes over time.

> [!IMPORTANT]
> This integration targets the Lexus and Toyota Connected Australia platforms. Other regions use different auth flows and backend contracts and are not expected to work unchanged.  It is expected to work in New Zealand as NZ is understood to use the same platform.

## What this repo does

- Adds a Lexus / Toyota Connected AU integration to Home Assistant through `custom_components/lexus_toyota_au`.
- Exposes remote actions for day-to-day convenience.
- Surfaces live or last known vehicle state for dashboards and automations.
- Makes vehicle data part of normal Home Assistant history, so trends like tire pressure drift over time become visible.
- Uses fast command confirmation polling after actions, with jittered background polling and exponential backoff for regular refreshes.

## What you can do with it

| Area | Available in the integration |
| --- | --- |
| Remote control | Refresh vehicle, wake vehicle, lock doors, unlock doors, flash hazards, engine start, engine stop (lock controls follow the vehicle's reported capability) |
| Standard actions | Lock boot, unlock boot, flash headlights, sound horn, buzzer warning |
| Core status | Fuel level, fuel range, distance to next service, service due status, maintenance required, total range, odometer, trip A/B, caution count, last vehicle update |
| EV/PHEV data | Interior temperature, electric range, range with climate control, EV battery level, remaining charge time, plug state, raw charging status codes where reported, and a weekly calendar of paired charge schedules |
| Climate preferences | Queue remote-start target temperature, supported seat Heat/Vent/Off modes, defrost, steering-wheel heat, and extended runtime; save together with Apply Climate Preferences |
| Location | Last known vehicle location as a Home Assistant `device_tracker`, plus location timestamp/name when available |
| Vehicle openings | Front doors, rear doors, front windows, rear windows, boot, bonnet, moonroof |
| Tire data | Front left, front right, rear left, rear right, and spare tire pressure where reported |
| Automation fit | Native Home Assistant entities for dashboards, scripts, scenes, notifications, and HomeKit export |

## Automation ideas

- Surface tire pressure and odometer on a vehicle dashboard card.
- Track tire pressure over time and spot a slow leak before it becomes an annoying surprise.
- Show the vehicle on the Home Assistant map using the backend's last known location.
- Flash hazards from a dashboard tile to find the car in a crowded car park.
- Export explicit `Lock doors` and `Unlock doors` buttons through Home Assistant to HomeKit or Google Home.
- Build a morning scene that puts vehicle status next to weather, driveway presence, and charging information.

## Remote-start climate preferences

The **Remote start climate preferences** thermostat edits the saved preferences for your next remote start. Its **Auto** mode means use preferred settings, and **Off** means do not use them. **Neither mode starts or stops the vehicle**, and the thermostat does not report whether the car is currently heating or cooling. Existing engine controls remain separate and unchanged.

Set the target temperature and supported seat **Off / Heat / Vent** selectors, then press **Apply Climate Preferences** to save all queued changes together. Defrost, steering-wheel heat, rear seats, and extended runtime appear only when the vehicle reports support. Temperature limits and increments come from the vehicle's settings.

All edits, including Auto/Off, are queued locally until Apply. Changing a temperature or seat does not automatically enable preferred settings: queue Auto explicitly if desired. Starting the engine does not apply queued changes.

The controls display the draft; their `pending_changes`, `pending_change_count`, and `pending_error` attributes distinguish it from saved settings. The existing **Climate temperature setpoint** sensor displays the confirmed cloud value. Unapplied edits survive background refreshes but are discarded on Home Assistant restart or integration reload.

Apply reads the latest settings, preserves untouched fields, sends one complete settings update, and reads back the saved preferences. If saving fails or cannot be confirmed, Home Assistant reports an action error and retains the draft. An unconfirmed write may already have reached the cloud; check the official app or a later integration refresh before applying again. A capability or temperature-unit change may require correcting the draft before Apply. External edits appear on the normal full-refresh cadence without replacing your queued fields.

For a dashboard, replace these example entity IDs with those on your vehicle's device page:

```yaml
type: vertical-stack
cards:
  - type: thermostat
    entity: climate.my_vehicle_remote_start_climate_preferences
  - type: entities
    entities:
      - select.my_vehicle_remote_start_front_driver_seat
      - select.my_vehicle_remote_start_front_passenger_seat
      - switch.my_vehicle_remote_start_front_defrost
      - button.my_vehicle_apply_climate_preferences
```
<!-- ha-marketplace:exclude-start -->
## Install with Marketplace

Marketplace is the recommended path.

1. Open the Marketplace in Home Assistant.
2. Go to `Settings, Marketplace`.
3. Near the top-right corner, click on `Add from link`.
4. Paste in `https://github.com/BJReplay/ha-lexus-toyota-au`.
5. Install `Lexus / Toyota Connected AU`.
6. Choose Lexus or Toyota, then enter that brand's connected-services account details.
<!-- ha-marketplace:exclude-end -->
### Disabled Sensors

Some sensors are installed as disabled by default:

- Connector status code
- Plug status code
- Plug-in history code

These raw-code sensors are associated with EVs and PHEVs. The enabled **Plug status** and **Connector status** sensors provide decoded descriptions where known.

The **Charge schedule** calendar shows recurring local-time charging windows when both a "start at" and a "finish by" schedule are enabled for the same weekdays. It does not represent unscheduled or manual charging.

## After Setup

Startup and automatic polling read the standard cloud status without initiating realtime EV requests. EV/PHEV readings may remain at their last uploaded values until the vehicle sends another update. Charging and driving (reported engine running or positive vehicle speed) use focused one-minute polls; full snapshots keep the configured background interval (five minutes by default).  The update frequency can be modified after installation by setting the options for the integration.  A longer update frequency will delay the detection of driving or charging.

Temporary refresh failures (HTTP 5xx, 408, 429, connection errors or timeouts) keep the last successfully fetched values visible. These are cached, not newly confirmed readings: the failed poll is still logged and retried with backoff. Authentication, permission and other non-transient errors still make entities unavailable. Cached display values do not guarantee that vehicle commands will succeed during an outage.

**Refresh vehicle** explicitly requests a fresh vehicle upload and, for supported EVs/PHEVs, realtime electric status. It performs a full refresh even while charging or driving. If the realtime request fails or times out, the integration logs a warning and falls back to standard electric status, which may still be stale. Command confirmation does not request realtime electric status, although it retains the remote refresh requests associated with your command.

Avoid frequently automating **Refresh vehicle** or **Wake vehicle**: active vehicle requests may contribute to 12-volt battery drain. Using standard cloud status for automatic polling reduces active requests; it does not guarantee that battery drain cannot occur.

After setup, start with:

1. `Refresh vehicle`
2. `Lock doors`
3. `Unlock doors`
4. Sensor and binary sensor checks on your Lexus device page
<!-- ha-marketplace:exclude-start -->
## Manual install

If you prefer not to use Marketplace, copy `custom_components/lexus_toyota_au` into your Home Assistant config directory under:

```text
custom_components/lexus_toyota_au
```

Then restart Home Assistant and add `Lexus / Toyota Connected AU` from `Settings -> Devices & Services`.
<!-- ha-marketplace:exclude-end -->
## What you need

- Home Assistant 2026.11 or later
- A Lexus or Toyota vehicle/account with the relevant connected services enabled
- Your VIN, if you have more than one vehicle in your account

## Authentication and one-time codes

The integration saves and refreshes its authentication tokens so it can normally restore the session after Home Assistant restarts. If the service rejects an expired or revoked refresh token, Home Assistant will ask you to authenticate again.

When Lexus or Toyota asks for a one-time code, choose a delivery method if the account offers one. Phone is the default; the last method you selected is preselected the next time authentication is needed. Enter the code sent using that method.

If a code expires or does not arrive, choose **Request a new code** to restart authentication and request another challenge. Choose **Cancel authentication** to close the current flow; the integration will still need successful reauthentication before it can resume.
<!-- ha-marketplace:exclude-start -->
## Notes for contributors

- Stable user-facing features should feel like normal Home Assistant entities, not debugging hooks.
- An exception to this are enums such as Connector status code, Plug status code and so on, or behavious such as on additional Lexus or Toyota AU models; issues and pull requests are welcomed, and reporting raw states here helps the integration mature.
- Different vehicles in different model years use different API end points, and the only way to discover what they are is through detailed debugging.  If you are comfortable doing this sort of debugging, are familiar with running Home Assistant in a dev container, and are capable of running your phone in a mode where you can debug it, contact the maintainer via PM at [community.home-assistant.io](http://community.home-assistant.io/) for further details.
- This is an AU only integration - the underlying end points are AU only, and differ from North America and Europe in authentication, end points, and API.
- PRs are welcome.
- Test coverage is incomplete, but new submissions should be as fully tested as possible; new code should test outside of home assistant, and should be tested against a live vehicle.
- AI assistance is acceptable, but AI slop coded issues or PRs are not welcome and may be closed with little or no comment.
<!-- ha-marketplace:exclude-end -->
## Legal and safety

- This is an unofficial community project. It is not affiliated with, endorsed by, or supported by Lexus, Toyota Motor Corporation, Toyota Connected, Home Assistant, Nabu Casa, the Open Home Foundation, or their affiliates.
- Lexus names, marks, connected-service software, and related intellectual property belong to their respective owners.
- Toyota names, marks, connected-service software, and related intellectual property belong to their respective owners.
- Home Assistant names, marks, software, and related intellectual property belong to their respective owners.
- The Lexus and Toyota and Home Assistant logos shown in this README are displayed for identification only; all underlying trademarks remain the property of their respective owners, and have been sourced from logos identified as open source.
- This integration can send real commands to a real vehicle. Use it carefully, test new automations in a safe environment, and assume remote-service behavior may change without notice.
- This repository is provided as-is, without warranty of any kind, and the maintainers accept no liability for vehicle behavior, service changes, account issues, or third-party intellectual-property claims arising from use of this project.

## Credits

- Inspired by [Kyry11's](https://github.com/Kyry11) [first cut](https://github.com/kyry11/lex-ass) I knew it could be done.
- I borrowed heavily from the leaders to make this multi-brand.
  - Toyota EU references:
    - [pytoyoda API](https://github.com/pytoyoda/pytoyoda)
    - [HA Toyota (EU)](https://github.com/pytoyoda/ha_toyota)
  - Toyota NA reference:
    - [HA Toyota (NA)](https://github.com/widewing/ha-toyota-na)
