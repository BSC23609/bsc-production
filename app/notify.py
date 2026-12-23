"""Mail and WhatsApp alerts to the production team when sales orders are pushed to production.

Who gets them is set on the Notifications page (stored in the app database). How they are sent comes from
environment variables / config, so secrets never sit in the database:

  Mail (Microsoft 365 Graph, preferred):  GRAPH_TENANT_ID, GRAPH_CLIENT_ID, GRAPH_CLIENT_SECRET, MAIL_SENDER
  Mail (SMTP, fallback):                  SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD, MAIL_SENDER
  WhatsApp (WATI):                        WATI_API_URL, WATI_TOKEN, WATI_WO_TEMPLATE (default bsc_prod_ready_link)
  Links in the messages:                  APP_BASE_URL (else the address the user is on)
"""
from __future__ import annotations

import html
import json
import os
import re
import smtplib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from email.message import EmailMessage

from .config import settings

KEY, LOG_KEY = "notify", "notify_log"
DEFAULTS = {"emails": [], "phones": [], "mail_on": True, "wa_on": True}
TIMEOUT = 4


def env(name: str, default: str = "") -> str:
    from .config import integration
    return integration(name, default)


def mail_mode() -> str:
    if env("GRAPH_TENANT_ID") and env("GRAPH_CLIENT_ID") and env("GRAPH_CLIENT_SECRET") and env("MAIL_SENDER"):
        return "graph"
    if env("SMTP_HOST") and env("MAIL_SENDER"):
        return "smtp"
    return ""


def wa_ready() -> bool:
    return bool(env("WATI_API_URL") and env("WATI_TOKEN"))


def wa_template() -> str:
    return env("WATI_WO_TEMPLATE", "bsc_prod_ready_link")


# ----------------------------------------------------------------------------- settings (who gets it)
def load(db) -> dict:
    from .models import KeyValue
    row = db.get(KeyValue, KEY)
    out = dict(DEFAULTS)
    if row and row.value:
        try:
            out.update(json.loads(row.value))
        except ValueError:
            pass
    return out


def save(db, data: dict):
    from .models import KeyValue
    row = db.get(KeyValue, KEY)
    if row is None:
        row = KeyValue(key=KEY, value="")
        db.add(row)
    row.value = json.dumps({**DEFAULTS, **data})
    db.commit()


def parse_emails(text: str) -> list[str]:
    out = []
    for x in re.split(r"[\s,;]+", text or ""):
        x = x.strip().lower()
        if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", x) and x not in out:
            out.append(x)
    return out


def parse_phones(text: str) -> list[str]:
    """One number per line or comma; 10-digit Indian numbers get 91 in front."""
    out = []
    for x in re.split(r"[\n,;]+", text or ""):
        d = re.sub(r"\D", "", x)
        if len(d) == 10:
            d = "91" + d
        if 11 <= len(d) <= 13 and d not in out:
            out.append(d)
    return out


def log(db, entry: dict):
    from .models import KeyValue
    row = db.get(KeyValue, LOG_KEY)
    if row is None:
        row = KeyValue(key=LOG_KEY, value="[]")
        db.add(row)
    try:
        items = json.loads(row.value or "[]")
    except ValueError:
        items = []
    items.insert(0, entry)
    row.value = json.dumps(items[:50])
    db.commit()


def recent(db) -> list[dict]:
    from .models import KeyValue
    row = db.get(KeyValue, LOG_KEY)
    try:
        return json.loads(row.value) if row else []
    except ValueError:
        return []


# ----------------------------------------------------------------------------- senders
def _graph_token(client) -> str:
    r = client.post(f"https://login.microsoftonline.com/{env('GRAPH_TENANT_ID')}/oauth2/v2.0/token",
                    data={"grant_type": "client_credentials", "client_id": env("GRAPH_CLIENT_ID"),
                          "client_secret": env("GRAPH_CLIENT_SECRET"),
                          "scope": "https://graph.microsoft.com/.default"})
    r.raise_for_status()
    return r.json()["access_token"]


