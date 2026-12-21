"""Read-only check of everything the app needs from SAP. Posts nothing.

Run on the server:   python -m app.check_sap
"""
from __future__ import annotations

import sys
import traceback

from .config import settings


def main():
    if settings.mode != "live":
        print("config.ini [app] mode is not 'live'; set mode = live to check the real SAP.")
        return 1
    from .sap.service_layer import ServiceLayer
    from .sap.sql_reader import SqlReader
    r, fails = SqlReader(settings), 0

    def step(name, fn):
        nonlocal fails
        try:
            res = fn()
            print(f"  OK    {name}: {res}")
            return res
        except Exception as e:
            fails += 1
            print(f"  FAIL  {name}: {type(e).__name__}: {e}")
            traceback.print_exc(limit=1, file=sys.stdout)
            return None

    print(f"SAP SQL  {settings.sql_server} / {settings.sql_database} as {settings.sql_user}")
    step("company", r.ping)
    whs = step("active warehouses", lambda: len(r.warehouses()))
    step("bins in 11", lambda: len(r.bins("11")))
    step("items like PLATE", lambda: len(r.items("PLATE")))
    b = step("coil batches in 38", lambda: r.batches("", "38", limit=5))
    if b:
        x = b[0]
        print(f"        e.g. {x['batch']} {x['item_code']} {x['on_hand']} t @ {x['price']}/t coil {x['coil_no']} TC {x['tc_no']}")
        step("batch detail", lambda: bool(r.batch(x["item_code"], x["batch"], "38")))
        step("batch bins", lambda: r.batch_bins(x["abs_entry"], "38"))
        step("existing child batch names", lambda: len(r.batch_names_like(x["batch"])))
    step("open sales order lines", lambda: len(r.so_lines("")))
    step("customers", lambda: len(r.partners("", "C")))
    step("find doc by marker (expect None)", lambda: r.find_doc("gi", "[PRD-NOTHING-0]"))
    step("U_PROCESSTYPE valid values on OIGE", lambda: r._all(
        "SELECT FldValue, Descr FROM UFD1 U JOIN CUFD C ON C.TableID = U.TableID AND C.FieldID = U.FieldID "
        "WHERE C.TableID = 'OIGE' AND C.AliasID = 'PROCESSTYPE'") or "none (free text)")
    for item in (settings.endcut_item, settings.scrap_item, settings.defective_item):
        step(f"item {item} exists and is batch managed", lambda item=item: (r.item(item) or {}).get("batch"))
    step("offset account exists", lambda: r._all("SELECT AcctCode, AcctName FROM OACT WHERE AcctCode = %s",
                                                (settings.offset_account,)) or "NOT FOUND")

    print(f"\nService Layer {settings.sl_url} company {settings.sl_company_db} as {settings.sl_user}")
    sl = ServiceLayer(settings)
    step("login", lambda: sl.login() or "logged in")
    step("read access", sl.ping)

    print("\nRESULT:", "all checks passed" if not fails else f"{fails} check(s) failed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
