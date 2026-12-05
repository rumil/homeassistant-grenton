"""Options flow for Grenton integration."""
import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_IP_ADDRESS, CONF_PIN, CONF_PORT
from homeassistant.helpers import selector

from .registry_migration import WIDGET_ID_MIGRATIONS

_LOGGER = logging.getLogger(__name__)


def _widget_id_migrations(
    config_data: Mapping[str, Any], new_interface: dict[str, Any]
) -> dict[str, str]:
    """Pair widgets of the current and the new interface whose id changed.

    Chained with pairs stored by an earlier rediscovery that setup has not
    applied yet. Never fails the rediscovery: on error, ids are not carried
    over, as before.
    """
    from .dto.mobile_interface import GrentonMobileInterfaceDto
    from .domain.utils.widget_matching import compose_migrations, match_moved_widgets

    pending: dict[str, str] = dict(config_data.get(WIDGET_ID_MIGRATIONS) or {})
    try:
        latest = match_moved_widgets(
            GrentonMobileInterfaceDto(**config_data["interface"]),
            GrentonMobileInterfaceDto(**new_interface),
        )
    except Exception:  # noqa: BLE001
        _LOGGER.exception("Could not compare Grenton widget ids; entities of widgets with a new id are recreated")
        latest = {}
    return compose_migrations(pending, latest)


