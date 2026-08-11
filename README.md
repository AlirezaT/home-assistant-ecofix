# Ecofix for Home Assistant

[![GitHub release](https://img.shields.io/github/v/release/AlirezaT/home-assistant-ecofix)](https://github.com/AlirezaT/home-assistant-ecofix/releases)
[![HACS validation](https://github.com/AlirezaT/home-assistant-ecofix/actions/workflows/validate.yml/badge.svg)](https://github.com/AlirezaT/home-assistant-ecofix/actions/workflows/validate.yml)

Unofficial Home Assistant integration for Ecofix Gas & Power. It signs in to
the Ecofix customer portal and retrieves delivery-point-specific electricity
prices, usage, costs, and peak-power information.

## Features

- Personal all-in consumption prices for today and tomorrow at 15-minute resolution, with a clearly marked contract-formula fallback for verified tariffs.
- A problem binary sensor showing when any forecast interval uses fallback.
- A once-daily persistent fallback notification, enabled by a device switch.
- Estimated all-in injection compensation and forecast.
- Current and next price plus cheapest one-hour window.
- Latest completed meter day's consumption, injection, costs, and net cost; looks back up to seven days when Ecofix publishes data late.
- Current-month actual and expected costs.
- Up to 12 completed months of monthly peak and rolling billing-peak history.
- Partial-source resilience with last-good-data retention and actionable warnings.
- Config flow, reauthentication, diagnostics, translations, and local branding.

Daily minimum, maximum, and average sensors are disabled by default. Raw Belpex
price sensors are also disabled by default and can be enabled from the Ecofix
device page.

## Requirements

- Home Assistant 2026.3.0 or newer.
- An Ecofix customer-portal account with a supported dynamic electricity contract.

## Install with HACS

1. Open HACS in Home Assistant.
2. Open **Integrations**, then the menu in the upper-right corner.
3. Select **Custom repositories**.
4. Add `https://github.com/AlirezaT/home-assistant-ecofix` with category **Integration**.
5. Search for **Ecofix**, download it, and restart Home Assistant.
6. Go to **Settings → Devices & services → Add integration**, search for
   **Ecofix**, and sign in.

## Manual installation

Copy `custom_components/ecofix` into the `custom_components` directory in your
Home Assistant configuration, then restart Home Assistant.

## Price meaning

- **Consumption price** is Ecofix's personal all-in price and includes energy,
  network costs, levies, taxes, and VAT.
- **Belpex price** is the raw public day-ahead market price excluding VAT. It is
  not the price paid by the customer.
- **Injection price** is an estimate based on the Ecofix Motion January 2026
  rate card: `((Belpex × 0.884) - 0.005 EUR/kWh) × 1.06`. Ecofix billing uses
  metered quarter-hour allocation, so the entity is marked as estimated.

When Ecofix's personal-price endpoint is unavailable, verified residential
Motion contracts from the supported 2026 tariff cohort use the public Belpex
series and the contract energy formula:
`((Belpex × 1.0000) + 0.011020 + green contribution) × 1.06`. The green
contribution is `0.0160 EUR/kWh` in Flanders and `0.0305 EUR/kWh` in Wallonia.
The fallback includes dynamic energy, the green-energy contribution, and 6% VAT;
it excludes network costs, levies, taxes, capacity charges, and fixed fees, so it
is an estimate rather than an all-in invoice price. Unknown products, regions,
or tariff cohorts are never guessed.

Detailed price meaning, source, VAT status, formula, and forecast points are
available in each entity's attributes. Each forecast point also states whether
it came from Ecofix or the formula fallback.

The **Price fallback active** problem binary sensor turns on whenever at least
one interval uses the contract formula. Its attributes show API and fallback
counts and the affected local dates. While it is on, Home Assistant creates one
persistent notification per local calendar day. Turn off **Fallback
notifications** on the Ecofix device to disable and dismiss these notifications.

## Failure handling

Ecofix data sources are refreshed independently. If personal prices, public
prices, meter data, monthly costs, peak power, session validation, or project
metadata temporarily fail, the integration logs the upstream error and keeps
the last successful data for that source. On a first start without cached data,
only entities backed by the failed source remain unavailable; other Ecofix
entities continue loading and updating.

Raw public Belpex prices are never presented directly as personal consumption
prices. For explicitly verified contracts only, the integration applies the
contract formula to otherwise missing intervals; Ecofix API values always win.
This overlay is timestamp-by-timestamp, so one missing interval or day does not
replace available API prices. The established consumption price entity unique
IDs and states remain in use, keeping existing dashboards and automations
connected. Fallback values expose `source: contract_formula` and `estimated:
true`. A rejected or expired session still starts Home Assistant's
reauthentication flow, and a confirmed missing configured project still stops
the entry because both require user action.

## Peak-power sensors

**Monthly peak** is the highest 15-minute average demand in a completed calendar
month. **Billing peak** is Ecofix's rolling value used for billing. Each sensor's
state is its latest value and its `history` attribute contains up to 12 months
of `{month, value}` entries suitable for dashboard charts.

## Dashboard cards

Install [ApexCharts Card](https://github.com/RomRider/apexcharts-card) from
HACS before using these examples. Entity IDs can include an area prefix after
Home Assistant regenerates them, so replace the example IDs with the IDs shown
on your Ecofix device page.

### Dynamic consumption and injection forecast

This card automatically uses a one-day x-axis while only today's 92–100
quarter-hours are available, then switches to two days after Ecofix publishes
tomorrow's prices. The threshold of 150 also handles daylight-saving days.

```yaml
type: vertical-stack
cards:
  - type: conditional
    conditions:
      - condition: numeric_state
        entity: sensor.ecofix_consumption_forecast
        attribute: forecast_count
        below: 150
    card:
      type: custom:apexcharts-card
      graph_span: 1d
      span:
        start: day
      now:
        show: true
        label: Now
      header:
        show: true
        title: Ecofix consumption and injection forecast (€/kWh)
      apex_config:
        yaxis:
          decimalsInFloat: 4
      series:
        - entity: sensor.ecofix_consumption_forecast
          name: Consumption — all-in, VAT incl.
          type: column
          float_precision: 4
          data_generator: |
            return (entity.attributes.prices || []).map(p =>
              [new Date(p.time).getTime(), p.price]);
        - entity: sensor.ecofix_injection_price_forecast
          name: Injection — all-in, VAT incl. (estimated)
          type: line
          stroke_width: 3
          float_precision: 4
          data_generator: |
            return (entity.attributes.prices || []).map(p =>
              [new Date(p.time).getTime(), p.price]);

  - type: conditional
    conditions:
      - condition: numeric_state
        entity: sensor.ecofix_consumption_forecast
        attribute: forecast_count
        above: 149
    card:
      type: custom:apexcharts-card
      graph_span: 2d
      span:
        start: day
      now:
        show: true
        label: Now
      header:
        show: true
        title: Ecofix consumption and injection forecast (€/kWh)
      apex_config:
        yaxis:
          decimalsInFloat: 4
      series:
        - entity: sensor.ecofix_consumption_forecast
          name: Consumption — all-in, VAT incl.
          type: column
          float_precision: 4
          data_generator: |
            return (entity.attributes.prices || []).map(p =>
              [new Date(p.time).getTime(), p.price]);
        - entity: sensor.ecofix_injection_price_forecast
          name: Injection — all-in, VAT incl. (estimated)
          type: line
          stroke_width: 3
          float_precision: 4
          data_generator: |
            return (entity.attributes.prices || []).map(p =>
              [new Date(p.time).getTime(), p.price]);
```

### Monthly peak and billing peak

The span ends at the last completed month, avoiding an empty current-month
section. Both series read their data from the entities' `history` attributes.

```yaml
type: custom:apexcharts-card
header:
  show: true
  title: Monthly peak vs billing peak
  show_states: true
  colorize_states: true
graph_span: 365d
span:
  end: month
  offset: -1month
yaxis:
  - min: 0
    decimals: 2
    apex_config:
      title:
        text: kW
apex_config:
  chart:
    height: 350
  plotOptions:
    bar:
      columnWidth: 70%
  xaxis:
    type: datetime
    labels:
      format: MMM yy
  tooltip:
    x:
      format: MMMM yyyy
series:
  - entity: sensor.ecofix_latest_monthly_peak
    name: Monthly peak
    type: column
    unit: kW
    float_precision: 3
    data_generator: |
      return (entity.attributes.history || []).map(point =>
        [new Date(`${point.month}-01T00:00:00`).getTime(), point.value]);
  - entity: sensor.ecofix_billing_peak
    name: Billing peak
    type: column
    unit: kW
    float_precision: 3
    data_generator: |
      return (entity.attributes.history || []).map(point =>
        [new Date(`${point.month}-01T00:00:00`).getTime(), point.value]);
```

## Data and security

The password is sent to Firebase only during setup or reauthentication. Home
Assistant stores the revocable Ecofix session token, not the password. Diagnostic
data redacts authentication and delivery-point identifiers.

If the Ecofix email address or password changes, open **Settings → Devices &
services → Ecofix**, select the integration entry's menu, and choose
**Reconfigure**. Home Assistant validates the new credentials against the
configured delivery point, replaces the session, and reloads the same entry;
existing devices, entities, and entity IDs are preserved.

During login, the integration downloads Ecofix's public portal bootstrap and
current application bundle over HTTPS, discovers the production Firebase web
identifier, and uses it only for that login request. The identifier is not
embedded in this repository, logged, or stored in the Home Assistant config
entry. This also keeps the integration aligned when Ecofix rotates its public
web configuration.

This project uses Ecofix portal endpoints that are not a documented public API;
Ecofix may change them without notice. This integration is not affiliated with
or endorsed by Ecofix Gas & Power.

## License

MIT
