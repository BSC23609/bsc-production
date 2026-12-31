"""Read a BSC Sales Order / Delivery Order PDF and turn it into draft work orders.

1. Text: the SAP print (Crystal) PDF has a text layer, read with pypdf. A scan or a phone photo has none;
   then the file goes to Claude (ANTHROPIC_API_KEY) to be read like OCR and returned in the same shape.
2. Parse: SO number, date, PO, executive, bill-to / ship-to with GSTIN, and every line
   (description, material no., tons, pieces, rate). Sizes come from the description, e.g.
   "HR PLATE 16X1500XCTLXE350 / X12000" -> 16 x 1500, cut length 12000, grade E350.
3. Drafts: lines that need cutting are grouped by coil size (thickness x width x grade); each group becomes one
   draft work order (status Planning) with a coil picked from SAP stock, the SAP sales order linked when found,
   and the output items, pieces and tons from the SO. Everything stays editable before it is saved and printed.
"""
from __future__ import annotations

import base64
import json
import os
import re
from io import BytesIO

from .calc import coil_order, coil_order_key, line_weight, r3

SO_RE = re.compile(r"\bSO/[A-Z]{1,4}/(\d{3,8})/(\d{2}-\d{2})\b")
DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]$")
LINE_RE = re.compile(
    r"(?:^|\s)(\d{1,3})\s+(.+?)\s+(\d+\.\d{3})\s+(?:(\d+)\s+)?(\d+\.\d{2})\s+(\d+\.\d{2})\s+(\d+\.\d{2})(?=\s|$)")
# HR PLATE 5.8X1250X2500XE250   HR SHEET 03X1500X2500XE250   HR PLATE 16X1500XCTLXE350
SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*X\s*(\d+(?:\.\d+)?)\s*X\s*(CTL|\d+(?:\.\d+)?)\s*X\s*([A-Z]{1,3}\d{3}[A-Z0-9]*)",
                     re.I)
CUT_PRODUCTS = ("PLATE", "SHEET", "CHEQ", "CHQ")


class SoReadError(Exception):
    pass


# ----------------------------------------------------------------------------- text
def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    try:
        reader = PdfReader(BytesIO(data))
        return "\n".join((p.extract_text() or "") for p in reader.pages)
    except Exception as e:
        raise SoReadError(f"Could not open the PDF: {e}")


def read_document(data: bytes, filename: str) -> tuple[dict, str]:
    """Returns (parsed SO, how it was read: 'text' or 'ocr')."""
    name = (filename or "").lower()
    is_pdf = data[:4] == b"%PDF" or name.endswith(".pdf")
    if is_pdf:
        text = pdf_text(data)
        if SO_RE.search(text):
            so = parse_so_text(text)
            if so["lines"]:
                return so, "text"
    mime = "application/pdf" if is_pdf else _image_mime(name, data)
    if not mime:
        raise SoReadError("Upload the sales order as a PDF, or a photo (JPG / PNG).")
    return ocr_with_claude(data, mime), "ocr"


