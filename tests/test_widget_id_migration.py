"""Tests for carrying registry entries over to widgets with a new myGrenton id.

Uses Home Assistant's real entity and device registries. Needs Home Assistant
installed.
"""

import asyncio
import logging
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

_PACKAGE_DIR = (
    Path(__file__).resolve().parent.parent / "custom_components" / "homeassistant_grenton"
)
_PACKAGE = "custom_components.homeassistant_grenton"

# Stub the package modules so the integration's __init__ is not executed.
for _name, _path in (
    ("custom_components", _PACKAGE_DIR.parent),
    (_PACKAGE, _PACKAGE_DIR),
):
    if _name not in sys.modules:
        _module = types.ModuleType(_name)
        _module.__path__ = [str(_path)]
        sys.modules[_name] = _module

ha_core = pytest.importorskip("homeassistant.core")

from homeassistant import config_entries, loader  # noqa: E402
from homeassistant.helpers import area_registry as ar  # noqa: E402
from homeassistant.helpers import device_registry as dr  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402
from homeassistant.helpers import frame  # noqa: E402

from custom_components.homeassistant_grenton.domain.devices.base import (  # noqa: E402
    BaseGrentonDevice,
)
from custom_components.homeassistant_grenton.registry_migration import (  # noqa: E402
    apply_widget_id_migrations,
)


def _cleanup_stale_devices():
    """The integration's cleanup, without running its __init__ at import."""
    package = sys.modules[_PACKAGE]
    if not hasattr(package, "_cleanup_stale_devices"):
        package.__package__ = _PACKAGE
        package.__file__ = str(_PACKAGE_DIR / "__init__.py")
        source = (_PACKAGE_DIR / "__init__.py").read_text()
        exec(compile(source, package.__file__, "exec"), package.__dict__)
    return package._cleanup_stale_devices


class _Device(BaseGrentonDevice):
    pass


def device(widget_id, device_id, *unique_ids):
    return _Device(
        type="ON_OFF",
        id=device_id,
        entities=[SimpleNamespace(unique_id=uid) for uid in unique_ids],
        widget_id=widget_id,
    )


async def _setup(tmp_path):
    hass = ha_core.HomeAssistant(str(tmp_path))
    frame.async_setup(hass)
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    if hasattr(dr, "async_setup"):  # Needed since about HA 2026.
        dr.async_setup(hass)
    await ar.async_load(hass)
    await dr.async_load(hass)
    await er.async_load(hass)
    entry = config_entries.ConfigEntry(
        domain="grenton",
        title="Home",
        data={},
        source="user",
        version=1,
        minor_version=1,
        options={},
        unique_id="1",
        discovery_keys={},
        subentries_data=None,
    )
    hass.config_entries._entries[entry.entry_id] = entry
    return hass, entry


def _register(hass, entry, domain, device_id, unique_id, suggested_object_id):
    dev = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("grenton", device_id)}
    )
    return er.async_get(hass).async_get_or_create(
        domain,
        "grenton",
        unique_id,
        config_entry=entry,
        device_id=dev.id,
        suggested_object_id=suggested_object_id,
    )


def _add_entities(hass, entry, domain, devices):
    """What the platforms do: register each device and entity."""
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    added = {}
    for d in devices:
        dev = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={("grenton", d.id)}
        )
        for entity in d.entities:
            added[entity.unique_id] = ent_reg.async_get_or_create(
                domain,
                "grenton",
                entity.unique_id,
                config_entry=entry,
                device_id=dev.id,
                suggested_object_id="living_room_dining_table",
            )
    return added


def _rediscover(hass, entry, domain, devices, migrations):
    """Setup after a rediscovery: migrate, add entities, clean up."""
    apply_widget_id_migrations(hass, entry.entry_id, devices, migrations)
    added = _add_entities(hass, entry, domain, devices)
    _cleanup_stale_devices()(hass, entry, devices)
    return added


def run(coro):
    return asyncio.run(coro)


def test_new_id_keeps_entity_id_and_settings(tmp_path, caplog):
    async def scenario():
        hass, entry = await _setup(tmp_path)
        old = _register(hass, entry, "switch", "4Ey6Xtvk_0", "4Ey6Xtvk_0", "living_room_dining_table")
        area = ar.async_get(hass).async_create("Salon")
        dr.async_get(hass).async_update_device(old.device_id, area_id=area.id)
        er.async_get(hass).async_update_entity(old.entity_id, name="Dining table")

        devices = [device("p5PWojvU", "p5PWojvU_0", "p5PWojvU_0")]
        with caplog.at_level(logging.WARNING):
            added = _rediscover(hass, entry, "switch", devices, {"4Ey6Xtvk": "p5PWojvU"})

        entity = added["p5PWojvU_0"]
        assert entity.entity_id == "switch.living_room_dining_table"
        assert entity.id == old.id
        assert entity.name == "Dining table"
        assert entity.device_id == old.device_id
        assert er.async_get(hass).async_get_entity_id("switch", "grenton", "4Ey6Xtvk_0") is None
        dev = dr.async_get(hass).async_get(entity.device_id)
        assert dev.identifiers == {("grenton", "p5PWojvU_0")}
        assert dev.area_id == area.id
        assert any(
            "4Ey6Xtvk" in r.getMessage()
            and "p5PWojvU" in r.getMessage()
            and "switch.living_room_dining_table" in r.getMessage()
            for r in caplog.records
        )
        await hass.async_stop(force=True)

    run(scenario())


