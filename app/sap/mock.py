"""In-memory stand-in for SAP, used in demo mode and tests.

Sample batches, items and warehouses are modelled on BSC_FINAL (Dec 2026 discovery run), so
screens behave the way they will against live SAP. Postings change this fake stock only.
"""
from __future__ import annotations

import copy
import re
import threading
from datetime import date, timedelta

from ..calc import coil_order, r3
from .service_layer import SapError

WAREHOUSES = [
    {"code": "11", "name": "Chennai Warehouse", "bins": True},
    {"code": "38", "name": "Chennai Warehouse - COIL", "bins": True},
    {"code": "45", "name": "WHEELS INDIA WAREHOUSE", "bins": True},
    {"code": "52", "name": "Chennai - Subcontract Warehouse", "bins": False},
    {"code": "53", "name": "AL-Job work", "bins": True},
    {"code": "54", "name": "JobWork General", "bins": True},
    {"code": "58", "name": "Job work - Customer coils", "bins": False},
    {"code": "60", "name": "SFG Warehouse - Chennai (to be created)", "bins": False},
]
BINS = {
    "11": ["11-A-SHED-A1", "11-A-SHED-A2", "11-B-SHED-B1", "11-B-SHED-B2", "11-QC-HOLD"],
    "38": ["38-A-SHED-A1", "38-A-SHED-A3-A4", "38-B-SHED-B2"],
    "45": ["45-WI-RM-01", "45-WI-FG-01"],
    "53": ["53-AL-RM-01", "53-AL-FG-01"],
    "54": ["54-JW-01"],
}
ITEMS = [
    ("HR000000000136", "SAIL HR COIL 10MMX1250/E250", "E250", 10, 1250, 0),
    ("HR000000000088", "SAIL HR COIL 12MMX1500", "E250", 12, 1500, 0),
    ("NMDC000000000018", "NMDC HR COIL 10MMX1500/E350", "E350", 10, 1500, 0),
    ("HRC000000000029", "HR PLATE 10X1250X2500XE250", "E250", 10, 1250, 2500),
    ("HRC000000000030", "HR PLATE 10X1250X5000XE250", "E250", 10, 1250, 5000),
    ("HRC000000000031", "HR PLATE 10X1250X6300XE250", "E250", 10, 1250, 6300),
    ("HRC000000000079", "HR PLATE 10X1500X6300XE250", "E250", 10, 1500, 6300),
    ("HRC000000000141", "HR PLATE 10X1500X2500XE350", "E350", 10, 1500, 2500),
    ("HRC000000000142", "HR PLATE 12X1500X6300XE250", "E250", 12, 1500, 6300),
    ("HRC000000000143", "HR PLATE 12X1500XCTL", "E250", 12, 1500, 0),
    ("JW000000000262", "WHEELS INDIA HR COIL 12.1X1250", "S355", 12.1, 1250, 0),
    ("JW000000000263", "WHEELS INDIA HR PLATE 12.1X1250X2486", "S355", 12.1, 1250, 2486),
    ("HR000000000147", "SAIL HR COIL 12.1MMX1250/S355", "S355", 12.1, 1250, 0),
    ("RDU000000000268", "WUHAN HR PRIME BLANKS/FLATS 12.1X105X2486 WIR006", "S355", 12.1, 105, 2486),
    # sizes on the Dec 2026 sample sales orders (SO 28505, 28522, 28529-28531)
    ("HR000000000140", "SAIL HR COIL 5.8MMX1250/E250", "E250", 5.8, 1250, 0),
    ("HR000000000141", "SAIL HR COIL 7.8MMX1250/E250", "E250", 7.8, 1250, 0),
    ("HR000000000142", "SAIL HR COIL 4.8MMX1250/E250", "E250", 4.8, 1250, 0),
    ("HR000000000143", "SAIL HR COIL 3MMX1500/E250", "E250", 3, 1500, 0),
    ("HR000000000144", "SAIL HR COIL 5MMX1500/E250", "E250", 5, 1500, 0),
    ("HR000000000145", "SAIL HR COIL 8MMX1250/E250", "E250", 8, 1250, 0),
    ("HR000000000146", "SAIL HR COIL 12MMX1250/E250", "E250", 12, 1250, 0),
    ("HR000000000147", "SAIL HR COIL 16MMX1500/E350", "E350", 16, 1500, 0),
    ("HRC000000000201", "HR PLATE 5.8X1250X2500XE250", "E250", 5.8, 1250, 2500),
    ("HRC000000000202", "HR PLATE 7.8X1250X2500XE250", "E250", 7.8, 1250, 2500),
    ("HRC000000000203", "HR SHEET 4.8X1250X2500XE250", "E250", 4.8, 1250, 2500),
    ("HRC000000000204", "HR SHEET 03X1500X2500XE250", "E250", 3, 1500, 2500),
    ("HRC000000000205", "HR PLATE 05X1500XCTLXE250", "E250", 5, 1500, 0),
    ("HRC000000000206", "HR PLATE 08X1250X2500XE250", "E250", 8, 1250, 2500),
    ("HRC000000000207", "HR PLATE 10X1250X2500XE250", "E250", 10, 1250, 2500),
    ("HRC000000000208", "HR PLATE 12X1250X2500XE250", "E250", 12, 1250, 2500),
    ("HRC000000000209", "HR PLATE 16X1250X2500XE250", "E250", 16, 1250, 2500),
    ("HRC000000000210", "HR PLATE 20X1250X2500XE250", "E250", 20, 1250, 2500),
    ("HRC000000000211", "HR Plate 25X1250X2500XE250", "E250", 25, 1250, 2500),
    ("HRC000000000212", "HR PLATE 16X1500XCTLXE350", "E350", 16, 1500, 0),
    ("HRC000000000213", "HR PLATE 20X1500X12600XE350", "E350", 20, 1500, 12600),
    ("HRC000000000214", "HR PLATE 20X2000X12500XE350", "E350", 20, 2000, 12500),
    ("HRC000000000215", "HR PLATE 16X1500X6300XE350", "E350", 16, 1500, 6300),
    ("OTH000000000218", "MS  SCRAP", "", 0, 0, 0),
    ("ENDCUT", "DIFFECTIVE & SCRAP (HR/CHEQ)", "", 0, 0, 0),
]


