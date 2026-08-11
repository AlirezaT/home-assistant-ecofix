"""Constants for the Ecofix integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "ecofix"

CONF_AUTH_TOKEN: Final = "auth_token"
CONF_EMAIL: Final = "email"
CONF_ELECTRICITY_TYPE: Final = "electricity_type"
CONF_FALLBACK_NOTIFICATIONS: Final = "fallback_notifications"
CONF_GSRN: Final = "gsrn"
CONF_PROJECT_ID: Final = "project_id"
CONF_PROJECT_REFERENCE: Final = "project_reference"
CONF_PRODUCT_NAME: Final = "product_name"
CONF_PROJECT_START: Final = "project_start"
CONF_RATE_CARD_ID: Final = "rate_card_id"
CONF_RATE_CARD_GROUP_ID: Final = "rate_card_group_id"
CONF_REGION: Final = "region"
CONF_USER_ID: Final = "user_id"

BASE_URL: Final = "https://mobile.ecofixgp.be"
PORTAL_URL: Final = "https://portal.ecofixgp.be/"
FIREBASE_LOGIN_URL: Final = (
    "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword"
)
FIREBASE_PROJECT_ID: Final = "ecofix-gp-production"

PRICE_UNIT: Final = "EUR/kWh"
ENERGY_UNIT: Final = "kWh"
CURRENCY: Final = "EUR"
UPDATE_INTERVAL: Final = timedelta(minutes=30)
REQUEST_TIMEOUT_SECONDS: Final = 20

# Ecofix Motion residential injection formula from the configured contract's
# January 2026 rate card. The rate card expresses the multiplier and offset
# before VAT in eurocent/kWh with Belpex in EUR/MWh. With the public API value
# already normalized to EUR/kWh, the equivalent formula is:
#   ((Belpex EUR/kWh * 0.884) - 0.005 EUR/kWh) * 1.06
INJECTION_MULTIPLIER: Final = "0.884"
INJECTION_OFFSET: Final = "-0.005"
RESIDENTIAL_VAT_MULTIPLIER: Final = "1.06"
INJECTION_RATE_CARD_MONTH: Final = "2026-01"

ATTR_PRICES: Final = "prices"
ATTR_SOURCE: Final = "source"
SOURCE_PERSONAL: Final = "personal"
SOURCE_PUBLIC: Final = "public"
SOURCE_CONTRACT_FORMULA: Final = "contract_formula"

DEFAULT_FALLBACK_NOTIFICATIONS: Final = True

STATISTIC_SENSOR_KEYS: Final = (
    "lowest_price_today",
    "highest_price_today",
    "average_price_today",
    "lowest_price_tomorrow",
    "highest_price_tomorrow",
    "average_price_tomorrow",
)
