"""Match widgets whose myGrenton id changed between two interface versions.

Entity ``unique_id``s and device identifiers start with the widget's id
(``dtoId``). Object Manager can give an existing widget a new id, for example
when the id was never saved in the project. Without help, Home Assistant then
sees a new entity and the stale-device cleanup deletes the old one, with all
its registry settings.

``match_moved_widgets`` compares the interface before and after a rediscovery
and pairs a widget that vanished with one that appeared when they bind the same
CLU objects in the same way. Only unambiguous pairs are returned; anything
else is logged and left to the normal behaviour (new entity, old one cleaned
up).
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from ...dto.mobile_interface import GrentonMobileInterfaceDto

_LOGGER = logging.getLogger(__name__)

# Keys that carry no binding. Left out of the match key so that renaming a
# widget or changing its icon in the same publish does not block a match.
_COSMETIC_KEYS = frozenset({"label", "icon"})


@dataclass(frozen=True)
class _Widget:
    id: str
    page: str
    key: str
    labels: tuple[str, ...]

    @property
    def tiebreak(self) -> tuple[tuple[str, ...], str]:
        return (self.labels, self.page)

    def describe(self) -> str:
        label = " / ".join(self.labels) or "-"
        return f"{self.id} ({label!r} on page {self.page!r})"


def _strip(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip(v) for k, v in value.items() if k not in _COSMETIC_KEYS}
    if isinstance(value, list):
        return [_strip(v) for v in value]
    return value


def _labels(value: Any) -> list[str]:
    if isinstance(value, dict):
        found = [value["label"]] if isinstance(value.get("label"), str) else []
        for key, item in value.items():
            if key != "label":
                found += _labels(item)
        return found
    if isinstance(value, list):
        return [label for item in value for label in _labels(item)]
    return []


def _widgets(interface: GrentonMobileInterfaceDto) -> dict[str, _Widget]:
    """Widgets by id; ids that occur more than once are left out."""
    by_id: dict[str, list[_Widget]] = defaultdict(list)
    for page in interface.pages:
        for widget in page.widgets:
            dump = widget.model_dump(mode="json")
            dump.pop("id", None)
            by_id[widget.id].append(
                _Widget(
                    id=widget.id,
                    page=page.name,
                    key=json.dumps(_strip(dump), sort_keys=True),
                    labels=tuple(label.strip() for label in _labels(dump)),
                )
            )
    return {wid: found[0] for wid, found in by_id.items() if len(found) == 1}


def _pair(
    old: list[_Widget], new: list[_Widget], result: dict[str, str]
) -> None:
    """Pair widgets sharing one match key; log what stays ambiguous."""
    if not old or not new:
        return  # Only removed, or only added: nothing to carry over.
    if len(old) == 1 and len(new) == 1:
        result[old[0].id] = new[0].id
        return

    old_by_tiebreak: dict[Any, list[_Widget]] = defaultdict(list)
    new_by_tiebreak: dict[Any, list[_Widget]] = defaultdict(list)
    for widget in old:
        old_by_tiebreak[widget.tiebreak].append(widget)
    for widget in new:
        new_by_tiebreak[widget.tiebreak].append(widget)

    unresolved_old: list[_Widget] = []
    for tiebreak, candidates in old_by_tiebreak.items():
        matches = new_by_tiebreak.get(tiebreak, [])
        if len(candidates) == 1 and len(matches) == 1:
            result[candidates[0].id] = matches[0].id
        else:
            unresolved_old += candidates

    paired_new = set(result.values())
    unresolved_new = [w for w in new if w.id not in paired_new]
    if unresolved_old and unresolved_new:
        _LOGGER.warning(
            "Grenton widgets %s were removed and widgets %s were added with "
            "the same CLU binding. They cannot be told apart, so their Home "
            "Assistant entities are not carried over: the new widgets get new "
            "entities and the old ones are removed. Rename the new entities "
            "by hand to keep automations working",
            ", ".join(w.describe() for w in unresolved_old),
            ", ".join(w.describe() for w in unresolved_new),
        )


def match_moved_widgets(
    old_interface: GrentonMobileInterfaceDto,
    new_interface: GrentonMobileInterfaceDto,
) -> dict[str, str]:
    """Return ``{old widget id: new widget id}`` for widgets whose id changed.

    Only widgets whose id is missing from the other interface take part, so
    widgets that kept their id (including other widgets bound to the same CLU
    object, e.g. on a second page) are never touched. A removed and an added
    widget are paired when everything but their id, labels and icons is equal:
    widget type, component positions and every state and action binding.
    When several share that, label and page name break the tie; whatever is
    still ambiguous is logged and not paired.
    """
    old = _widgets(old_interface)
    new = _widgets(new_interface)

    removed: dict[str, list[_Widget]] = defaultdict(list)
    added: dict[str, list[_Widget]] = defaultdict(list)
    for wid, widget in old.items():
        if wid not in new:
            removed[widget.key].append(widget)
    for wid, widget in new.items():
        if wid not in old:
            added[widget.key].append(widget)

    result: dict[str, str] = {}
    for key, old_widgets in removed.items():
        _pair(old_widgets, added.get(key, []), result)
    return result


def compose_migrations(
    pending: dict[str, str], latest: dict[str, str]
) -> dict[str, str]:
    """Chain a migration not applied yet with a newer one.

    ``pending`` maps ids of the registry's widgets to ids of an interface that
    never finished setting up; ``latest`` maps that interface to the newest.
    """
    composed = {old: latest.get(mid, mid) for old, mid in pending.items()}
    pending_targets = set(pending.values())
    for old, new in latest.items():
        if old not in pending_targets:
            composed.setdefault(old, new)
    return {old: new for old, new in composed.items() if old != new}
