"""Config flow for Ecofix."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import EcofixApi, EcofixApiError, EcofixAuthError, EcofixConnectionError
from .const import (
    CONF_AUTH_TOKEN,
    CONF_ELECTRICITY_TYPE,
    CONF_EMAIL,
    CONF_GSRN,
    CONF_PRODUCT_NAME,
    CONF_PROJECT_ID,
    CONF_PROJECT_REFERENCE,
    CONF_PROJECT_START,
    CONF_RATE_CARD_GROUP_ID,
    CONF_RATE_CARD_ID,
    CONF_REGION,
    CONF_USER_ID,
    DOMAIN,
)
from .models import EcofixAuthSession, EcofixProject

_LOGGER = logging.getLogger(__name__)

CONF_PASSWORD = "password"
CONF_PROJECT = "project"


class EcofixConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle Ecofix setup, reauthentication, and reconfiguration."""

    VERSION = 2

    def __init__(self) -> None:
        self._email = ""
        self._auth: EcofixAuthSession | None = None
        self._projects: tuple[EcofixProject, ...] = ()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Authenticate and discover delivery projects."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._email = str(user_input[CONF_EMAIL]).strip()
            try:
                self._auth, self._projects = await self._async_login_and_projects(
                    self._email,
                    str(user_input[CONF_PASSWORD]),
                )
            except EcofixAuthError:
                errors["base"] = "invalid_auth"
            except EcofixConnectionError:
                errors["base"] = "cannot_connect"
            except EcofixApiError:
                errors["base"] = "unknown"
            except Exception:
                _LOGGER.exception("Unexpected error while configuring Ecofix")
                errors["base"] = "unknown"
            else:
                if not self._projects:
                    errors["base"] = "no_projects"
                elif len(self._projects) == 1:
                    return await self._async_create_project_entry(self._projects[0])
                else:
                    return await self.async_step_select_project()

        return self.async_show_form(
            step_id="user",
            data_schema=self._credentials_schema(self._email),
            errors=errors,
        )

    async def async_step_select_project(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let users with several contracts select one delivery point."""
        if self._auth is None or not self._projects:
            return self.async_abort(reason="missing_login_context")

        if user_input is not None:
            selected_id = int(user_input[CONF_PROJECT])
            project = next(
                (item for item in self._projects if item.project_id == selected_id),
                None,
            )
            if project is None:
                return self.async_abort(reason="project_not_found")
            return await self._async_create_project_entry(project)

        options = [
            SelectOptionDict(
                value=str(project.project_id),
                label=(
                    f"{project.product_name} — {project.address} (…{project.gsrn[-4:]})"
                ),
            )
            for project in self._projects
        ]
        return self.async_show_form(
            step_id="select_project",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PROJECT): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start an Ecofix reauthentication flow."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace an expired Ecofix Serverpod session."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        email = str(entry.data.get(CONF_EMAIL, ""))

        if user_input is not None:
            email = str(user_input[CONF_EMAIL]).strip()
            try:
                api = EcofixApi(async_get_clientsession(self.hass))
                auth = await api.async_login(email, str(user_input[CONF_PASSWORD]))
                await api.async_validate_sign_in()
            except EcofixAuthError:
                errors["base"] = "invalid_auth"
            except EcofixConnectionError:
                errors["base"] = "cannot_connect"
            except EcofixApiError:
                errors["base"] = "unknown"
            except Exception:
                _LOGGER.exception("Unexpected error while reauthenticating Ecofix")
                errors["base"] = "unknown"
            else:
                if auth.user_id != str(entry.data[CONF_USER_ID]):
                    errors["base"] = "wrong_account"
                else:
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={
                            CONF_EMAIL: email,
                            CONF_AUTH_TOKEN: auth.token,
                        },
                    )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self._credentials_schema(email),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Update credentials without replacing the configured delivery point."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        email = str(entry.data.get(CONF_EMAIL, ""))

        if user_input is not None:
            email = str(user_input[CONF_EMAIL]).strip()
            try:
                auth, projects = await self._async_login_and_projects(
                    email,
                    str(user_input[CONF_PASSWORD]),
                )
            except EcofixAuthError:
                errors["base"] = "invalid_auth"
            except EcofixConnectionError:
                errors["base"] = "cannot_connect"
            except EcofixApiError:
                errors["base"] = "unknown"
            except Exception:
                _LOGGER.exception("Unexpected error while reconfiguring Ecofix")
                errors["base"] = "unknown"
            else:
                configured_gsrn = str(entry.data[CONF_GSRN])
                await self.async_set_unique_id(f"{auth.user_id}:{configured_gsrn}")
                self._abort_if_unique_id_mismatch(reason="wrong_account")

                project = next(
                    (item for item in projects if item.gsrn == configured_gsrn),
                    None,
                )
                if project is None:
                    errors["base"] = "delivery_point_unavailable"
                else:
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={
                            CONF_EMAIL: email,
                            CONF_USER_ID: auth.user_id,
                            CONF_AUTH_TOKEN: auth.token,
                            **self._project_entry_data(project),
                        },
                    )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self._credentials_schema(email),
            errors=errors,
        )

    async def _async_login_and_projects(
        self, email: str, password: str
    ) -> tuple[EcofixAuthSession, tuple[EcofixProject, ...]]:
        """Login, validate the session, and discover dynamic projects."""
        api = EcofixApi(async_get_clientsession(self.hass))
        auth = await api.async_login(email, password)
        await api.async_validate_sign_in()
        projects = await api.async_get_projects()
        return auth, projects

    async def _async_create_project_entry(
        self, project: EcofixProject
    ) -> ConfigFlowResult:
        """Create a config entry without persisting the account password."""
        if self._auth is None:
            return self.async_abort(reason="missing_login_context")

        await self.async_set_unique_id(f"{self._auth.user_id}:{project.gsrn}")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"Ecofix — {project.address}",
            data={
                CONF_EMAIL: self._email,
                CONF_USER_ID: self._auth.user_id,
                CONF_AUTH_TOKEN: self._auth.token,
                **self._project_entry_data(project),
            },
        )

    @staticmethod
    def _project_entry_data(project: EcofixProject) -> dict[str, Any]:
        """Return delivery-point fields persisted in a config entry."""
        return {
            CONF_PROJECT_ID: project.project_id,
            CONF_PROJECT_REFERENCE: project.reference,
            CONF_GSRN: project.gsrn,
            CONF_PRODUCT_NAME: project.product_name,
            CONF_ELECTRICITY_TYPE: project.electricity_type,
            CONF_PROJECT_START: (project.start.isoformat() if project.start else None),
            CONF_RATE_CARD_ID: project.rate_card_id,
            CONF_RATE_CARD_GROUP_ID: project.rate_card_group_id,
            CONF_REGION: project.region,
        }

    @staticmethod
    def _credentials_schema(email: str) -> vol.Schema:
        """Return the email/password form; the password is never persisted."""
        return vol.Schema(
            {
                vol.Required(CONF_EMAIL, default=email): TextSelector(
                    TextSelectorConfig()
                ),
                vol.Required(CONF_PASSWORD): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )
