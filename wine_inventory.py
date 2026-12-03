"""
wine_inventory.py — the cellar as text for the model.

Builds the inventory block the sommelier answer and the photo pairing give the
model, from the cellar list CellarBackend already reads (spec 011): within a
request that is the one Apps Script bundle (spec 009), so this costs no extra
call, and a bottle opened a moment ago shows as Open. It used to read the
sheet's public CSV export, a second read path (constitution §3) that could lag
the live sheet.
"""

from cellar import CellarBackend


# Columns in the A-N values list (cellar_model.ROW_ORDER).
_WINERY, _NAME, _VINTAGE, _GRAPES, _PURPOSE, _OPENING = 0, 1, 3, 4, 10, 12

EMPTY_INVENTORY = "המלאי ריק כרגע."

# Model-facing, so English like the rest of the prompt. Without it a failed
# read would arrive as an empty cellar and the model would say "you have no
# wine" (spec 011 AC 12).
INVENTORY_UNAVAILABLE = (
    "(The cellar inventory could not be loaded right now. Do NOT assume the "
    "cellar is empty. If the user asks for a bottle from their cellar, say you "
    "couldn't load it this time and suggest asking again in a moment.)"
)


def _cell(values: list, index: int) -> str:
    if index >= len(values):
        return ""
    value = values[index]
    return "" if value is None else str(value).strip()


def format_inventory(wines: list[dict] | None) -> str:
    """The inventory block for *wines* (``CellarBackend.read_wines`` items).

    None means the list couldn't be read. Rows without a winery or a wine name,
    and bottles marked Finished, are left out, as the CSV path did.
    """
    if wines is None:
        return INVENTORY_UNAVAILABLE

    lines: list[str] = []
    for wine in wines:
        values = wine.get("values") or []
        winery = _cell(values, _WINERY)
        wine_name = _cell(values, _NAME)
        status = str(wine.get("status") or "").strip()
        if not winery or not wine_name or status == "Finished":
            continue
        lines.append(
            f"{len(lines) + 1}. {winery} - {wine_name}\n"
            f"   Vintage: {_cell(values, _VINTAGE) or 'N/A'} | "
            f"Grapes: {_cell(values, _GRAPES) or 'N/A'}\n"
            f"   Status: {status or 'N/A'} | Purpose: {_cell(values, _PURPOSE) or 'N/A'}\n"
            # reason: label with the sheet's Hebrew column name so the model
            # maps it to the "strictly enforce המלצת פתיחה" system instruction.
            f"   המלצת פתיחה: {_cell(values, _OPENING) or 'N/A'}"
        )
    return "\n\n".join(lines) if lines else EMPTY_INVENTORY


class WineInventory:
    """The inventory block, read through CellarBackend (the one data boundary)."""

    def get_formatted_inventory(self) -> str:
        return format_inventory(CellarBackend().read_wines())
