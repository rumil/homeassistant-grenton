from dataclasses import dataclass
from typing import Any

from .base import BaseGrentonDevice


@dataclass
class GrentonDeviceClu(BaseGrentonDevice):
    """Device for a CLU itself, holding its diagnostic entities."""

    serial_number: str | None = None

    def _device_info_fields(self) -> dict[str, Any]:
        fields = super()._device_info_fields()
        if self.serial_number:
            fields["serial_number"] = self.serial_number
        return fields
