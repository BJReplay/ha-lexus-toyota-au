# Lexus / Toyota AU integration for Home Assistant
<p align="center">
  <img src="/images/Lexus-Logo.png" alt="Lexus logo" height="44" />
  &nbsp;&nbsp;&nbsp;
  <img src="/images/Toyota-Logo.png" alt="Toyota logo" height="44" />
  &nbsp;&nbsp;&nbsp;
  <img src="/images/ha.jpg" alt="Home Assistant logo" height="44" />
</p>

**Lexus app is clunky, has promotional context and is slow to log into. Home Assistant is super flexible.**

[![HACS custom repository](https://img.shields.io/badge/HACS-Custom%20Repository-41BDF5?style=for-the-badge&logo=homeassistant&logoColor=white)](https://hacs.xyz/) ![Australia region](https://img.shields.io/badge/Region-Australia-0A84FF?style=for-the-badge) ![Cloud polling](https://img.shields.io/badge/IoT%20Class-cloud_polling-1f6feb?style=for-the-badge)

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=BJReplay&repository=ha-lexus-toyota-au&category=integration)

This repository provides a Home Assistant custom integration for Toyota and Lexus Connected Australia services. It turns supported vehicle cloud features into native Home Assistant entities so you can use your vehicle in dashboards, scenes, scripts, notifications, HomeKit bridges, automations, and history views such as tracking state changes over time.

> [!IMPORTANT]
> This integration targets the Toyota and Lexus Connected Australia platforms. Other regions use different auth flows and backend contracts and are not expected to work unchanged.

```mermaid
flowchart LR
    Car["Toyota or Lexus vehicle"] <--> Cloud["Connected AU cloud"]
    Cloud <--> Integration["Lexus / Toyota Connected AU integration"]
    Integration --> Entities["Lock, buttons, sensors, binary sensors"]
    Entities --> HA["Home Assistant"]
    HA --> Dash["Dashboards and notifications"]
    HA --> Auto["Automations and scripts"]
    HA --> HK["HomeKit bridge"]
```

## What this repo does

- Adds a Lexus / Toyota Connected AU integration to Home Assistant through `custom_components/lexus_toyota_au`.
- Exposes remote actions for day-to-day convenience, not just raw API experiments.
- Surfaces live vehicle state for dashboards and automations.
- Makes vehicle data part of normal Home Assistant history, so trends like tire pressure drift over time become visible.
- Uses fast command confirmation polling after actions, with jittered background polling and exponential backoff for regular refreshes.

## What you can do with it

| Area | Available in the integration |
| --- | --- |
| Remote control | Refresh vehicle, wake vehicle, lock doors, unlock doors, flash hazards, engine start, engine stop (lock controls follow the vehicle's reported capability) |
| Trial actions | Lock boot, unlock boot, flash headlights, sound horn, buzzer warning |
| Core status | Fuel level, petrol range, distance to next service, service due status, maintenance required, total range, odometer, trip A/B, caution count, last vehicle update |
| EV/PHEV data | Interior temperature, electric range, range with climate control, EV battery level, remaining charge time, plug state, and raw charging status codes where reported |
| Climate data | Current climate temperature setpoint where reported; climate controls are not exposed |
| Location | Last known vehicle location as a Home Assistant `device_tracker`, plus location timestamp/name when available |
| Vehicle openings | Front doors, rear doors, front windows, rear windows, boot, bonnet, moonroof |
| Tire data | Front left, front right, rear left, rear right, and spare tire pressure where reported |
| Automation fit | Native Home Assistant entities for dashboards, scripts, scenes, notifications, and HomeKit export |

## Automation ideas

- Lock the car automatically when the house switches to night mode.
- Raise a notification if the boot, bonnet, or moonroof is still open after everyone leaves.
- Surface tire pressure and odometer on a vehicle dashboard card.
- Track tire pressure over time and spot a slow leak before it becomes an annoying surprise.
- Show the Lexus on the Home Assistant map using the backend's last known location.
- Flash hazards from a dashboard tile to find the car in a crowded car park.
- Export explicit `Lock doors` and `Unlock doors` buttons through Home Assistant to HomeKit.
- Build a morning scene that puts vehicle status next to weather, driveway presence, and charging information.

## Install with HACS

HACS is the recommended path.

1. Open HACS in Home Assistant.
2. Go to `Integrations`.
3. Open the menu in the top-right corner, then choose `Custom repositories`.
4. Add `https://github.com/BJReplay/ha-lexus-toyota-au` as a repository of type `Integration`.
5. Install `Lexus / Toyota Connected AU`.
6. Restart Home Assistant.
7. Go to `Settings -> Devices & Services -> Add Integration`.
8. Search for `Lexus / Toyota Connected AU`.
9. Choose Toyota or Lexus, then enter that brand's connected-services account details.

After setup, start with:

1. `Refresh vehicle`
2. `Lock doors`
3. `Unlock doors`
4. `Flash hazards`
5. Sensor and binary sensor checks on your Lexus device page

## Manual install

If you prefer not to use HACS, copy `custom_components/lexus_toyota_au` into your Home Assistant config directory under:

```text
custom_components/lexus_toyota_au
```

Then restart Home Assistant and add `Lexus / Toyota Connected AU` from `Settings -> Devices & Services`.

## What you need

- Home Assistant
- A Toyota or Lexus vehicle/account with the relevant connected services enabled
- Your VIN
- Working Lexus app API credentials for the `API key` and `X-API key` fields

This repository intentionally does not publish certain app-level secrets or keys. If you want full remote functionality, you will likely need to obtain the required values from your own environment and research workflow.

## Notes for contributors

- Stable user-facing features should feel like normal Home Assistant entities, not debugging hooks.
- If you can confirm or refine the current trial actions on additional Lexus or Toyota AU models, issues and pull requests are useful.
- This is an AU only integration - the underlying end points are AU only, and differ from North America and Europe in authentication, end points, and API.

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
    - https://github.com/pytoyoda/pytoyoda
    - https://github.com/pytoyoda/ha_toyota
  - Toyota NA reference:
    - https://github.com/widewing/ha-toyota-na
