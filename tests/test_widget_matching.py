"""Tests for pairing widgets whose myGrenton id changed between two interfaces.

Pure pydantic; Home Assistant is not needed.
"""

import logging
import sys
import types
from pathlib import Path

_PACKAGE_DIR = (
    Path(__file__).resolve().parent.parent / "custom_components" / "homeassistant_grenton"
)

# Stub the package modules so the integration's __init__ is not executed.
for _name, _path in (
    ("custom_components", _PACKAGE_DIR.parent),
    ("custom_components.homeassistant_grenton", _PACKAGE_DIR),
):
    if _name not in sys.modules:
        _module = types.ModuleType(_name)
        _module.__path__ = [str(_path)]
        sys.modules[_name] = _module

from custom_components.homeassistant_grenton.domain.utils.widget_matching import (  # noqa: E402
    compose_migrations,
    match_moved_widgets,
)
from custom_components.homeassistant_grenton.dto.mobile_interface import (  # noqa: E402
    GrentonMobileInterfaceDto,
)

LOGGER = "custom_components.homeassistant_grenton.domain.utils.widget_matching"


def _value(obj, call="ATTRIBUTE", index="0"):
    return {"callType": call, "cluId": "CLU221000001", "objectName": obj, "index": index}


def _action(event, obj, value):
    return {
        "callType": "METHOD",
        "event": event,
        "cluId": "CLU221000001",
        "objectName": obj,
        "index": "0",
        "value": value,
    }


def on_off(wid, label, obj):
    return {
        "id": wid,
        "type": "ON_OFF",
        "components": [
            {
                "type": "BUTTON_BISTABLE",
                "label": label,
                "rowId": 0,
                "unit": "UNKNOWN",
                "state": _value(obj),
                "actions": [_action("ON", obj, "1"), _action("OFF", obj, "0")],
                "onIndication": "",
                "offIndication": "",
            }
        ],
    }


def value_v2(wid, label, obj):
    return {
        "id": wid,
        "type": "VALUE_V2",
        "label": label,
        "icon": "icon",
        "unit": "UNKNOWN",
        "valueType": "INTEGER",
        "precision": 0,
        "object": {"value": _value(obj, call="VARIABLE")},
    }


def value_double(wid, left, right):
    def component(label, obj):
        return {
            "label": label,
            "icon": "icon",
            "unit": "DEGREE",
            "valueType": "FLOAT",
            "precision": 1,
            "object": {"value": _value(obj)},
        }

    return {
        "id": wid,
        "type": "VALUE_DOUBLE",
        "componentLeft": component(*left),
        "componentRight": component(*right),
    }


def interface(**pages):
    data = {
        "id": "1",
        "version": 1,
        "name": "Home",
        "icon": "icon",
        "theme": "GRENTON",
        "encryption": {"key": "k", "iv": "i"},
        "clus": [],
        "pages": [
            {"name": name, "icon": "icon", "isFullscreenWidget": False, "widgets": widgets}
            for name, widgets in pages.items()
        ],
        "pushNotifications": [],
    }
    dto = GrentonMobileInterfaceDto(**data)
    # Invalid widgets are skipped silently; make sure the fixtures parse.
    assert sum(len(p.widgets) for p in dto.pages) == sum(len(w) for w in pages.values())
    return dto


DINING = ("Living Room Dining Table", "Salon_Sufit_Stol")
KITCHEN = ("Kitchen", "Kuchnia_Sufit")


def test_new_id_with_unique_binding_is_paired():
    old = interface(Salon=[on_off("4Ey6Xtvk", *DINING), on_off("Kitch001", *KITCHEN)])
    new = interface(Salon=[on_off("p5PWojvU", *DINING), on_off("Kitch001", *KITCHEN)])

    assert match_moved_widgets(old, new) == {"4Ey6Xtvk": "p5PWojvU"}


def test_unique_binding_is_paired_even_when_renamed():
    old = interface(Salon=[on_off("4Ey6Xtvk", *DINING)])
    new = interface(Salon=[on_off("p5PWojvU", "Dining table", DINING[1])])

    assert match_moved_widgets(old, new) == {"4Ey6Xtvk": "p5PWojvU"}


