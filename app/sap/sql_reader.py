"""Read-only access to the SAP B1 company database (BSC_FINAL) over SQL.

Every query is a fixed, parameterised SELECT. The login used here should have
SELECT rights only. Nothing in this module writes to SAP.
"""
from __future__ import annotations

from contextlib import contextmanager

from ..calc import coil_order, price_per_ton

BATCH_COLS = """
    T0.ItemCode, I.ItemName, T0.DistNumber AS Batch, T0.AbsEntry, Q.WhsCode, Q.Quantity AS OnHand,
    T0.Quantity AS RecQty, T0.QuantOut, T0.Balance, T0.CostTotal,
    T0.U_CoilNo, T0.U_Mothercoil, T0.U_Grade, T0.U_Thick, T0.U_Width, T0.U_Length,
    T0.U_HeatNo, T0.U_TestCertifiedNO, T0.U_Pcs, T0.U_CustCode, T0.U_CustName, T0.InDate
"""
BATCH_FROM = """
    FROM OBTN T0
    JOIN OBTQ Q ON Q.ItemCode = T0.ItemCode AND Q.SysNumber = T0.SysNumber
    JOIN OITM I ON I.ItemCode = T0.ItemCode
"""


def _batch_row(r: dict) -> dict:
    on_hand_total = float(r.get("RecQty") or 0) - float(r.get("QuantOut") or 0)
    row = _batch_row_raw(r, on_hand_total)
    if not row["thick"] or not row["width"]:      # batch fields empty: take the size from the item name
        from ..calc import size_from_name
        t, w, l = size_from_name(row["item_name"])
        row["thick"] = row["thick"] or t
        row["width"] = row["width"] or w
        row["length"] = row["length"] or l
    return row


def _batch_row_raw(r: dict, on_hand_total: float) -> dict:
    return {
        "item_code": r["ItemCode"], "item_name": r.get("ItemName") or "",
        "batch": r["Batch"], "abs_entry": int(r["AbsEntry"]), "whs": r["WhsCode"],
        "on_hand": round(float(r.get("OnHand") or 0), 4),
        "price": price_per_ton(r.get("Balance"), on_hand_total, r.get("CostTotal"), r.get("RecQty")),
        "coil_no": r.get("U_CoilNo") or "", "mother_coil": r.get("U_Mothercoil") or "",
        "grade": r.get("U_Grade") or "", "thick": float(r.get("U_Thick") or 0),
        "width": float(r.get("U_Width") or 0), "length": float(r.get("U_Length") or 0),
        "heat_no": r.get("U_HeatNo") or "", "tc_no": r.get("U_TestCertifiedNO") or "",
        "pcs": float(r.get("U_Pcs") or 0),
        "cust_code": r.get("U_CustCode") or "", "cust_name": r.get("U_CustName") or "",
        "in_date": str(r.get("InDate") or "")[:10],
    }


class SqlReader:
    def __init__(self, s):
        self.s = s

    @contextmanager
    def _conn(self):
        import pymssql  # imported lazily so the app starts without SAP in mock mode
        conn = pymssql.connect(server=self.s.sql_server, port=self.s.sql_port, user=self.s.sql_user,
                               password=self.s.sql_password, database=self.s.sql_database,
                               login_timeout=10, timeout=60, as_dict=True, charset="UTF-8")
        try:
            cur = conn.cursor()
            cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
            yield cur
        finally:
            conn.close()

    def _all(self, sql, params=()):
        with self._conn() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    # ---- lookups -------------------------------------------------------
    def ping(self) -> str:
        return self._all("SELECT TOP 1 CompnyName FROM OADM")[0]["CompnyName"]

    def warehouses(self):
        rows = self._all("SELECT WhsCode, WhsName, BinActivat FROM OWHS WHERE Inactive = 'N' ORDER BY WhsCode")
        return [{"code": r["WhsCode"], "name": r["WhsName"], "bins": r["BinActivat"] == "Y"} for r in rows]

    def bins(self, whs):
        rows = self._all("SELECT AbsEntry, BinCode FROM OBIN WHERE WhsCode = %s AND Disabled = 'N' "
                         "AND SysBin = 'N' ORDER BY BinCode", (whs,))
        return [{"abs": int(r["AbsEntry"]), "code": r["BinCode"]} for r in rows]

    def items(self, q="", limit=50):
        like = f"%{q}%"
        rows = self._all(f"""SELECT TOP {int(limit)} ItemCode, ItemName, ItmsGrpCod, InvntryUom, ManBtchNum,
                U_Grade, U_Thick, U_Width, U_Length
            FROM OITM WHERE InvntItem = 'Y' AND frozenFor = 'N'
              AND (ItemCode LIKE %s OR ItemName LIKE %s) ORDER BY ItemCode""", (like, like))
        return [{"code": r["ItemCode"], "name": r["ItemName"], "group": r["ItmsGrpCod"],
                 "uom": r["InvntryUom"] or "", "batch": r["ManBtchNum"] == "Y",
                 "grade": r.get("U_Grade") or "", "thick": float(r.get("U_Thick") or 0),
                 "width": float(r.get("U_Width") or 0), "length": float(r.get("U_Length") or 0)}
                for r in rows]

    def item(self, code):
        rows = self.items(code, 50)
        return next((r for r in rows if r["code"] == code), None)

    def batches(self, q="", whs="", item="", limit=100):
        sql = f"SELECT TOP {int(limit)} {BATCH_COLS} {BATCH_FROM} WHERE Q.Quantity > 0"
        params: list = []
        if whs:
            sql += " AND Q.WhsCode = %s"
            params.append(whs)
        if item:
            sql += " AND T0.ItemCode = %s"
            params.append(item)
        if q:
            like = f"%{q}%"
            sql += (" AND (T0.DistNumber LIKE %s OR T0.U_CoilNo LIKE %s OR T0.ItemCode LIKE %s"
                    " OR I.ItemName LIKE %s OR T0.U_Mothercoil LIKE %s)")
            params += [like] * 5
        sql += " ORDER BY T0.InDate ASC, Q.Quantity ASC, T0.AbsEntry ASC"   # oldest first (FIFO), then small to big
        return coil_order([_batch_row(r) for r in self._all(sql, tuple(params))])

    def grades(self) -> list[str]:
        """Every grade used on HR and structural items in SAP (item master and batches)."""
        hr = ("(B.ItmsGrpNam LIKE %s OR B.ItmsGrpNam LIKE %s OR I.ItemName LIKE %s OR I.ItemName LIKE %s"
              " OR I.ItemName LIKE %s)")
        pats = ["%HR%", "%STRUC%", "HR %", "% HR %", "%HRC%"]
        rows = self._all(f"""SELECT DISTINCT UPPER(LTRIM(RTRIM(X.G))) AS Grade FROM (
                SELECT I.U_Grade AS G FROM OITM I JOIN OITB B ON B.ItmsGrpCod = I.ItmsGrpCod WHERE {hr}
                UNION
                SELECT T.U_Grade FROM OBTN T JOIN OITM I ON I.ItemCode = T.ItemCode
                  JOIN OITB B ON B.ItmsGrpCod = I.ItmsGrpCod WHERE {hr}) X
            WHERE ISNULL(X.G, '') <> '' ORDER BY 1""", tuple(pats + pats))
        return [r["Grade"] for r in rows]

    def finished_stock(self, whs="", limit=5000):
        """Cut stock on hand (plates, sheets, blanks, flats): every batch that is not a coil, scrap or end cut."""
        sql = (f"SELECT TOP {int(limit)} {BATCH_COLS} {BATCH_FROM} WHERE Q.Quantity > 0"
               " AND I.ItemName NOT LIKE %s AND T0.ItemCode NOT IN (%s, %s)")
        params: list = ["%COIL%", self.s.scrap_item, self.s.endcut_item]
        if whs:
            sql += " AND Q.WhsCode = %s"
            params.append(whs)
        sql += " ORDER BY T0.U_Thick, T0.U_Width, T0.U_Length, T0.InDate"
        return [_batch_row(r) for r in self._all(sql, tuple(params))]

    def batch(self, item, batch, whs=""):
        sql = f"SELECT TOP 1 {BATCH_COLS} {BATCH_FROM} WHERE T0.ItemCode = %s AND T0.DistNumber = %s"
        params = [item, batch]
        if whs:
            sql += " AND Q.WhsCode = %s"
            params.append(whs)
        sql += " ORDER BY Q.Quantity DESC"
        rows = self._all(sql, tuple(params))
        return _batch_row(rows[0]) if rows else None

    def batch_bins(self, abs_entry, whs):
        rows = self._all("""SELECT B.BinAbs, N.BinCode, B.OnHandQty FROM OBBQ B
                JOIN OBIN N ON N.AbsEntry = B.BinAbs
                WHERE B.SnBMDAbs = %s AND B.WhsCode = %s AND B.OnHandQty > 0 ORDER BY N.BinCode""",
                         (int(abs_entry), whs))
        return [{"abs": int(r["BinAbs"]), "code": r["BinCode"], "qty": round(float(r["OnHandQty"]), 4)}
                for r in rows]

    def batch_names_like(self, prefix):
        rows = self._all("SELECT DistNumber FROM OBTN WHERE DistNumber LIKE %s", (prefix + "%",))
        return {r["DistNumber"] for r in rows}

    def so_lines(self, q="", limit=100):
        like = f"%{q}%"
        rows = self._all(f"""SELECT TOP {int(limit)} H.DocEntry, H.DocNum, H.DocDate, H.CardCode, H.CardName,
                L.LineNum, L.ItemCode, L.Dscription, L.Quantity, L.OpenQty, L.U_Pcs, L.U_VSPLENGT,
                L.U_VSPTHIK, L.U_VSPWIDT, L.U_ProdReq
            FROM ORDR H JOIN RDR1 L ON L.DocEntry = H.DocEntry
            WHERE L.LineStatus = 'O' AND H.CANCELED = 'N'
              AND (CAST(H.DocNum AS NVARCHAR(20)) LIKE %s OR H.CardName LIKE %s OR L.ItemCode LIKE %s
                   OR L.Dscription LIKE %s)
            ORDER BY H.DocEntry DESC, L.LineNum""", (like, like, like, like))
        return [{"entry": int(r["DocEntry"]), "num": int(r["DocNum"]), "date": str(r["DocDate"])[:10],
                 "card_code": r["CardCode"], "card_name": r["CardName"], "line": int(r["LineNum"]),
                 "item_code": r["ItemCode"], "item_name": r["Dscription"],
                 "qty": float(r["Quantity"] or 0), "open_qty": float(r["OpenQty"] or 0),
                 "pcs": float(r.get("U_Pcs") or 0), "length": float(r.get("U_VSPLENGT") or 0),
                 "thick": float(r.get("U_VSPTHIK") or 0), "width": float(r.get("U_VSPWIDT") or 0),
                 "prod_req": r.get("U_ProdReq") or ""} for r in rows]

    def open_orders(self, q="", date_from="", date_to="", limit=1000):
        """Open sales order lines with header details, newest first (Open SO screen)."""
        like = f"%{q}%"
        rows = self._all(f"""SELECT TOP {int(limit)} H.DocEntry, H.DocNum, H.DocDate, H.DocDueDate, H.CardCode,
                H.CardName, H.NumAtCard, H.ShipToCode, S.SlpName, L.LineNum, L.ItemCode, L.Dscription, L.Quantity,
                L.OpenQty, L.U_Pcs, L.U_VSPLENGT, L.U_VSPTHIK, L.U_VSPWIDT, L.U_ProdReq, L.WhsCode
            FROM ORDR H JOIN RDR1 L ON L.DocEntry = H.DocEntry
            LEFT JOIN OSLP S ON S.SlpCode = H.SlpCode
            WHERE L.LineStatus = 'O' AND H.CANCELED = 'N' AND L.OpenQty > 0
              AND H.DocDate >= %s AND H.DocDate <= %s
              AND (CAST(H.DocNum AS NVARCHAR(20)) LIKE %s OR H.CardName LIKE %s OR L.ItemCode LIKE %s
                   OR L.Dscription LIKE %s OR H.NumAtCard LIKE %s)
            ORDER BY H.DocDate DESC, H.DocEntry DESC, L.LineNum""",
                         (date_from or "2000-01-01", date_to or "2099-12-31", like, like, like, like, like))
        out = []
        for r in rows:
            qty, open_q, pcs = float(r["Quantity"] or 0), float(r["OpenQty"] or 0), float(r.get("U_Pcs") or 0)
            out.append({"entry": int(r["DocEntry"]), "num": int(r["DocNum"]), "date": str(r["DocDate"])[:10],
                        "due": str(r.get("DocDueDate") or "")[:10], "card_code": r["CardCode"],
                        "card_name": r["CardName"], "po": r.get("NumAtCard") or "", "ship_to": r.get("ShipToCode") or "",
                        "executive": r.get("SlpName") or "", "line": int(r["LineNum"]), "item_code": r["ItemCode"],
                        "item_name": r["Dscription"] or "", "qty": qty, "open_qty": open_q, "pcs": pcs,
                        "open_pcs": round(pcs * open_q / qty) if qty and pcs else 0,
                        "length": float(r.get("U_VSPLENGT") or 0), "thick": float(r.get("U_VSPTHIK") or 0),
                        "width": float(r.get("U_VSPWIDT") or 0), "prod_req": r.get("U_ProdReq") or "",
                        "whs": r.get("WhsCode") or ""})
        return out

    def partners(self, q="", card_type="", limit=50):
        like = f"%{q}%"
        sql = f"SELECT TOP {int(limit)} CardCode, CardName, CardType FROM OCRD WHERE (CardCode LIKE %s OR CardName LIKE %s)"
        params = [like, like]
        if card_type:
            sql += " AND CardType = %s"
            params.append(card_type)
        sql += " ORDER BY CardName"
        return [{"code": r["CardCode"], "name": r["CardName"], "type": r["CardType"]}
                for r in self._all(sql, tuple(params))]

    _DOC_TABLES = {"gi": "OIGE", "gr": "OIGN", "wtr": "OWTR", "wtq": "OWTQ"}

    def find_doc(self, kind, marker):
        """Find a document we posted, by the marker we put in Comments. Used to make retries safe."""
        table = self._DOC_TABLES[kind]
        rows = self._all(f"SELECT TOP 1 DocEntry, DocNum FROM {table} WHERE Comments LIKE %s ORDER BY DocEntry DESC",
                         ("%" + marker.replace("[", "[[]") + "%",))  # [ is a LIKE wildcard in T-SQL
        return (int(rows[0]["DocEntry"]), int(rows[0]["DocNum"])) if rows else None
