"""Admin: who gets the 'pushed to production' mail / WhatsApp, channel status, test send, recent alerts."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from .. import notify
from ..db import get_db
from ..security import need
from ..web import back, flash, render

router = APIRouter(prefix="/notifications")

TEMPLATE_BODY = ("Sales order {{so_no}} is ready for production.\n\n"
                 "Customer: {{customer}}\nSizes: {{sizes}}\nTotal: {{tons}} t\n\n"
                 "Please check the coil, pick the process and press Generate program.\n- BSC Production")
TEMPLATE_BUTTON = ("Visit Website", "Open in BSC Production", "https://prod.bharatsteels.in/go/{{link}}")
TEMPLATE_SAMPLES = [("so_no", "SO 28531 (RFP-2627-00001)"), ("customer", "ASHOK LEYLAND LIMITED"),
                    ("sizes", "7.8x1250x2500 12pcs"), ("tons", "2.296"), ("link", "w1")]


@router.get("")
def page(request: Request, user=Depends(need("users")), db: Session = Depends(get_db)):
    return render(request, "notifications.html", user, cfg=notify.load(db), mail_mode=notify.mail_mode(),
                  wa_ready=notify.wa_ready(), template=notify.wa_template(), body=TEMPLATE_BODY, button=TEMPLATE_BUTTON, samples=TEMPLATE_SAMPLES,
                  log=notify.recent(db), sender=notify.env("MAIL_SENDER"))


@router.post("")
async def save(request: Request, user=Depends(need("users")), db: Session = Depends(get_db)):
    f = await request.form()
    emails, phones = notify.parse_emails(f.get("emails", "")), notify.parse_phones(f.get("phones", ""))
    notify.save(db, {"emails": emails, "phones": phones, "mail_on": f.get("mail_on") == "on",
                     "wa_on": f.get("wa_on") == "on"})
    flash(request, f"Saved: {len(emails)} email address(es), {len(phones)} WhatsApp number(s).")
    return back("/notifications")


@router.post("/test")
def test(request: Request, user=Depends(need("users")), db: Session = Depends(get_db)):
    """Send a sample alert to everyone on the list, so the setup can be checked end to end."""
    from types import SimpleNamespace as NS
    out = NS(item_name="HR PLATE 10X1250X2500XE250 (TEST)", item_code="TEST", thick=10, width=1250, length=2500,
             planned_pcs=5, planned_qty=1.234)
    wo = NS(id=0, doc_no="WO-TEST", input_batch="TEST-COIL", outputs=[out])
    so = {"so_ref": "SO TEST", "so_date": "", "bill_to": "TEST CUSTOMER", "po_no": "TEST", "ship_to": "",
          "executive": user.name}
    res = notify.notify_push(db, so, [{"wo": wo, "group": {"coil": {"on_hand": 9.999}}}], notify.base_url_of(request),
                             user.name, "Test")
    for ch, n in res.items():
        flash(request, f"{ch.title()}: {n['msg']}", "ok" if n["ok"] else "err")
    return back("/notifications")