def send_mail(to: list[str], subject: str, body_html: str) -> tuple[bool, str]:
    mode = mail_mode()
    if not to:
        return False, "no email recipients"
    if not mode:
        return False, "mail is not set up (Graph or SMTP settings missing)"
    try:
        if mode == "graph":
            import httpx
            with httpx.Client(timeout=TIMEOUT) as c:
                tok = _graph_token(c)
                msg = {"message": {"subject": subject, "body": {"contentType": "HTML", "content": body_html},
                                   "toRecipients": [{"emailAddress": {"address": a}} for a in to]},
                       "saveToSentItems": False}
                r = c.post(f"https://graph.microsoft.com/v1.0/users/{env('MAIL_SENDER')}/sendMail", json=msg,
                           headers={"Authorization": f"Bearer {tok}"})
                if r.status_code >= 300:
                    return False, f"Graph {r.status_code}: {r.text[:200]}"
            return True, f"sent to {len(to)}"
        m = EmailMessage()
        m["Subject"], m["From"], m["To"] = subject, env("MAIL_SENDER"), ", ".join(to)
        m.set_content(re.sub(r"<[^>]+>", " ", body_html))
        m.add_alternative(body_html, subtype="html")
        with smtplib.SMTP(env("SMTP_HOST"), int(env("SMTP_PORT", "587")), timeout=TIMEOUT) as s:
            s.starttls()
            if env("SMTP_USER"):
                s.login(env("SMTP_USER"), env("SMTP_PASSWORD"))
            s.send_message(m)
        return True, f"sent to {len(to)}"
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:200]}"


def wa_param(v) -> str:
    """WATI refuses a variable with a new line, a tab or more than 4 spaces in a row."""
    s = re.sub(r"[\r\n\t]+", "  ", str(v or "-")).strip() or "-"
    return re.sub(r" {5,}", "    ", s)[:300]


def send_whatsapp(phones: list[str], params: dict) -> tuple[bool, str]:
    if not phones:
        return False, "no WhatsApp numbers"
    if not wa_ready():
        return False, "WhatsApp is not set up (WATI settings missing)"
    import httpx
    base = env("WATI_API_URL").rstrip("/")
    body = {"template_name": wa_template(), "broadcast_name": f"prod_{datetime.now():%Y%m%d%H%M}",
            "parameters": [{"name": k, "value": wa_param(v)} for k, v in params.items()]}
    ok, bad = 0, []

    def one(ph):
        try:
            r = httpx.post(f"{base}/api/v1/sendTemplateMessage", params={"whatsappNumber": ph}, json=body,
                           headers={"Authorization": env("WATI_TOKEN") if env("WATI_TOKEN").lower().startswith("bearer")
                                    else f"Bearer {env('WATI_TOKEN')}"}, timeout=TIMEOUT)
            j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            if r.status_code >= 300 or j.get("result") is False:
                return ph, f"{j.get('info') or r.status_code}"
            if j.get("validWhatsAppNumber") is False:
                return ph, "not a WhatsApp number"
            return ph, ""
        except Exception as e:
            return ph, f"{type(e).__name__}"
    with ThreadPoolExecutor(max_workers=6) as ex:
        for ph, err in ex.map(one, phones):
            if err:
                bad.append(f"{ph}: {err}")
            else:
                ok += 1
    if bad:
        return ok > 0, f"sent to {ok}, failed {len(bad)} ({'; '.join(bad)[:250]})"
    return True, f"sent to {ok}"


# ----------------------------------------------------------------------------- the push alert
def _wo_rows(drafts):
    for d in drafts:
        w, g = d["wo"], d["group"]
        yield w, g


