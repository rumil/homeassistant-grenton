"""Carry registry entries over to widgets whose myGrenton id changed.

The rediscover step pairs old and new widget ids (see
``domain.utils.widget_matching``) and stores the pairs in the config entry.
Setup applies them here, before the platforms add their entities, so the new
entities find their old registry entries: entity id, name, area, history and
other settings are kept, and the stale-device cleanup has nothing to remove.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .domain.devices.base import BaseGrentonDevice

_LOGGER = logging.getLogger(__name__)

# Config entry data key holding {old widget id: new widget id} until setup applies it.
WIDGET_ID_MIGRATIONS = "widget_id_migrations"


def _old_id(new_id: str, old_widget: str, new_widget: str) -> str | None:
    """The id the widget's old version gave to what now has ``new_id``."""
    if new_id == new_widget:
        return old_widget
    if new_id.startswith(f"{new_widget}_"):
        return old_widget + new_id[len(new_widget):]
    return None


def apply_widget_id_migrations(
    hass: HomeAssistant,
    entry_id: str,
    devices: Iterable[BaseGrentonDevice],
    migrations: dict[str, str],
) -> None:
    """Rename registry entries of the old widget ids to the new ones.

    Only entries of this config entry are touched, and nothing is renamed onto
    an id that is already registered.
    """
    if not migrations:
        return

    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    entities_by_uid: dict[str, list[er.RegistryEntry]] = {}
    for entry in er.async_entries_for_config_entry(ent_reg, entry_id):
        entities_by_uid.setdefault(entry.unique_id, []).append(entry)

    # Looked up within this config entry only; device identifiers are not
    # unique across config entries.
    devices_by_identifier: dict[str, dr.DeviceEntry] = {
        identifier: dev
        for dev in dr.async_entries_for_config_entry(dev_reg, entry_id)
        for (domain, identifier) in dev.identifiers
        if domain == DOMAIN
    }

    devices_by_widget: dict[str, list[BaseGrentonDevice]] = {}
    for device in devices:
        if device.widget_id is not None:
            devices_by_widget.setdefault(device.widget_id, []).append(device)

    for old_widget, new_widget in migrations.items():
        kept: list[str] = []
        for device in devices_by_widget.get(new_widget, []):
            old_device_id = _old_id(device.id, old_widget, new_widget)
            if old_device_id is not None:
                _migrate_device(dev_reg, devices_by_identifier, old_device_id, device.id)

            for entity in device.entities:
                new_uid = entity.unique_id
                if new_uid is None:
                    continue
                old_uid = _old_id(new_uid, old_widget, new_widget)
                if old_uid is None:
                    continue
                for entry in entities_by_uid.get(old_uid, []):
                    if ent_reg.async_get_entity_id(entry.domain, entry.platform, new_uid):
                        _LOGGER.warning(
                            "Grenton widget %s is now %s, but %s already has an "
                            "entity; leaving %s as it is",
                            old_widget,
                            new_widget,
                            new_uid,
                            entry.entity_id,
                        )
                        continue
                    ent_reg.async_update_entity(entry.entity_id, new_unique_id=new_uid)
                    kept.append(entry.entity_id)

        if kept:
            _LOGGER.warning(
                "Grenton widget %s got the new id %s in Object Manager (same CLU "
                "binding); kept %s",
                old_widget,
                new_widget,
                ", ".join(kept),
            )


def _migrate_device(
    dev_reg: dr.DeviceRegistry,
    devices_by_identifier: dict[str, dr.DeviceEntry],
    old_id: str,
    new_id: str,
) -> None:
    device = devices_by_identifier.get(old_id)
    if device is None or new_id in devices_by_identifier:
        return
    dev_reg.async_update_device(
        device.id,
        new_identifiers=(device.identifiers - {(DOMAIN, old_id)}) | {(DOMAIN, new_id)},
    )
    del devices_by_identifier[old_id]
    devices_by_identifier[new_id] = device
