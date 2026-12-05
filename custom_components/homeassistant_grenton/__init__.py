import logging

from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .integration_config import GrentonConfigEntry, GrentonConfigEntryData, RuntimeData
from .coordinator import GrentonCoordinator
from .mappers.device_mapper import DeviceMapper
from .mappers.device_clu import DeviceCluMapper
from .registry_migration import WIDGET_ID_MIGRATIONS, apply_widget_id_migrations

from .dto.mobile_interface import GrentonMobileInterfaceDto
from .domain.encryption import GrentonEncryption
from .domain.clu import GrentonClu

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SWITCH, Platform.SENSOR, Platform.LIGHT, Platform.BINARY_SENSOR, Platform.BUTTON, Platform.NUMBER, Platform.COVER, Platform.CAMERA, Platform.CLIMATE, Platform.EVENT]

async def async_setup_entry(hass: HomeAssistant, config_entry: GrentonConfigEntry) -> bool:
    _LOGGER.debug("Initializing Home Assistant Grenton integration")
    
    config_data: GrentonConfigEntryData = config_entry.data # type: ignore

    mobile_interface_dto = GrentonMobileInterfaceDto(**config_data["interface"])
    
    # Create coordinator first (before devices need it)
    encryption = GrentonEncryption.from_dto(mobile_interface_dto.encryption)
    clus = [GrentonClu.from_dto(clu) for clu in mobile_interface_dto.clus]
    coordinator = GrentonCoordinator(hass, config_entry, clus, encryption)
    
    _LOGGER.debug("Loaded interface with %d CLU(s)", len(clus))
    _LOGGER.debug("CLU details:")
    for clu in clus:
        _LOGGER.debug("- CLU %s (%s) at %s:%d", clu.name, clu.serial_number, clu.ip, clu.port)
    
    # Map mobile interface DTO to devices
    devices = DeviceMapper.from_mobile_interface(mobile_interface_dto, coordinator)
    # One diagnostic device per CLU with its connectivity sensor
    devices += DeviceCluMapper.to_domain(clus, coordinator)

    _LOGGER.debug("Mapped %d device(s) from mobile interface", len(devices))
    _LOGGER.debug("Device details:")
    for device in devices:
        _LOGGER.debug("- Device %s (%s) with %d entity(ies)", device.type, device.id, len(device.entities))
        _LOGGER.debug("  Entities:")
        for entity in device.entities:
            # Not entity.name: HA caches it on first access, and before the
            # entity is added to a platform it cannot resolve device-class
            # names (e.g. "Connectivity") yet.
            _LOGGER.debug("  - Entity %s", entity.unique_id)
    
    # Widgets whose id changed in the last rediscovery keep their registry
    # entries. Done before the platforms add entities, so these find them.
    migrations: dict[str, str] = dict(config_data.get(WIDGET_ID_MIGRATIONS) or {})  # type: ignore[call-overload]
    if migrations:
        apply_widget_id_migrations(hass, config_entry.entry_id, devices, migrations)
        hass.config_entries.async_update_entry(
            config_entry,
            data={k: v for k, v in config_entry.data.items() if k != WIDGET_ID_MIGRATIONS},
        )

    # Store runtime data
    config_entry.runtime_data = RuntimeData(coordinator=coordinator, devices=devices)

    # Setup the coordinator
    await coordinator.async_setup()

    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)

    # Reconcile the device registry against the freshly-mapped devices.
    # Anything still linked to this config entry but no longer present in the
    # current device set is a leftover (e.g. devices created before the
    # _DOUBLE widget split, or components removed from the Grenton config).
    #
    # This must run after the platforms are set up: adding the entities moves
    # their registry entries onto the new devices first. Removing a device
    # deletes every entity still attached to it, and deleting an entity also
    # deletes helpers wrapping it (e.g. "Change device type of a switch").
    _cleanup_stale_devices(hass, config_entry, devices)

    return True


def _cleanup_stale_devices(
    hass: HomeAssistant,
    config_entry: GrentonConfigEntry,
    devices: list,
) -> None:
    """Remove device-registry entries no longer produced by the mappers."""
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    expected = {("grenton", device.id) for device in devices}
    for dev in dr.async_entries_for_config_entry(dev_reg, config_entry.entry_id):
        if not dev.identifiers & expected:
            entity_ids = [
                entry.entity_id
                for entry in er.async_entries_for_device(
                    ent_reg, dev.id, include_disabled_entities=True
                )
                if entry.config_entry_id == config_entry.entry_id
            ]
            if entity_ids:
                _LOGGER.warning(
                    "Grenton device %s (identifiers=%s) is no longer in the "
                    "interface; removing it deletes entities %s",
                    dev.name_by_user or dev.name,
                    dev.identifiers,
                    ", ".join(entity_ids),
                )
            else:
                _LOGGER.info(
                    "Removing stale Grenton device %s (identifiers=%s)",
                    dev.id,
                    dev.identifiers,
                )
            dev_reg.async_update_device(
                dev.id, remove_config_entry_id=config_entry.entry_id
            )


async def async_remove_config_entry_device(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    device_entry: dr.DeviceEntry,
) -> bool:
    """Allow users to manually delete a Grenton device from the UI.

    Acts as a safety net for any orphan the automatic cleanup misses.
    """
    return True

async def async_unload_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    coordinator: GrentonCoordinator = config_entry.runtime_data.coordinator
    
    # Shutdown coordinator (close UDP sockets)
    await coordinator.async_shutdown()
    
    # Unload platforms
    unload_ok = await hass.config_entries.async_unload_platforms(config_entry, PLATFORMS)
    
    return unload_ok