@pytest.mark.parametrize(
    ("domain", "old_ids", "new_ids"),
    [
        # Gesture event entity of a VALUE_V2 widget on the events page.
        ("event", ("Gest0ld1", "Gest0ld1_gesture"), ("GestNew1", "GestNew1_gesture")),
        # CONTACT_SENSOR_DOUBLE: device per side, entities with the side suffix.
        ("binary_sensor", ("DblOld01_left", "DblOld01_binary_sensor_left"), ("DblNew01_left", "DblNew01_binary_sensor_left")),
        # VALUE_DOUBLE: device and entity per side, _0 and _1.
        ("sensor", ("DblOld01_1", "DblOld01_1"), ("DblNew01_1", "DblNew01_1")),
    ],
)
def test_suffixes_are_carried_over(tmp_path, domain, old_ids, new_ids):
    async def scenario():
        hass, entry = await _setup(tmp_path)
        old = _register(hass, entry, domain, *old_ids, "living_room_dining_table")
        old_widget = old_ids[0].split("_")[0]
        new_widget = new_ids[0].split("_")[0]

        devices = [device(new_widget, *new_ids)]
        added = _rediscover(hass, entry, domain, devices, {old_widget: new_widget})

        assert added[new_ids[1]].entity_id == old.entity_id
        assert added[new_ids[1]].id == old.id
        await hass.async_stop(force=True)

    run(scenario())


def test_removed_widget_is_cleaned_up(tmp_path, caplog):
    async def scenario():
        hass, entry = await _setup(tmp_path)
        _register(hass, entry, "switch", "4Ey6Xtvk_0", "4Ey6Xtvk_0", "living_room_dining_table")
        kept = _register(hass, entry, "switch", "Kitch001_0", "Kitch001_0", "kitchen")

        devices = [device("Kitch001", "Kitch001_0", "Kitch001_0")]
        with caplog.at_level(logging.WARNING):
            _rediscover(hass, entry, "switch", devices, {})

        ent_reg = er.async_get(hass)
        assert ent_reg.async_get("switch.living_room_dining_table") is None
        assert ent_reg.async_get(kept.entity_id) is not None
        assert any(
            "switch.living_room_dining_table" in r.getMessage() and r.levelno == logging.WARNING
            for r in caplog.records
        )
        await hass.async_stop(force=True)

    run(scenario())


def test_without_migration_the_old_entity_is_replaced(tmp_path):
    """Today's behaviour, kept for widgets that could not be paired (e.g. ambiguous)."""

    async def scenario():
        hass, entry = await _setup(tmp_path)
        _register(hass, entry, "switch", "4Ey6Xtvk_0", "4Ey6Xtvk_0", "living_room_dining_table")

        devices = [device("p5PWojvU", "p5PWojvU_0", "p5PWojvU_0")]
        added = _rediscover(hass, entry, "switch", devices, {})

        assert added["p5PWojvU_0"].entity_id == "switch.living_room_dining_table_2"
        assert er.async_get(hass).async_get("switch.living_room_dining_table") is None
        await hass.async_stop(force=True)

    run(scenario())


def test_new_widget_gets_new_entity(tmp_path):
    async def scenario():
        hass, entry = await _setup(tmp_path)
        kept = _register(hass, entry, "switch", "Kitch001_0", "Kitch001_0", "kitchen")

        devices = [
            device("Kitch001", "Kitch001_0", "Kitch001_0"),
            device("p5PWojvU", "p5PWojvU_0", "p5PWojvU_0"),
        ]
        added = _rediscover(hass, entry, "switch", devices, {})

        assert added["p5PWojvU_0"].entity_id == "switch.living_room_dining_table"
        assert added["Kitch001_0"].id == kept.id
        await hass.async_stop(force=True)

    run(scenario())


def test_does_not_overwrite_an_existing_new_id(tmp_path, caplog):
    """The new id already has an entity (e.g. fixed by hand): leave both alone."""

    async def scenario():
        hass, entry = await _setup(tmp_path)
        old = _register(hass, entry, "switch", "4Ey6Xtvk_0", "4Ey6Xtvk_0", "living_room_dining_table_old")
        new = _register(hass, entry, "switch", "p5PWojvU_0", "p5PWojvU_0", "living_room_dining_table")

        devices = [device("p5PWojvU", "p5PWojvU_0", "p5PWojvU_0")]
        with caplog.at_level(logging.WARNING):
            apply_widget_id_migrations(hass, entry.entry_id, devices, {"4Ey6Xtvk": "p5PWojvU"})

        ent_reg = er.async_get(hass)
        assert ent_reg.async_get(old.entity_id).unique_id == "4Ey6Xtvk_0"
        assert ent_reg.async_get(new.entity_id).unique_id == "p5PWojvU_0"
        await hass.async_stop(force=True)

    run(scenario())
