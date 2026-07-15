"""Async client for Ecofix's portal API."""

from __future__ import annotations

import asyncio
import base64
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from aiohttp import ClientError, ClientSession

from .const import (
    BASE_URL,
    FIREBASE_API_KEY,
    FIREBASE_LOGIN_URL,
    REQUEST_TIMEOUT_SECONDS,
)
from .models import (
    EcofixAuthSession,
    EcofixProject,
    MeterData,
    MonthlyCostInfo,
    PeakPowerPoint,
    PricePoint,
    deduplicate_points,
)


class EcofixApiError(Exception):
    """Base Ecofix API error."""


class EcofixAuthError(EcofixApiError):
    """Ecofix authentication failed or expired."""


class EcofixConnectionError(EcofixApiError):
    """Ecofix could not be reached."""


def _loads(payload: str) -> Any:
    """Decode JSON while retaining decimal price precision."""
    return json.loads(payload, parse_float=Decimal)


class EcofixApi:
    """Small, Home Assistant-friendly client for Ecofix RPC endpoints."""

    def __init__(self, session: ClientSession, auth_token: str | None = None) -> None:
        self._session = session
        self._auth_token = auth_token

    @property
    def is_authenticated(self) -> bool:
        """Return whether a Serverpod session token is configured."""
        return bool(self._auth_token)

    async def async_login(self, email: str, password: str) -> EcofixAuthSession:
        """Authenticate with Firebase and exchange its ID token for Ecofix."""
        firebase_payload = {
            "email": email,
            "password": password,
            "returnSecureToken": True,
            "clientType": "CLIENT_TYPE_WEB",
        }
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
                async with self._session.post(
                    FIREBASE_LOGIN_URL,
                    params={"key": FIREBASE_API_KEY},
                    json=firebase_payload,
                    headers={"Accept": "application/json"},
                ) as response:
                    text = await response.text()
                    if response.status in (400, 401, 403):
                        raise EcofixAuthError("Invalid Ecofix credentials")
                    if response.status >= 400:
                        raise EcofixConnectionError(
                            f"Firebase login returned HTTP {response.status}"
                        )
        except EcofixApiError:
            raise
        except (TimeoutError, ClientError) as err:
            raise EcofixConnectionError(
                "Unable to reach Firebase authentication"
            ) from err

        try:
            firebase = _loads(text)
            id_token = str(firebase["idToken"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as err:
            raise EcofixAuthError("Firebase did not return a usable ID token") from err

        result = await self._async_rpc(
            "serverpod_auth.firebase",
            "authenticate",
            authenticated=False,
            idToken=id_token,
        )
        try:
            if not result["success"]:
                raise EcofixAuthError("Ecofix rejected the Firebase session")
            auth = EcofixAuthSession(
                user_id=str(result["userInfo"]["id"]),
                key_id=int(result["keyId"]),
                key=str(result["key"]),
            )
        except (KeyError, TypeError, ValueError) as err:
            raise EcofixAuthError("Ecofix did not return a usable session") from err

        self._auth_token = auth.token
        return auth

    async def async_validate_sign_in(self) -> None:
        """Validate the current Ecofix Serverpod session."""
        valid = await self._async_rpc("customerUser", "validateSignIn")
        if valid is not True:
            raise EcofixAuthError("Ecofix session is no longer valid")

    async def async_get_projects(self) -> tuple[EcofixProject, ...]:
        """Return active dynamic electricity delivery projects."""
        response = await self._async_rpc("projects", "getProjects")
        if not isinstance(response, list):
            raise EcofixApiError("Ecofix returned an invalid projects response")
        projects = [
            project
            for raw in response
            if isinstance(raw, dict)
            if (project := EcofixProject.from_dict(raw)) is not None
            if project.selectable
        ]
        return tuple(projects)

    async def async_get_prices(
        self,
        day_start_utc: datetime,
        *,
        gsrn: str | None = None,
    ) -> tuple[PricePoint, ...]:
        """Fetch a public or delivery-point-specific quarter-hour day."""
        date_value = self._format_datetime(day_start_utc)
        if gsrn is None:
            response = await self._async_rpc(
                "spotMarket",
                "getSpotPricesPer15mForDay",
                authenticated=False,
                date=date_value,
            )
        else:
            response = await self._async_rpc(
                "spotMarket",
                "getPersonalSpotPricesPer15mForDay",
                gsrn=gsrn,
                date=date_value,
            )

        if not isinstance(response, list):
            raise EcofixApiError("Ecofix returned an invalid prices response")
        try:
            points = [PricePoint.from_dict(raw) for raw in response]
        except (KeyError, TypeError, ValueError) as err:
            raise EcofixApiError("Ecofix returned malformed price data") from err
        return deduplicate_points(points)

    async def async_get_meter_data(
        self,
        from_utc: datetime,
        to_utc: datetime,
        *,
        gsrn: str,
        project_id: int,
        aggregation: str = "hour",
    ) -> MeterData:
        """Fetch metered consumption, injection, and dynamic cost."""
        response = await self._async_rpc(
            "connectionPoint",
            "getMeterDataForConnectionPointV3",
            projectId=project_id,
            gsrn=gsrn,
            fromUtc=self._format_datetime(from_utc),
            toUtc=self._format_datetime(to_utc),
            aggregation=aggregation,
            useDynamicCost=True,
        )
        if not isinstance(response, dict):
            raise EcofixApiError("Ecofix returned an invalid meter-data response")
        try:
            return MeterData.from_dict(
                response, period_start=from_utc, period_end=to_utc
            )
        except (KeyError, TypeError, ValueError) as err:
            raise EcofixApiError("Ecofix returned malformed meter data") from err

    async def async_get_monthly_cost_info(
        self,
        from_utc: datetime,
        current_utc: datetime,
        end_utc: datetime,
        *,
        gsrn: str,
        project_id: int,
        project_reference: str,
    ) -> MonthlyCostInfo:
        """Fetch the actual and expected cost for the current month."""
        response = await self._async_rpc(
            "costs",
            "getMonthlyCostInfoV3",
            fromDate=self._format_datetime(from_utc),
            currentDate=self._format_datetime(current_utc),
            endOfMonthDate=self._format_datetime(end_utc),
            gsrn=gsrn,
            projectReference=project_reference,
            projectId=project_id,
        )
        if not isinstance(response, dict):
            raise EcofixApiError("Ecofix returned an invalid monthly-cost response")
        try:
            return MonthlyCostInfo.from_dict(response)
        except (TypeError, ValueError) as err:
            raise EcofixApiError("Ecofix returned malformed monthly costs") from err

    async def async_get_peak_power(
        self,
        from_utc: datetime,
        to_utc: datetime,
        *,
        gsrn: str,
        project_id: int,
    ) -> tuple[PeakPowerPoint, ...]:
        """Fetch monthly and rolling-month peak-power records."""
        response = await self._async_rpc(
            "connectionPoint",
            "getPeakPowerForPeriod",
            projectId=project_id,
            gsrn=gsrn,
            fromUtc=self._format_datetime(from_utc),
            toUtc=self._format_datetime(to_utc),
        )
        if not isinstance(response, list):
            raise EcofixApiError("Ecofix returned an invalid peak-power response")
        try:
            points = tuple(
                PeakPowerPoint.from_dict(raw)
                for raw in response
                if isinstance(raw, dict)
            )
        except (KeyError, TypeError, ValueError) as err:
            raise EcofixApiError("Ecofix returned malformed peak-power data") from err
        return tuple(sorted(points, key=lambda point: (point.start, point.peak_type)))

    async def _async_rpc(
        self,
        endpoint: str,
        method: str,
        *,
        authenticated: bool = True,
        **parameters: Any,
    ) -> Any:
        """Call one Serverpod-style Ecofix endpoint."""
        headers = {
            "Accept": "application/json",
            "Content-Type": "text/plain; charset=utf-8",
            "User-Agent": "Home Assistant Ecofix/0.3.0",
        }
        if authenticated:
            if not self._auth_token:
                raise EcofixAuthError("Ecofix session is missing")
            encoded = base64.b64encode(self._auth_token.encode()).decode()
            headers["Authorization"] = f"Basic {encoded}"

        payload = {"method": method, **parameters}
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
                async with self._session.post(
                    f"{BASE_URL}/{endpoint}",
                    data=json.dumps(payload),
                    headers=headers,
                ) as response:
                    text = await response.text()
                    if response.status in (401, 403):
                        raise EcofixAuthError("Ecofix session was rejected")
                    if response.status >= 400:
                        raise EcofixConnectionError(
                            f"Ecofix {endpoint}.{method} returned HTTP {response.status}"
                        )
        except EcofixApiError:
            raise
        except (TimeoutError, ClientError) as err:
            raise EcofixConnectionError(
                f"Unable to call Ecofix {endpoint}.{method}"
            ) from err

        try:
            return _loads(text)
        except (TypeError, ValueError, json.JSONDecodeError) as err:
            raise EcofixApiError(
                f"Ecofix {endpoint}.{method} returned invalid JSON"
            ) from err

    @staticmethod
    def _format_datetime(value: datetime) -> str:
        """Format an aware datetime exactly as the portal API expects."""
        if value.tzinfo is None:
            raise ValueError("Ecofix API datetimes must be timezone aware")
        return (
            value.astimezone(UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