class GrentonOptionsFlow(OptionsFlow):
    """Handle options flow for Grenton integration."""

    # Persist the selected entity unique_id for stable lookup
    selected_entity_uid: str | None = None
    # Accumulated config across steps
    entity_config: dict[str, Any] | None = None
    # Current step index
    current_step_index: int = 0

    # Dynamically redirect any unknown async_step_* methods to the generic handler
    def __getattr__(self, name: str):
        if name.startswith("async_step_"):
            async def _redirect(user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
                return await self.async_step_configure_entity(user_input)
            return _redirect
        raise AttributeError(name)

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show main options menu."""
        return self.async_show_menu(
            step_id="menu",
            menu_options=["entity_list", "rediscover"],
        )

    async def async_step_rediscover(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Re-fetch the Grenton mobile interface and reload the integration."""
        from .integration_config import GrentonConfigEntry
        from .domain.api.object_manager import (
            GrentonObjectManagerApi,
            GrentonObjectManagerAuthError,
            GrentonObjectManagerConnectionError,
            GrentonObjectManagerDataError,
        )

        config_entry: GrentonConfigEntry = self.config_entry  # type: ignore
        config_data = config_entry.data

        errors: dict[str, str] = {}

        if user_input is not None:
            ip_address = user_input[CONF_IP_ADDRESS]
            port = user_input[CONF_PORT]
            pin = user_input[CONF_PIN]
            base_url = f"http://{ip_address}:{port}"

            try:
                async with GrentonObjectManagerApi(base_url) as api:
                    new_interface = await api.fetch_mobile_interface(pin)
            except GrentonObjectManagerAuthError:
                errors["base"] = "invalid_auth"
            except GrentonObjectManagerConnectionError:
                errors["base"] = "cannot_connect"
            except GrentonObjectManagerDataError:
                errors["base"] = "invalid_data"
            except Exception:
                errors["base"] = "unknown"
            else:
                data: dict[str, Any] = {
                    CONF_IP_ADDRESS: ip_address,
                    CONF_PORT: port,
                    CONF_PIN: pin,
                    "interface": new_interface,
                }
                migrations = _widget_id_migrations(config_data, new_interface)
                if migrations:
                    data[WIDGET_ID_MIGRATIONS] = migrations
                self.hass.config_entries.async_update_entry(config_entry, data=data)
                self.hass.config_entries.async_schedule_reload(config_entry.entry_id)
                return self.async_create_entry(title="", data=config_entry.options)

        return self.async_show_form(
            step_id="rediscover",
            data_schema=vol.Schema({
                vol.Required(CONF_IP_ADDRESS, default=config_data.get(CONF_IP_ADDRESS, "")): str,
                vol.Required(CONF_PORT, default=config_data.get(CONF_PORT, "9998")): str,
                vol.Required(CONF_PIN, default=config_data.get(CONF_PIN, "")): str,
            }),
            errors=errors,
        )

    async def async_step_entity_list(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show list of configurable entities."""
        # Get all configurable entities from the integration
        entities = self._get_configurable_entities()
        # Collect only entities that have a valid entity_id
        entity_ids = [e.entity_id for e in entities if e.entity_id]
        
        if not entity_ids:
            return self.async_abort(reason="no_configurable_entities")
        
        if user_input is not None:
            # User selected an entity to configure (entity_id)
            selected = user_input.get("entity")
            if selected:
                # Resolve to unique_id for stable internal reference
                matched = next((e for e in entities if e.entity_id == selected), None)
                if not matched:
                    return self.async_abort(reason="entity_not_found")
                self.selected_entity_uid = matched.unique_id
                return await self.async_step_configure_entity()
        
        # Build entity selection schema using EntitySelector with include_entities
        return self.async_show_form(
            step_id="entity_list",
            data_schema=vol.Schema({
                vol.Required("entity"): selector.EntitySelector(  # type: ignore[misc]
                    selector.EntitySelectorConfig(
                        include_entities=sorted(entity_ids),
                        multiple=False,
                    )
                ),
            })
        )

    async def async_step_configure_entity(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Configure entity - generic step handler."""
        from .domain.entities.configurable import ConfigurableEntity
        from .domain.entities.base import BaseGrentonEntity
        
        entities = self._get_configurable_entities()
        # Look up by stable unique_id captured during selection
        entity: BaseGrentonEntity | None = next(
            (e for e in entities if e.unique_id == self.selected_entity_uid),
            None,
        )
        
        if not entity or not isinstance(entity, ConfigurableEntity):
            return self.async_abort(reason="entity_not_found")
        
        current_config: dict[str, Any] = getattr(entity, "_config", {})
        
        # Initialize accumulated config if not exists
        if self.entity_config is None:
            self.entity_config = {}
            self.current_step_index = 0
        
        if user_input is not None:
            # Accumulate data from this step
            self.entity_config.update(user_input)
            self.current_step_index += 1
        
        # Get schema instance
        schema_instance = entity._get_schema_instance()  # type: ignore[reportPrivateUsage]
        if not schema_instance:
            return self.async_abort(reason="entity_not_configurable")
        
        # Get steps list (with explicit step_id defined per configurable)
        steps = getattr(schema_instance, "steps", [])
        if not steps:
            return self.async_abort(reason="entity_not_configurable")

        # Check if we're done with all steps
        if self.current_step_index >= len(steps):
            options = await entity.apply_configuration(self.entity_config)
            self.entity_config = None
            self.current_step_index = 0
            return self.async_create_entry(title="", data=options)
        
        # Build schema for current step
        step_def = steps[self.current_step_index]
        result = step_def.builder(current_config, self.entity_config)
        # If the schema signals completion, apply and finish
        if getattr(result, "complete", False):
            options = await entity.apply_configuration(self.entity_config)
            self.entity_config = None
            self.current_step_index = 0
            return self.async_create_entry(title="", data=options)
        # Prefer schema-provided step_id override, else the definition's step_id
        step_id = result.step_id or step_def.step_id
        
        # Extract schema, description, and placeholders from StepResult
        schema = result.schema
        custom_description = result.description
        schema_placeholders = result.placeholders
        
        # Merge flow-level and schema-specific placeholders
        placeholders: dict[str, Any] = {
            "entity_name": entity.name,
            "step_number": str(self.current_step_index + 1),
            "total_steps": str(len(steps)),
            "custom_description": custom_description,
            **schema_placeholders,  # Schema-specific placeholders override defaults
        }
        
        return self.async_show_form(
            step_id=step_id,
            data_schema=schema,
            description_placeholders=placeholders,
        )

    def _get_configurable_entities(self) -> list[Any]:
        """Get all configurable entities from the integration."""
        from .domain.entities.configurable import ConfigurableEntity
        from .integration_config import GrentonConfigEntry
        from .domain.entities.base import BaseGrentonEntity
        
        config_entry: GrentonConfigEntry = self.config_entry  # type: ignore
        runtime_data = config_entry.runtime_data
        
        entities: list[BaseGrentonEntity] = []
        for device in runtime_data.devices:
            for entity in device.entities:
                if isinstance(entity, ConfigurableEntity):
                    entities.append(entity)
        
        return entities
