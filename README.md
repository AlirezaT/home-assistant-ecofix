# Ecofix for Home Assistant

[![GitHub release](https://img.shields.io/github/v/release/AlirezaT/home-assistant-ecofix)](https://github.com/AlirezaT/home-assistant-ecofix/releases)
[![HACS validation](https://github.com/AlirezaT/home-assistant-ecofix/actions/workflows/validate.yml/badge.svg)](https://github.com/AlirezaT/home-assistant-ecofix/actions/workflows/validate.yml)

Unofficial Home Assistant integration for Ecofix Gas & Power. It signs in to
the Ecofix customer portal and retrieves delivery-point-specific electricity
prices, usage, costs, and peak-power information.

## Features

- Personal all-in consumption prices for today and tomorrow at 15-minute resolution.
- Estimated all-in injection compensation and forecast.
- Current and next price plus cheapest one-hour window.
- Latest completed day's consumption, injection, costs, and net cost.
- Current-month actual and expected costs.
- Up to 12 completed months of monthly peak and rolling billing-peak history.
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

Detailed price meaning, source, VAT status, formula, and forecast points are
available in each entity's attributes.

## Peak-power sensors

**Monthly peak** is the highest 15-minute average demand in a completed calendar
month. **Billing peak** is Ecofix's rolling value used for billing. Each sensor's
state is its latest value and its `history` attribute contains up to 12 months
of `{month, value}` entries suitable for dashboard charts.

## Data and security

The password is sent to Firebase only during setup or reauthentication. Home
Assistant stores the revocable Ecofix session token, not the password. Diagnostic
data redacts authentication and delivery-point identifiers.

This project uses Ecofix portal endpoints that are not a documented public API;
Ecofix may change them without notice. This integration is not affiliated with
or endorsed by Ecofix Gas & Power.

## License

MIT
