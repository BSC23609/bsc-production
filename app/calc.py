"""Pure business rules: weights, batch numbering, costing. No I/O here, so it is fully unit-tested."""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal

QTY_DP = 3  # quantities shown/posted at 3 decimals (SAP stores 4)


def r3(x) -> float:
    """Round to 3 decimals, half-up (not banker's rounding)."""
    return float(Decimal(str(x or 0)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def r2(x) -> float:
    return float(Decimal(str(x or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def piece_weight(thick_mm, width_mm, length_mm, density=7.9) -> float:
    """Weight of ONE piece in tons, unrounded. All dimensions in mm."""
    t, w, l = float(thick_mm or 0), float(width_mm or 0), float(length_mm or 0)
    if t <= 0 or w <= 0 or l <= 0:
        return 0.0
    return t * w * l * float(density) / 1_000_000_000


def line_weight(thick_mm, width_mm, length_mm, pcs, density=7.9) -> float:
    """Tons for a line: total first, rounded once (never per piece)."""
    return r3(piece_weight(thick_mm, width_mm, length_mm, density) * float(pcs or 0))


def slit_weight(mother_qty, slit_width, mother_width) -> float:
    if not mother_width:
        return 0.0
    return r3(float(mother_qty) * float(slit_width) / float(mother_width))


def price_per_ton(balance_value, on_hand_qty, cost_total=None, received_qty=None) -> float:
    """Batch stock price per ton: current value / current qty; falls back to received cost."""
    if on_hand_qty and float(on_hand_qty) > 0 and balance_value is not None:
        return r2(float(balance_value) / float(on_hand_qty))
    if received_qty and float(received_qty) > 0 and cost_total is not None:
        return r2(float(cost_total) / float(received_qty))
    return 0.0


def _letters(n: int) -> str:
    """1->A, 26->Z, 27->AA."""
    s = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


_CHILD_LETTER = re.compile(r"-[A-Z]+$")


def child_batch_names(parent: str, count: int, existing: set[str] | None = None) -> list[str]:
    """Output batch names for a parent batch, skipping names already used in SAP or reserved.

    JW-011997   -> JW-011997-A, JW-011997-B ...   (first stage)
    JW-011997-A -> JW-011997-A1, JW-011997-A2 ... (second stage)
    JW-011997-A1 -> JW-011997-A1-A ...            (third stage)
    """
    existing = {e.upper() for e in (existing or set())}
    parent = parent.strip()
    digits = bool(_CHILD_LETTER.search(parent))
    out, i = [], 0
    while len(out) < count:
        i += 1
        name = f"{parent}{i}" if digits else f"{parent}-{_letters(i)}"
        if name.upper() in existing:
            continue
        out.append(name)
    return out


def check_balance(input_qty, outputs_total) -> tuple[bool, float]:
    """GI qty must equal the sum of all output lines (GI value = GR value)."""
    diff = r3(float(input_qty) - float(outputs_total))
    return diff == 0, diff


def weight_deviation_pct(entered_qty, formula_qty) -> float | None:
    if not formula_qty:
        return None
    return r2((float(entered_qty) - float(formula_qty)) / float(formula_qty) * 100)


def coil_order_key(b: dict):
    """Coil picking order agreed with the plant: oldest received first (FIFO: a coil from 3 Dec before one from
    10 Dec), then the smaller quantity first when two came in on the same day."""
    return (str(b.get("in_date") or "9999-12-31"), round(float(b.get("on_hand") or 0), 3), b.get("abs_entry") or 0)


def coil_order(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=coil_order_key)


_NAME_SIZE = __import__("re").compile(
    r"(\d+(?:\.\d+)?)\s*(?:MM)?\s*[X×*]\s*(\d{2,4}(?:\.\d+)?)(?:\s*(?:MM)?\s*[X×*]\s*(\d{3,5}|CTL))?", 2)


def size_from_name(name: str) -> tuple[float, float, float]:
    """Thickness, width, length from an item name such as 'SAIL HR COIL 3MMX1500/E250' or
    'HR PLATE 10X1250X2500XE250'. Length 0 for coils / CTL."""
    m = _NAME_SIZE.search(name or "")
    if not m:
        return 0.0, 0.0, 0.0
    t, w = float(m.group(1)), float(m.group(2))
    l = float(m.group(3)) if m.group(3) and m.group(3).upper() != "CTL" else 0.0
    if t > 100 or w < 20:        # not a thickness x width pair
        return 0.0, 0.0, 0.0
    return t, w, l


def is_coil(row: dict) -> bool:
    """A mother coil batch: the item is a COIL (plates/sheets with empty length fields are not coils)."""
    return "COIL" in (row.get("item_name") or "").upper() and not row.get("length")


def same_size(row: dict, t: float, w: float) -> bool:
    return bool(t and w) and abs((row.get("thick") or 0) - t) < 0.01 and abs((row.get("width") or 0) - w) < 0.5