def test_removed_widget_is_not_paired():
    old = interface(Salon=[on_off("4Ey6Xtvk", *DINING), on_off("Kitch001", *KITCHEN)])
    new = interface(Salon=[on_off("Kitch001", *KITCHEN)])

    assert match_moved_widgets(old, new) == {}


def test_new_widget_is_not_paired():
    old = interface(Salon=[on_off("Kitch001", *KITCHEN)])
    new = interface(Salon=[on_off("Kitch001", *KITCHEN), on_off("p5PWojvU", *DINING)])

    assert match_moved_widgets(old, new) == {}


def test_other_binding_is_not_paired():
    old = interface(Salon=[on_off("4Ey6Xtvk", *DINING)])
    new = interface(Salon=[on_off("p5PWojvU", DINING[0], "Salon_Sufit_Inny")])

    assert match_moved_widgets(old, new) == {}


def test_copied_page_does_not_take_over_the_original():
    """A widget that kept its id is never paired, even if another one shares its binding."""
    old = interface(Salon=[on_off("4Ey6Xtvk", *DINING)])
    new = interface(
        Salon=[on_off("4Ey6Xtvk", *DINING)],
        Debugging=[on_off("Copy0001", *DINING)],
    )

    assert match_moved_widgets(old, new) == {}


def test_shared_binding_is_told_apart_by_page():
    old = interface(Salon=[on_off("OldSalon", *DINING)], Debugging=[on_off("OldDebug", *DINING)])
    new = interface(Salon=[on_off("NewSalon", *DINING)], Debugging=[on_off("NewDebug", *DINING)])

    assert match_moved_widgets(old, new) == {"OldSalon": "NewSalon", "OldDebug": "NewDebug"}


def test_ambiguous_binding_is_not_paired_and_warns(caplog):
    old = interface(Salon=[on_off("OldA0001", *DINING), on_off("OldB0001", *DINING)])
    new = interface(Salon=[on_off("NewA0001", *DINING), on_off("NewB0001", *DINING)])

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert match_moved_widgets(old, new) == {}

    [record] = [r for r in caplog.records if r.name == LOGGER]
    assert record.levelno == logging.WARNING
    for wid in ("OldA0001", "OldB0001", "NewA0001", "NewB0001"):
        assert wid in record.getMessage()


def test_one_removed_of_two_with_shared_binding_does_not_warn(caplog):
    old = interface(Salon=[on_off("OldSalon", *DINING)], Debugging=[on_off("OldDebug", *DINING)])
    new = interface(Salon=[on_off("NewSalon", *DINING)])

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert match_moved_widgets(old, new) == {"OldSalon": "NewSalon"}
    assert not [r for r in caplog.records if r.name == LOGGER]


def test_gesture_and_double_widgets_are_paired():
    old = interface(
        **{
            "HA Events": [value_v2("GestOld1", "Hallway buttons", "gestureHallway")],
            "Salon": [value_double("DblOld01", ("Inside", "Temp_In"), ("Outside", "Temp_Out"))],
        }
    )
    new = interface(
        **{
            "HA Events": [value_v2("GestNew1", "Hallway buttons", "gestureHallway")],
            "Salon": [value_double("DblNew01", ("Inside", "Temp_In"), ("Outside", "Temp_Out"))],
        }
    )

    assert match_moved_widgets(old, new) == {"GestOld1": "GestNew1", "DblOld01": "DblNew01"}


def test_double_widget_with_swapped_sides_is_not_paired():
    old = interface(Salon=[value_double("DblOld01", ("Inside", "Temp_In"), ("Outside", "Temp_Out"))])
    new = interface(Salon=[value_double("DblNew01", ("Outside", "Temp_Out"), ("Inside", "Temp_In"))])

    assert match_moved_widgets(old, new) == {}


def test_compose_chains_an_unapplied_migration():
    assert compose_migrations({"a": "b"}, {"b": "c", "x": "y"}) == {"a": "c", "x": "y"}
    assert compose_migrations({"a": "b"}, {}) == {"a": "b"}
    assert compose_migrations({}, {"x": "y"}) == {"x": "y"}
    # Changed back to the id the registry already has: nothing left to do.
    assert compose_migrations({"a": "b"}, {"b": "a"}) == {}