def _image_mime(name: str, data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff" or name.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n" or name.endswith(".png"):
        return "image/png"
    if name.endswith(".webp"):
        return "image/webp"
    return ""


# ----------------------------------------------------------------------------- parse
def parse_size(desc: str) -> dict:
    """Size, grade and cut length from an SO description."""
    d = " ".join(desc.split())
    main, _, tail = d.partition("/")
    out = {"description": main.strip(), "material_no": "", "thick": 0.0, "width": 0.0, "length": 0.0,
           "ctl": False, "grade": "", "product": "", "cuttable": False}
    m = SIZE_RE.search(main)
    up = main.upper()
    out["product"] = next((p for p in CUT_PRODUCTS if p in up), "")
    if m:
        out["thick"], out["width"] = float(m.group(1)), float(m.group(2))
        out["ctl"] = m.group(3).upper() == "CTL"
        out["length"] = 0.0 if out["ctl"] else float(m.group(3))
        out["grade"] = m.group(4).upper()
    tail = tail.strip()
    mm = re.search(r"Material\s*No\.?\s*-?\s*([A-Z0-9-]+)", tail, re.I)
    if mm:
        out["material_no"] = mm.group(1)
    else:
        ml = re.fullmatch(r"X?\s*(\d{3,5})", tail, re.I)
        if ml and out["ctl"]:
            out["length"] = float(ml.group(1))
    out["cuttable"] = bool(m and out["product"] and out["thick"] and out["width"] and out["length"])
    return out


def _name_after(lines: list[str], label: str) -> str:
    """Party name under 'Billing Address :' / 'Shipping address' (it may wrap to a second line)."""
    for i, ln in enumerate(lines):
        if ln.strip().lower().startswith(label.lower()):
            parts = []
            for nxt in lines[i + 1:i + 4]:
                s = nxt.strip()
                if not s or (parts and (re.search(r"\d", s) or "," in s)):
                    break
                parts.append(s)
                if len(parts) == 2 or s.endswith(("LIMITED", "LTD", "LTD.", "CORPORATION", "CO", "CO.")):
                    break
            return " ".join(parts).strip()
    return ""


def parse_so_text(text: str) -> dict:
    text = text.split("TERMS OF SALES")[0]
    lines = [ln.rstrip() for ln in text.splitlines()]
    so = {"so_ref": "", "so_num": 0, "so_date": "", "po_no": "", "executive": "", "bill_to": "", "ship_to": "",
          "bill_gstin": "", "ship_gstin": "", "payment_terms": "", "lines": [], "total_qty": 0.0}
    m = SO_RE.search(text)
    if not m:
        raise SoReadError("This does not look like a BSC sales order (no SO/MA/... number found).")
    so["so_ref"], so["so_num"] = m.group(0), int(m.group(1))
    so["bill_to"] = _name_after(lines, "Billing Address")
    so["ship_to"] = _name_after(lines, "Shipping address")
    # the value block printed after "Please Delivery ..." : shipGSTIN, state, SO, date, PO, executive, state, billGSTIN
    vals = []
    for i, ln in enumerate(lines):
        if "Please Deliver" in ln:
            for nxt in lines[i + 1:i + 14]:
                s = nxt.strip()
                if not s or s.startswith("Vehicle") or "Product Description" in s:
                    break
                vals.append(s)
            break
    gst = [v for v in vals if GSTIN_RE.match(v)]
    if gst:
        so["ship_gstin"], so["bill_gstin"] = gst[0], gst[-1]
    if so["so_ref"] in vals:
        k = vals.index(so["so_ref"])
        after = vals[k + 1:]
        if after and DATE_RE.match(after[0]):
            d, mth, y = after[0].split("/")
            so["so_date"] = f"{y}-{mth}-{d}"
            after = after[1:]
        if after:
            so["po_no"] = after[0]
        if len(after) > 1:
            so["executive"] = after[1]
    pm = re.search(r"Payment Terms\s*:\s*(.+)", text)
    if pm:
        so["payment_terms"] = pm.group(1).strip()
    # item table: between the header row and "Total"
    body = text
    if "Vehicle No" in body:
        body = body.split("Vehicle No", 1)[1]
    body = re.split(r"\n\s*Total\s*\n", body, maxsplit=1)[0]
    body = "\n".join(ln for ln in body.splitlines() if "Product Description" not in ln and not ln.strip().startswith(":"))
    blob = " ".join(body.split())
    for g in LINE_RE.finditer(blob):
        desc = g.group(2)
        row = parse_size(desc)
        row.update({"sno": int(g.group(1)), "raw": desc.strip(), "qty": float(g.group(3)),
                    "pcs": int(g.group(4)) if g.group(4) else 0, "rate": float(g.group(5)),
                    "charges": float(g.group(6)), "amount": float(g.group(7))})
        so["lines"].append(row)
    so["total_qty"] = r3(sum(x["qty"] for x in so["lines"]))
    return so


# ----------------------------------------------------------------------------- OCR (scans / photos)
OCR_PROMPT = """This is a Bharat Steel (Chennai) sales order / delivery order. Read it and reply with JSON only:
{"so_ref": "SO/MA/028530/26-27", "so_date": "YYYY-MM-DD", "po_no": "", "executive": "",
 "bill_to": "billing party name", "ship_to": "shipping party name", "bill_gstin": "", "ship_gstin": "",
 "payment_terms": "",
 "lines": [{"sno": 1, "description": "exactly as printed, including any text after the slash",
            "qty": 5.976, "pcs": 42, "rate": 65680.00}]}
qty is in tons as printed (3 decimals). pcs is the Nos column (0 if empty). Use "" for anything not printed."""


def ocr_with_claude(data: bytes, mime: str) -> dict:
    from .config import integration
    key = integration("ANTHROPIC_API_KEY")
    if not key:
        raise SoReadError("This file has no readable text (a scan or a photo). Reading scans needs the "
                          "ANTHROPIC_API_KEY setting; until then upload the PDF printed from SAP.")
    import httpx
    block_type = "document" if mime == "application/pdf" else "image"
    body = {"model": integration("ANTHROPIC_MODEL", "claude-sonnet-5-5"), "max_tokens": 2000,
            "messages": [{"role": "user", "content": [
                {"type": block_type, "source": {"type": "base64", "media_type": mime,
                                                "data": base64.b64encode(data).decode()}},
                {"type": "text", "text": OCR_PROMPT}]}]}
    try:
        r = httpx.post("https://api.anthropic.com/v1/messages", json=body, timeout=60,
                       headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
        r.raise_for_status()
        txt = "".join(c.get("text", "") for c in r.json().get("content", []))
        j = json.loads(txt[txt.index("{"):txt.rindex("}") + 1])
    except SoReadError:
        raise
    except Exception as e:
        raise SoReadError(f"Could not read the scan: {e}")
    m = SO_RE.search(str(j.get("so_ref", "")))
    so = {k: str(j.get(k) or "") for k in ("so_ref", "so_date", "po_no", "executive", "bill_to", "ship_to",
                                           "bill_gstin", "ship_gstin", "payment_terms")}
    so["so_num"] = int(m.group(1)) if m else 0
    so["lines"] = []
    for x in j.get("lines") or []:
        row = parse_size(str(x.get("description", "")))
        row.update({"sno": int(x.get("sno") or len(so["lines"]) + 1), "raw": str(x.get("description", "")),
                    "qty": float(x.get("qty") or 0), "pcs": int(float(x.get("pcs") or 0)),
                    "rate": float(x.get("rate") or 0), "charges": 0.0, "amount": 0.0})
        so["lines"].append(row)
    if not so["lines"]:
        raise SoReadError("No item lines could be read from the scan.")
    so["total_qty"] = r3(sum(x["qty"] for x in so["lines"]))
    return so


# ----------------------------------------------------------------------------- SAP matching
def _norm(s: str) -> str:
    return re.sub(r"\s+", "", (s or "").upper())


def match_item(sap, line: dict):
    """Output item: the SAP item whose name is the SO description (SAP prints the item name on the SO)."""
    want = _norm(line["description"])
    try:
        rows = sap.items(line["description"], 20)
    except Exception:
        return None
    exact = [r for r in rows if _norm(r["name"]) == want]
    return (exact or [None])[0]


def match_so_lines(sap, so: dict) -> list[dict]:
    if not so.get("so_num"):
        return []
    try:
        rows = sap.so_lines(str(so["so_num"]), 200)
    except Exception:
        return []
    return [r for r in rows if r["num"] == so["so_num"] or str(r["num"]).endswith(str(so["so_num"]))]


def pick_coil(sap, t: float, w: float, grade: str, need: float, coil_whs: str = "38"):
    """The oldest coil in stock (FIFO) of the same thickness and width, same grade first. If it does not cover the
    order the caller warns (or shares the order over several coils, oldest first)."""
    from .calc import is_coil, same_size
    if not t or not w:                       # size not known: suggest nothing rather than a wrong coil
        return None, []
    try:
        rows = sap.batches("COIL", coil_whs, "", 5000)
    except Exception:
        return None, []
    from .config import settings
    cands = [r for r in rows if is_coil(r) and same_size(r, t, w) and r.get("on_hand", 0) >= settings.min_coil_qty]
    if not cands:
        return None, []
    g = (grade or "").upper()
    same = [r for r in cands if g and (r.get("grade") or "").upper().startswith(g)]
    pool = coil_order(same or cands)          # oldest first (FIFO), then small to big
    pick = pool[0]
    return pick, coil_order(cands)


def plan_drafts(sap, so: dict, density: float, warn_pct: float) -> dict:
    """Group the cuttable lines by coil size and choose a coil for each group. No database writes."""
    sap_lines = [] if so.get("from_sap") else match_so_lines(sap, so)
    from .config import coil_whs_for
    cwhs, _own = coil_whs_for(so.get("bill_to") or so.get("customer") or so.get("card_name"))   # Wheels India -> 45
    groups: dict[tuple, dict] = {}
    skipped = []
    for ln in so["lines"]:
        if not ln["cuttable"]:
            skipped.append({**ln, "why": "not a cut-to-size plate or sheet (no processing)"})
            continue
        item = ln["item"] if "item" in ln else match_item(sap, ln)
        sl = ln["sap_line"] if "sap_line" in ln else \
            next((s for s in sap_lines if _norm(s["item_name"]) == _norm(ln["description"])), None)
        theo = line_weight(ln["thick"], ln["width"], ln["length"], ln["pcs"], density) if ln["pcs"] else 0
        warn = ""
        if theo and ln["qty"] and abs(theo - ln["qty"]) / ln["qty"] * 100 > warn_pct:
            warn = f"SO says {ln['qty']:.3f} t but {ln['pcs']} pcs weigh {theo:.3f} t by size"
        key = (ln["thick"], ln["width"], ln["grade"])
        g = groups.setdefault(key, {"thick": ln["thick"], "width": ln["width"], "grade": ln["grade"],
                                     "lines": [], "need": 0.0})
        g["lines"].append({**ln, "item": item, "sap_line": sl, "theo": r3(theo), "warn": warn})
        g["need"] = r3(g["need"] + ln["qty"])
    out_groups = []
    for g in groups.values():
        need = r3(g["need"] * 1.02)  # 2 % for end cuts
        coil, cands = pick_coil(sap, g["thick"], g["width"], g["grade"], need, cwhs)
        g["coil"], g["coil_count"] = coil, len(cands)
        g["coil_short"] = r3(need - coil["on_hand"]) if coil and coil["on_hand"] < need else 0
        if g["coil_short"] and len(cands) > 1 and all(ln["pcs"] for ln in g["lines"]):
            out_groups.extend(split_over_coils(g, cands))
        else:
            out_groups.append(g)
    return {"groups": out_groups, "skipped": skipped, "sap_found": bool(sap_lines) or bool(so.get("from_sap"))}


def split_over_coils(g: dict, cands: list[dict]) -> list[dict]:
    """One coil is not enough: share the pieces over several coils (same grade first; then oldest first and small to big
    first, so part coils are used up), one draft per coil. Pieces are whole; each weighs what the SO line says."""
    gr = (g["grade"] or "").upper()
    coils = sorted(cands, key=lambda r: (not (r.get("grade") or "").upper().startswith(gr), coil_order_key(r)))
    left = [{**ln, "pw": ln["qty"] / ln["pcs"], "left": ln["pcs"]} for ln in g["lines"]]
    parts = []
    for coil in coils:
        cap = coil["on_hand"] / 1.02
        lines = []
        for ln in left:
            if ln["left"] <= 0:
                continue
            n = min(ln["left"], int(cap // ln["pw"]))
            if n <= 0:
                continue
            ln["left"] -= n
            cap -= n * ln["pw"]
            lines.append({**{k: v for k, v in ln.items() if k not in ("pw", "left")}, "pcs": n, "qty": r3(n * ln["pw"]),
                          "theo": 0, "warn": ln.get("warn", "") if n == ln["pcs"] else ""})
        if lines:
            parts.append({**g, "lines": lines, "need": r3(sum(x["qty"] for x in lines)), "coil": coil,
                          "coil_short": 0, "split": True})
        if all(ln["left"] <= 0 for ln in left):
            break
    rest = [{**{k: v for k, v in ln.items() if k not in ("pw", "left")}, "pcs": ln["left"],
             "qty": r3(ln["left"] * ln["pw"]), "theo": 0, "warn": ""} for ln in left if ln["left"] > 0]
    if rest:
        parts.append({**g, "lines": rest, "need": r3(sum(x["qty"] for x in rest)), "coil": None, "coil_short": 0,
                      "split": True})
    return parts


# ----------------------------------------------------------------------------- from SAP open sales orders
def so_from_sap(rows: list[dict]) -> dict:
    """Open SO lines of ONE sales order (from sap.open_orders) in the same shape the PDF reader gives.
    Sizes come from the item name; if it does not carry them, from the line's thickness/width/length fields."""
    h = rows[0]
    so = {"so_ref": f"SO {h['num']}", "so_num": h["num"], "so_date": h["date"], "po_no": h.get("po", ""),
          "executive": h.get("executive", ""), "bill_to": h["card_name"], "ship_to": h.get("ship_to", ""),
          "bill_gstin": "", "ship_gstin": "", "payment_terms": "", "lines": [], "from_sap": True}
    for r in rows:
        ln = parse_size(r["item_name"])
        if not ln["cuttable"] and r.get("thick") and r.get("width") and r.get("length"):
            ln.update({"thick": r["thick"], "width": r["width"], "length": r["length"],
                       "cuttable": bool(ln["product"] or "CTL" in r["item_name"].upper())})
        ln.update({"sno": r["line"] + 1, "raw": r["item_name"], "qty": r3(r["open_qty"]),
                   "pcs": int(r.get("open_pcs") or 0), "rate": 0.0, "charges": 0.0, "amount": 0.0,
                   "item": {"code": r["item_code"], "name": r["item_name"]},
                   "sap_line": {k: r[k] for k in ("entry", "num", "line", "card_code", "card_name", "item_name")}})
        so["lines"].append(ln)
    so["total_qty"] = r3(sum(x["qty"] for x in so["lines"]))
    return so