def _seed_batches():
    b = []

    def add(item, batch, whs, binc, qty, price, coil, grade, t, w, l=0, heat="", tc="", cust=("", ""), in_date="", pcs=0):
        if not in_date:   # sample receipt dates: older batch numbers came in earlier
            n = int(re.sub(r"\D", "", batch)[-3:] or 0)
            in_date = (date(2026, 12, 20) - timedelta(days=(400 - n % 400) // 6)).isoformat()
        b.append({"item_code": item, "batch": batch, "whs": whs, "bin": binc, "on_hand": qty, "price": price,
                  "coil_no": coil, "mother_coil": "", "grade": grade, "thick": t, "width": w, "length": l,
                  "heat_no": heat, "tc_no": tc, "pcs": pcs, "cust_code": cust[0], "cust_name": cust[1],
                  "in_date": in_date})
    add("HR000000000136", "JW-012301", "38", "38-A-SHED-A1", 25.412, 62950.0, "2619711 / NF077801", "E250", 10, 1250,
        heat="H41207", tc="TC/SAIL/88213")
    add("HR000000000136", "JW-012317", "38", "38-A-SHED-A3-A4", 24.876, 63010.0, "2619744 / NF077839", "E250", 10, 1250,
        heat="H41233", tc="TC/SAIL/88290")
    add("HR000000000088", "JW-012295", "38", "38-A-SHED-A3-A4", 24.960, 62880.0, "2619630 / NF077742", "E250", 12, 1500,
        heat="H41190", tc="TC/SAIL/88175")
    add("NMDC000000000018", "JW-012288", "38", "38-B-SHED-B2", 21.730, 63100.0, "NM2611090", "E350", 10, 1500,
        heat="NMH7781", tc="TC/NMDC/5521")
    add("JW000000000262", "WI-004412", "45", "45-WI-RM-01", 18.240, 0.0, "WI-C-88120", "S355", 12.1, 1250,
        cust=("BSC00418", "WHEELS INDIA LIMITED"), in_date="2026-12-14")
    add("JW000000000262", "WI-004398", "45", "45-WI-RM-01", 16.870, 0.0, "WI-C-88097", "S355", 12.1, 1250,
        cust=("BSC00418", "WHEELS INDIA LIMITED"), in_date="2026-12-11")
    add("JW000000000262", "WI-004431", "45", "45-WI-RM-01", 19.520, 0.0, "WI-C-88146", "S355", 12.1, 1250,
        cust=("BSC00418", "WHEELS INDIA LIMITED"), in_date="2026-12-18")
    # job-work and subcontract coils of the 3 x 1500 size (Job Work -> 45/53/58 only; Subcontracting -> 52 only)
    add("HR000000000143", "AL-007731", "53", "53-AL-RM-01", 11.420, 0.0, "AL-C-55102", "E250", 3, 1500,
        cust=("BSC00502", "ASHOK LEYLAND LIMITED"), in_date="2026-12-09")
    add("HR000000000143", "JW-058114", "58", "", 9.880, 0.0, "KS-C-1188", "E250", 3, 1500,
        cust=("BSC00305", "KAVERI STRUCTURALS PVT LTD"), in_date="2026-12-10")
    add("HR000000000143", "SC-005219", "52", "", 13.050, 63300.0, "2620190 / NF078201", "E250", 3, 1500,
        in_date="2026-12-08")
    # a scrap remainder of a coil (0.149 t): never offered as an input coil
    add("HR000000000143", "JW-012399", "38", "38-A-SHED-A1", 0.149, 63300.0, "2620099 / NF078099", "E250", 3, 1500,
        in_date="2026-11-20")
    # our own coil of the same size in 38: must NOT be offered for a Wheels India order
    add("HR000000000147", "JW-012360", "38", "38-A-SHED-A1", 20.110, 63400.0, "2620170 / NF078180", "S355", 12.1, 1250,
        in_date="2026-12-05")
    add("HRC000000000031", "JW-011997-C", "11", "11-A-SHED-A1", 8.551, 62950.0, "2619625 / NF077738", "E250", 10, 1250,
        6300)
    # coils for the sample sales orders
    add("HR000000000140", "JW-012340", "38", "38-A-SHED-A1", 18.420, 63400.0, "2620105 / NF078110", "E250", 5.8, 1250,
        heat="H41302", tc="TC/SAIL/88402")
    add("HR000000000141", "JW-012344", "38", "38-A-SHED-A3-A4", 21.050, 63350.0, "2620121 / NF078126", "E250", 7.8,
        1250, heat="H41310", tc="TC/SAIL/88410")
    add("HR000000000142", "JW-012338", "38", "38-B-SHED-B2", 16.880, 63600.0, "2620098 / NF078101", "E250", 4.8, 1250,
        heat="H41299", tc="TC/SAIL/88399")
    add("HR000000000143", "JW-012350", "38", "38-A-SHED-A1", 14.210, 64100.0, "2620140 / NF078150", "E250", 3, 1500,
        heat="H41320", tc="TC/SAIL/88420")
    add("HR000000000144", "JW-012352", "38", "38-B-SHED-B2", 23.400, 63500.0, "2620144 / NF078155", "E250", 5, 1500,
        heat="H41322", tc="TC/SAIL/88422")
    add("HR000000000145", "JW-012355", "38", "38-A-SHED-A3-A4", 19.950, 63200.0, "2620150 / NF078160", "E250", 8, 1250,
        heat="H41325", tc="TC/SAIL/88425")
    add("HR000000000146", "JW-012358", "38", "38-A-SHED-A1", 22.600, 63150.0, "2620155 / NF078166", "E250", 12, 1250,
        heat="H41327", tc="TC/SAIL/88427")
    add("HR000000000147", "JW-012361", "38", "38-B-SHED-B2", 24.300, 70100.0, "2620160 / NF078170", "E350", 16, 1500,
        heat="H41330", tc="TC/SAIL/88430")
    add("HR000000000147", "JW-012362", "38", "38-B-SHED-B2", 25.150, 70100.0, "2620161 / NF078171", "E350", 16, 1500,
        heat="H41331", tc="TC/SAIL/88431")
    # more coils of the sample-order sizes, received on different days, so the FIFO list has something to order
    extra = [("HR000000000143", "3", "1500", ["2026-12-13", "2026-12-15", "2026-12-18"], [9.85, 17.32, 12.06]),
             ("HR000000000140", "5.8", "1250", ["2026-12-14", "2026-12-16", "2026-12-19"], [21.40, 11.75, 19.66]),
             ("HR000000000142", "4.8", "1250", ["2026-12-12", "2026-12-17"], [14.95, 22.10]),
             ("HR000000000141", "7.8", "1250", ["2026-12-15", "2026-12-18"], [12.44, 24.03]),
             ("HR000000000144", "5", "1500", ["2026-12-13", "2026-12-16", "2026-12-19"], [16.20, 8.74, 20.31]),
             ("HR000000000145", "8", "1250", ["2026-12-14", "2026-12-17"], [18.62, 13.09]),
             ("HR000000000146", "12", "1250", ["2026-12-15", "2026-12-18"], [23.48, 15.37])]
    n = 400
    for item, t, w, dates, qtys in extra:
        for d, q in zip(dates, qtys):
            n += 1
            add(item, f"JW-012{n}", "38", "38-B-SHED-B2" if n % 2 else "38-A-SHED-A1", q, 63300.0,
                f"26{n}0 / NF079{n}", "E250", float(t), float(w), heat=f"H41{n}", tc=f"TC/SAIL/89{n}", in_date=d)
    # cut stock already made (plates / sheets in the Chennai warehouse), for Sales > Stock order
    for item, batch, binc, qty, coil, grade, t, w, l, pcs in [
        ("HRC000000000201", "JW-012240-C", "11-A-SHED-A1", 4.428, "2619580 / NF077690", "E250", 5.8, 1250, 2500, 31),
        ("HRC000000000201", "JW-012262-C", "11-A-SHED-A2", 2.857, "2619601 / NF077711", "E250", 5.8, 1250, 2500, 20),
        ("HRC000000000203", "JW-012251-C", "11-A-SHED-A2", 3.554, "2619588 / NF077700", "E250", 4.8, 1250, 2500, 30),
        ("HRC000000000206", "JW-012270-C", "11-B-SHED-B1", 5.925, "2619612 / NF077720", "E250", 8, 1250, 2500, 30),
        ("HRC000000000208", "JW-012275-C", "11-B-SHED-B1", 7.406, "2619615 / NF077724", "E250", 12, 1250, 2500, 25),
        ("HRC000000000141", "JW-012281-C", "11-B-SHED-B2", 5.333, "NM2611071", "E350", 10, 1500, 2500, 18),
        ("HRC000000000142", "JW-012283-C", "11-B-SHED-B2", 8.954, "2619640 / NF077750", "E250", 12, 1500, 6300, 10),
        ("HRC000000000215", "JW-012290-C", "11-B-SHED-B2", 9.551, "2619650 / NF077760", "E350", 16, 1500, 6300, 8),
    ]:
        add(item, batch, "11", binc, qty, 66500.0, coil, grade, t, w, l, pcs=pcs)
    for x in b:
        x["mother_coil"] = x.get("mother_coil") or ""
    return b


SEED_VER = 8   # bump when sample coils are added, so a saved demo stock picks them up


def _so(entry, num, date, code, name, lines):
    return [{"entry": entry, "num": num, "date": date, "card_code": code, "card_name": name, "line": i,
             "item_code": it, "item_name": nm, "qty": q, "open_qty": q, "pcs": pcs, "length": l, "thick": t,
             "width": w, "prod_req": "Y"} for i, (it, nm, q, pcs, t, w, l) in enumerate(lines)]


SAMPLE_SO_LINES = (
    _so(38529, 28529, "2026-12-21", "BSC00102", "ASHOK LEYLAND LIMITED",
        [("HRC000000000203", "HR SHEET 4.8X1250X2500XE250", 2.355, 20, 4.8, 1250, 2500)])
    + _so(38530, 28530, "2026-12-21", "BSC00102", "ASHOK LEYLAND LIMITED",
          [("HRC000000000201", "HR PLATE 5.8X1250X2500XE250", 5.976, 42, 5.8, 1250, 2500)])
    + _so(38531, 28531, "2026-12-21", "BSC00102", "ASHOK LEYLAND LIMITED",
          [("HRC000000000202", "HR PLATE 7.8X1250X2500XE250", 2.296, 12, 7.8, 1250, 2500)])
    + _so(38522, 28522, "2026-12-21", "BSC00377", "BHARKATH STEEL CORPORATION",
          [("HRC000000000204", "HR SHEET 03X1500X2500XE250", 10.7, 120, 3, 1500, 2500),
           ("HRC000000000205", "HR PLATE 05X1500XCTLXE250", 11.7, 65, 5, 1500, 3000),
           ("HRC000000000206", "HR PLATE 08X1250X2500XE250", 2.0, 10, 8, 1250, 2500),
           ("HRC000000000207", "HR PLATE 10X1250X2500XE250", 1.26, 5, 10, 1250, 2500),
           ("HRC000000000208", "HR PLATE 12X1250X2500XE250", 0.95, 3, 12, 1250, 2500),
           ("HRC000000000209", "HR PLATE 16X1250X2500XE250", 0.83, 2, 16, 1250, 2500),
           ("HRC000000000210", "HR PLATE 20X1250X2500XE250", 1.0, 2, 20, 1250, 2500),
           ("HRC000000000211", "HR Plate 25X1250X2500XE250", 0.64, 1, 25, 1250, 2500)])
    + _so(38540, 28540, "2026-12-22", "BSC00418", "WHEELS INDIA LIMITED",
          [("JW000000000263", "WHEELS INDIA HR PLATE 12.1X1250X2486", 14.73, 50, 12.1, 1250, 2486)])
    + _so(38505, 28505, "2026-12-19", "BSC00519", "G D ENGINEERS AND CONTRACTORS PRIVATE LIMITED",
          [("HRC000000000212", "HR PLATE 16X1500XCTLXE350", 40.9, 18, 16, 1500, 12000),
           ("HRC000000000213", "HR PLATE 20X1500X12600XE350", 3.0, 1, 20, 1500, 12600),
           ("HRC000000000214", "HR PLATE 20X2000X12500XE350", 7.9, 2, 20, 2000, 12500),
           ("ANG000000000050", "VIZAG MS ANGLE 50X50X6MM", 1.17, 0, 0, 0, 0),
           ("HRC000000000215", "HR PLATE 16X1500X6300XE350", 2.3, 2, 16, 1500, 6300)])
)


SO_HEADERS = {   # PO, executive, ship-to, due date for the sample orders
    1036313: ("SM/PO/2026/884", "VARSHA.K", "SRI MURUGAN ENGINEERING WORKS", "2026-12-16"),
    28529: ("6080026681", "SHIVAM", "HITECH LASER CUT", "2026-12-24"),
    28530: ("6080026682", "SHIVAM", "HITECH LASER CUT", "2026-12-24"),
    28531: ("6080026683", "SHIVAM", "HITECH LASER CUT", "2026-12-24"),
    28540: ("WIL/PO/26/4471", "VARSHA.K", "WHEELS INDIA LIMITED", "2026-12-27"),
    28522: ("57", "VARSHA.K", "BHARKATH STEEL CORPORATION", "2026-12-23"),
    28505: ("GD/BS/2627/10(R)", "VENKADESH BABU", "G D ENGINEERS AND CONTRACTORS PRIVATE LIMITED", "2026-12-26"),
}


class MockSap:
    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        self.stock = _seed_batches()
        self.docs = []          # posted documents
        self.calls = []         # every changeset posted (for tests)
        self.fail_next = None   # set to an error message to make the next post fail
        self.uncertain_next = False
        self._abs = 1000
        self._entry = {"gi": 7000, "gr": 6000, "wtr": 3000, "wtq": 400}
        self._num = {"gi": 5003000, "gr": 2103000, "wtr": 4001000, "wtq": 4101000}
        self.batch_fields = {}
        for x in self.stock:
            self._abs += 1
            x["abs_entry"] = self._abs

    # ---- reader -----------------------------------------------------------
    def ping(self):
        return "MOCK - Bharat Steel Chennai Pvt Ltd (demo data)"

    def warehouses(self):
        return copy.deepcopy(WAREHOUSES)

    def bins(self, whs):
        return [{"abs": 100 * (int(whs) if whs.isdigit() else 1) + i + 1, "code": c}
                for i, c in enumerate(BINS.get(whs, []))]

    def _bin_abs(self, whs, code):
        return next((b["abs"] for b in self.bins(whs) if b["code"] == code), None)

    def _bin_code(self, whs, abs_):
        return next((b["code"] for b in self.bins(whs) if b["abs"] == abs_), None)

    def _item_row(self, it):
        code, name, grade, t, w, l = it
        return {"code": code, "name": name, "group": 0, "uom": "MTS", "batch": True, "grade": grade,
                "thick": t, "width": w, "length": l}

    def items(self, q="", limit=50):
        q = (q or "").lower()
        return [self._item_row(i) for i in ITEMS if q in i[0].lower() or q in i[1].lower()][:limit]

    def item(self, code):
        return next((self._item_row(i) for i in ITEMS if i[0] == code), None)

    def _name(self, code):
        it = self.item(code)
        return it["name"] if it else code

    def _agg(self, rows):
        """Collapse bin rows to one row per batch+warehouse, like OBTQ."""
        out = {}
        for x in rows:
            k = (x["item_code"], x["batch"], x["whs"])
            if k not in out:
                d = {k2: v for k2, v in x.items() if k2 != "bin"}
                d["item_name"] = self._name(x["item_code"])
                out[k] = d
            else:
                out[k]["on_hand"] = r3(out[k]["on_hand"] + x["on_hand"])
        return list(out.values())

    def batches(self, q="", whs="", item="", limit=100):
        q = (q or "").lower()
        rows = [x for x in self.stock if x["on_hand"] > 0 and (not whs or x["whs"] == whs)
                and (not item or x["item_code"] == item)]
        res = [r for r in self._agg(rows) if not q or q in r["batch"].lower() or q in r["coil_no"].lower()
               or q in r["item_code"].lower() or q in r["item_name"].lower() or q in r["mother_coil"].lower()]
        return copy.deepcopy(coil_order(res)[:limit])

    def grades(self) -> list[str]:
        """Demo: the grades on the sample items and batches, plus the usual IS 2062 / structural grades."""
        g = {i[2] for i in ITEMS if i[2]} | {x["grade"] for x in self.stock if x.get("grade")}
        g |= {"E250 A", "E250 BR", "E250 C", "E300", "E350 BR", "E410", "E450", "E550", "E600", "E650", "SA516 GR70"}
        return sorted(x.upper() for x in g)

    def finished_stock(self, whs="", limit=5000):
        from ..config import settings
        rows = [x for x in self.stock if x["on_hand"] > 0 and (not whs or x["whs"] == whs)
                and x["item_code"] not in (settings.scrap_item, settings.endcut_item)]
        rows = [r for r in self._agg(rows) if "COIL" not in r["item_name"].upper()]
        return copy.deepcopy(rows[:limit])

    def batch(self, item, batch, whs=""):
        rows = [x for x in self.stock if x["item_code"] == item and x["batch"] == batch and (not whs or x["whs"] == whs)]
        agg = self._agg(rows)
        if agg:
            return copy.deepcopy(agg[0])
        known = [x for x in self.stock if x["item_code"] == item and x["batch"] == batch]
        if known:
            d = {k: v for k, v in known[0].items() if k != "bin"}
            d.update(on_hand=0.0, item_name=self._name(item))
            return d
        return None

    def batch_bins(self, abs_entry, whs):
        rows = [x for x in self.stock if x["abs_entry"] == int(abs_entry) and x["whs"] == whs and x["on_hand"] > 0]
        return [{"abs": self._bin_abs(whs, x["bin"]), "code": x["bin"], "qty": x["on_hand"]} for x in rows if x["bin"]]

    def batch_names_like(self, prefix):
        return {x["batch"] for x in self.stock if x["batch"].startswith(prefix)}

    def so_lines(self, q="", limit=100):
        rows = [
            {"entry": 36313, "num": 1036313, "date": "2026-12-10", "card_code": "BSC00211",
             "card_name": "SRI MURUGAN ENGINEERING WORKS", "line": 7, "item_code": "HRC000000000079",
             "item_name": "HR PLATE 10X1500X6300XE250", "qty": 2.225, "open_qty": 2.225, "pcs": 3,
             "length": 6300, "thick": 10, "width": 1500, "prod_req": "Y"},
            {"entry": 36320, "num": 1036320, "date": "2026-12-11", "card_code": "BSC00305",
             "card_name": "KAVERI STRUCTURALS PVT LTD", "line": 0, "item_code": "HRC000000000143",
             "item_name": "HR PLATE 12X1500XCTL", "qty": 6.0, "open_qty": 6.0, "pcs": 24,
             "length": 2700, "thick": 12, "width": 1500, "prod_req": "Y"},
        ] + SAMPLE_SO_LINES
        q = (q or "").lower()
        return [r for r in rows if not q or q in str(r["num"]) or q in r["card_name"].lower()
                or q in r["item_code"].lower() or q in r["item_name"].lower()][:limit]

    def open_orders(self, q="", date_from="", date_to="", limit=1000):
        q = (q or "").lower()
        out = []
        for r in self.so_lines("", 10000):
            po, ex, ship, due = SO_HEADERS.get(r["num"], ("", "", "", r["date"]))
            if date_from and r["date"] < date_from or date_to and r["date"] > date_to:
                continue
            if q and not any(q in str(v).lower() for v in (r["num"], r["card_name"], r["item_code"], r["item_name"], po)):
                continue
            out.append({**r, "po": po, "executive": ex, "ship_to": ship, "due": due, "whs": "11",
                        "open_pcs": round(r["pcs"] * r["open_qty"] / r["qty"]) if r["qty"] and r["pcs"] else 0})
        out.sort(key=lambda r: (r["date"], r["entry"]), reverse=True)
        return out[:limit]

    def partners(self, q="", card_type="", limit=50):
        rows = [{"code": "BSC00211", "name": "SRI MURUGAN ENGINEERING WORKS", "type": "C"},
                {"code": "BSC00305", "name": "KAVERI STRUCTURALS PVT LTD", "type": "C"},
                {"code": "BSC00418", "name": "WHEELS INDIA LIMITED", "type": "C"},
                {"code": "BSC00502", "name": "ASHOK LEYLAND LIMITED", "type": "C"},
                {"code": "BSV00592", "name": "STEEL AUTHORITY OF INDIA LTD", "type": "S"},
                {"code": "BSV00731", "name": "ANNAI STEEL PROCESSORS (SUBCONTRACT)", "type": "S"}]
        q = (q or "").lower()
        return [r for r in rows if (not q or q in r["name"].lower() or q in r["code"].lower())
                and (not card_type or r["type"] == card_type)][:limit]

    def find_doc(self, kind, marker):
        for d in reversed(self.docs):
            if d["kind"] == kind and marker in (d["payload"].get("Comments") or ""):
                return d["entry"], d["num"]
        return None

    # ---- writer -----------------------------------------------------------
    def login(self):
        return True

    def _take(self, item, batch, whs, qty, bin_abs):
        binc = self._bin_code(whs, bin_abs) if bin_abs else None
        rows = [x for x in self.stock if x["item_code"] == item and x["batch"] == batch and x["whs"] == whs
                and (binc is None or x["bin"] == binc)]
        have = r3(sum(x["on_hand"] for x in rows))
        if have + 1e-9 < qty:
            raise SapError(f"Quantity falls into negative inventory: {item} batch {batch} in {whs}"
                           f"{' bin ' + binc if binc else ''} has {have}, needs {qty}")
        left = qty
        for x in rows:
            use = min(x["on_hand"], left)
            x["on_hand"] = r3(x["on_hand"] - use)
            left = r3(left - use)
            if left <= 0:
                break
        return rows[0] if rows else None

    def _put(self, item, batch, whs, qty, bin_abs, price, template=None):
        binc = self._bin_code(whs, bin_abs) if bin_abs else ""
        row = next((x for x in self.stock if x["item_code"] == item and x["batch"] == batch and x["whs"] == whs
                    and x["bin"] == binc), None)
        if row:
            row["on_hand"] = r3(row["on_hand"] + qty)
            return row
        same = next((x for x in self.stock if x["item_code"] == item and x["batch"] == batch), None)
        if same:
            abs_entry = same["abs_entry"]
        else:
            self._abs += 1
            abs_entry = self._abs
        base = copy.deepcopy(same or template or {})
        base.update({"item_code": item, "batch": batch, "whs": whs, "bin": binc, "on_hand": r3(qty),
                     "price": price if price is not None else base.get("price", 0.0), "abs_entry": abs_entry})
        for k in ("coil_no", "mother_coil", "grade", "heat_no", "tc_no", "cust_code", "cust_name"):
            base.setdefault(k, "")
        for k in ("thick", "width", "length", "pcs"):
            base.setdefault(k, 0)
        if not same:
            base["in_date"] = date.today().isoformat()
        self.stock.append(base)
        return base

    @staticmethod
    def _bin_of(line, action=None):
        allocs = line.get("DocumentLinesBinAllocations") or line.get("StockTransferLinesBinAllocations") or []
        for a in allocs:
            if action is None or a.get("BinActionType") == action:
                return a.get("BinAbsEntry")
        return None

    def post_changeset(self, ops):
        with self._lock:
            self.calls.append(copy.deepcopy(ops))
            if self.fail_next:
                msg, self.fail_next = self.fail_next, None
                raise SapError(msg)
            snapshot = copy.deepcopy(self.stock)
            try:
                results = []
                for kind, p in ops:
                    for ln in p.get("DocumentLines") or p.get("StockTransferLines") or []:
                        q = float(ln["Quantity"])
                        b = ln["BatchNumbers"][0]["BatchNumber"]
                        if kind == "gi":
                            self._take(ln["ItemCode"], b, ln["WarehouseCode"], q, self._bin_of(ln))
                        elif kind == "gr":
                            self._put(ln["ItemCode"], b, ln["WarehouseCode"], q, self._bin_of(ln),
                                      float(ln.get("UnitPrice") or 0))
                        elif kind == "wtr":
                            src = self._take(ln["ItemCode"], b, ln["FromWarehouseCode"], q,
                                             self._bin_of(ln, "batFromWarehouse"))
                            self._put(ln["ItemCode"], b, ln["WarehouseCode"], q, self._bin_of(ln, "batToWarehouse"),
                                      None, template=src)
                    self._entry[kind] += 1
                    self._num[kind] += 1
                    doc = {"kind": kind, "entry": self._entry[kind], "num": self._num[kind], "payload": p}
                    self.docs.append(doc)
                    results.append({"entry": doc["entry"], "num": doc["num"]})
            except Exception:
                self.stock = snapshot
                raise
            if self.uncertain_next:
                self.uncertain_next = False
                raise SapError("No reply from SAP Service Layer (simulated timeout)", uncertain=True)
            return results

    def set_batch_fields(self, item_code, batch, fields):
        self.batch_fields[(item_code, batch)] = dict(fields)
        mapping = {"U_CoilNo": "coil_no", "U_Mothercoil": "mother_coil", "U_Grade": "grade", "U_Thick": "thick",
                   "U_Width": "width", "U_Length": "length", "U_HeatNo": "heat_no", "U_TestCertifiedNO": "tc_no",
                   "U_Pcs": "pcs", "U_CustCode": "cust_code", "U_CustName": "cust_name"}
        for x in self.stock:
            if x["item_code"] == item_code and x["batch"] == batch:
                for k, v in fields.items():
                    if k in mapping:
                        x[mapping[k]] = v


class PersistentMock(MockSap):
    """Demo SAP whose stock lives in the app database, so every server instance (Vercel) sees the same
    stock and postings survive restarts. Used only in demo mode with mock_persist on."""
    KEY = "mock_sap"
    FIELDS = ("stock", "docs", "_abs", "_entry", "_num")

    def __init__(self, session_factory):
        self._sf = session_factory
        self._ver = -1
        super().__init__()

    def _state(self):
        st = {f: getattr(self, f) for f in self.FIELDS}
        st["docs"] = st["docs"][-500:]   # enough for retry checks; keeps the row small
        st["seed_ver"] = SEED_VER
        return st

    def refresh(self):
        """Load the shared stock if another instance changed it (one tiny query when nothing changed)."""
        import json
        from ..models import KeyValue
        with self._sf() as db:
            ver = db.query(KeyValue.version).filter(KeyValue.key == self.KEY).scalar()
            if ver is None:
                db.add(KeyValue(key=self.KEY, value=json.dumps(self._state()), version=1))
                try:
                    db.commit()
                    self._ver = 1
                except Exception:
                    db.rollback()
                return
            if ver == self._ver:
                return
            row = db.get(KeyValue, self.KEY)
            st = json.loads(row.value)
            with self._lock:
                for f, v in st.items():
                    if f in self.FIELDS:
                        setattr(self, f, v)
                self._ver = row.version
            if st.get("seed_ver", 1) < SEED_VER:
                have = {(x["item_code"], x["batch"]) for x in self.stock}
                seed = {(x["item_code"], x["batch"]): x for x in _seed_batches()}
                for x in self.stock:   # receipt dates for FIFO, added in seed 3
                    if not x.get("in_date") and (x["item_code"], x["batch"]) in seed:
                        x["in_date"] = seed[(x["item_code"], x["batch"])]["in_date"]
                for x in _seed_batches():
                    if (x["item_code"], x["batch"]) not in have:
                        self._abs += 1
                        x["abs_entry"] = self._abs
                        self.stock.append(x)
                self._save()

    def _save(self):
        import json
        from ..models import KeyValue
        with self._sf() as db:
            row = db.get(KeyValue, self.KEY, with_for_update=True)
            if row is None:
                row = KeyValue(key=self.KEY, version=0)
                db.add(row)
            row.value = json.dumps(self._state())
            row.version = (row.version or 0) + 1
            db.commit()
            self._ver = row.version

    def post_changeset(self, ops):
        self.refresh()
        try:
            return super().post_changeset(ops)
        finally:
            self._save()

    def set_batch_fields(self, item_code, batch, fields):
        res = super().set_batch_fields(item_code, batch, fields)
        self._save()
        return res

    def reset(self):
        super().reset()
        if getattr(self, "_sf", None) and self._ver != -1:
            self._save()
