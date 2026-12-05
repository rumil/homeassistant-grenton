from abc import ABC
from dataclasses import dataclass, field
from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo

from ..entities.base import BaseGrentonEntity
from ..utils.naming import normalize_label


@dataclass
class BaseGrentonDevice(ABC):
    type: str
    id: str
    entities: list[BaseGrentonEntity]
    name: str | None = field(default=None)
    # myGrenton widget this device was mapped from; None for CLU devices.
    widget_id: str | None = field(default=None, kw_only=True)

    @property
    def device_info(self) -> DeviceInfo:
        """Return Home Assistant device info.

        When `name` is set (user-defined label from the Grenton API), it is used
        directly. Otherwise, fall back to the translated widget-type name via
        `translation_key`.

        Built in one call rather than by setting keys afterwards: since Home
        Assistant 2026.12 DeviceInfo is a dataclass and item access is
        deprecated; before, it is a TypedDict. Keyword arguments work for both.
        """
        return DeviceInfo(**self._device_info_fields())

    def _device_info_fields(self) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "identifiers": {("grenton", self.id)},
            "manufacturer": "Grenton",
            "model": self.type,
        }
        name = normalize_label(self.name)
        if name is not None:
            fields["name"] = name
        else:
            fields["translation_key"] = self.type.lower()
        return fields