def build_message(so: dict, drafts: list[dict], base_url: str, who: str) -> tuple[str, str, list]:
    demo = settings.mode != "live"
    tons = round(sum(o.planned_qty for d in drafts for o in d["wo"].outputs), 3)
    wo_nos = ", ".join(d["wo"].doc_no for d in drafts)
    subject = f"{'[DEMO] ' if demo else ''}Ready for production: {so['so_ref']} - {so['bill_to']} - {tons:.3f} t"
    rows = []
    for w, g in _wo_rows(drafts):
        coil = f"{w.input_batch} ({g['coil']['on_hand']:.3f} t)" if g.get("coil") else "<b style='color:#b91c1c'>No coil in stock</b>"
        for o in w.outputs:
            size = f"{o.thick:g} x {o.width:g}" + (f" x {o.length:g}" if o.length else "")
            rows.append(f"<tr><td><a href='{base_url}/wo/{w.id}'>{w.doc_no}</a></td><td>{html.escape(coil) if g.get('coil') else coil}</td>"
                        f"<td>{html.escape(o.item_name or o.item_code)}</td><td>{size}</td>"
                        f"<td style='text-align:right'>{int(o.planned_pcs or 0)}</td>"
                        f"<td style='text-align:right'>{o.planned_qty:.3f}</td></tr>")
    td = "padding:6px 8px;border:1px solid #d5dde8"
    body = f"""<div style="font-family:Arial,sans-serif;font-size:14px;color:#1e1d1d">
<p>A sales order has been sent to production by {html.escape(who)}. It is waiting in <b>Ready for production</b>.</p>
<table style="border-collapse:collapse;margin-bottom:12px">
<tr><td style="{td}"><b>Sales order</b></td><td style="{td}">{html.escape(so['so_ref'])} ({html.escape(so.get('so_date') or '')})</td></tr>
<tr><td style="{td}"><b>Customer</b></td><td style="{td}">{html.escape(so['bill_to'])}</td></tr>
<tr><td style="{td}"><b>PO</b></td><td style="{td}">{html.escape(so.get('po_no') or '-')}</td></tr>
<tr><td style="{td}"><b>Ship to</b></td><td style="{td}">{html.escape(so.get('ship_to') or '-')}</td></tr>
<tr><td style="{td}"><b>Executive</b></td><td style="{td}">{html.escape(so.get('executive') or '-')}</td></tr>
<tr><td style="{td}"><b>Total</b></td><td style="{td}">{tons:.3f} t in {len(drafts)} work order(s)</td></tr>
</table>
<table style="border-collapse:collapse;font-size:13px">
<tr style="background:#061a40;color:#fff"><th style="{td}">Ready no.</th><th style="{td}">Coil</th><th style="{td}">Item</th>
<th style="{td}">Size (mm)</th><th style="{td}">Pcs</th><th style="{td}">Tons</th></tr>
{''.join(r.replace('<td>', f'<td style="{td}">').replace("<td style='text-align:right'>", f'<td style="{td};text-align:right">') for r in rows)}
</table>
<p>Prepare them in <a href="{base_url}/ready">BSC Production, Ready for production</a>: check the coil, pick the
process and press Generate program to make the work orders.</p>
{'<p style="color:#b45309">Demo mode: sample data, nothing was posted to SAP.</p>' if demo else ''}
</div>"""
    sizes = "; ".join(sorted({f"{o.thick:g}x{o.width:g}" + (f"x{o.length:g}" if o.length else "") + f" {int(o.planned_pcs or 0)}pcs"
                              for d in drafts for o in d["wo"].outputs}))
    wa = {"so_no": f"{so['so_ref']} ({wo_nos})", "customer": so["bill_to"], "sizes": sizes[:250],
          "tons": f"{tons:.3f}", "link": link_code(so, drafts)}
    return subject, body, wa


def link_code(so: dict, drafts: list[dict]) -> str:
    """End of the WhatsApp button link https://<app>/go/<code> (WhatsApp lets only the end of a button link change).
    One item: w<id> opens it (same page after Generate program, it becomes the work order).
    Several: s<SO no.> opens Ready for production for that SO."""
    if len(drafts) == 1 and drafts[0]["wo"].id:
        return f"w{drafts[0]['wo'].id}"
    num = getattr(drafts[0]["wo"], "so_num", None) or "".join(ch for ch in str(so.get("so_ref", "")) if ch.isdigit())
    return f"s{num}" if num else "ready"


def go_target(code: str) -> str:
    if code[:1] == "w" and code[1:].isdigit():
        return f"/wo/{code[1:]}"
    if code[:1] == "s" and code[1:].isdigit():
        return f"/ready/so/{code[1:]}"
    return "/ready"


def base_url_of(request) -> str:
    if env("APP_BASE_URL"):
        return env("APP_BASE_URL").rstrip("/")
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}"


def notify_push(db, so: dict, drafts: list[dict], base_url: str, who: str, source: str) -> dict:
    """Send the alert for one sales order. Never raises: returns what happened, which is also logged."""
    if not drafts:
        return {}
    cfg = load(db)
    subject, body, wa = build_message(so, drafts, base_url, who)
    jobs = {}
    with ThreadPoolExecutor(max_workers=2) as ex:
        if cfg.get("mail_on") and cfg.get("emails"):
            jobs["mail"] = ex.submit(send_mail, cfg["emails"], subject, body)
        if cfg.get("wa_on") and cfg.get("phones"):
            jobs["whatsapp"] = ex.submit(send_whatsapp, cfg["phones"], wa)
        res = {k: f.result() for k, f in jobs.items()}
    out = {k: {"ok": v[0], "msg": v[1]} for k, v in res.items()}
    if not jobs:
        out["none"] = {"ok": False, "msg": "no recipients set on the Notifications page"}
    log(db, {"at": datetime.now().strftime("%d-%m-%Y %H:%M"), "so": so["so_ref"], "who": who, "source": source,
             "wos": [d["wo"].doc_no for d in drafts], **{k: v for k, v in out.items()}})
    return out
