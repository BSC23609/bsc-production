import re
"""Push-to-production alerts: mail (Graph) and WhatsApp (WATI), with all network calls faked."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import notify
from app.main import app
from app.sap import set_sap
from app.sap.mock import MockSap
from tests.test_web import ok

SENT = []


def handler(req: httpx.Request):
    SENT.append(req)
    u = str(req.url)
    if "oauth2" in u:
        return httpx.Response(200, json={"access_token": "tok"})
    if "graph.microsoft.com" in u:
        return httpx.Response(202)
    if "sendTemplateMessage" in u:
        num = req.url.params.get("whatsappNumber")
        if num.endswith("0000000"):
            return httpx.Response(200, json={"result": True, "validWhatsAppNumber": False})
        return httpx.Response(200, json={"result": True, "validWhatsAppNumber": True})
    return httpx.Response(404)


@pytest.fixture()
def net(monkeypatch):
    SENT.clear()
    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler),
                                                                   **{k: v for k, v in kw.items() if k != "transport"}))
    monkeypatch.setattr(httpx, "post", lambda url, **kw: real_client(transport=httpx.MockTransport(handler))
                        .post(url, **{k: v for k, v in kw.items() if k != "timeout"}))
    for k, v in {"GRAPH_TENANT_ID": "t", "GRAPH_CLIENT_ID": "c", "GRAPH_CLIENT_SECRET": "s",
                 "MAIL_SENDER": "ai@bharatsteels.in", "WATI_API_URL": "https://live-server.wati.io/123",
                 "WATI_TOKEN": "abc", "APP_BASE_URL": "https://prod.bharatsteels.in"}.items():
        monkeypatch.setenv(k, v)


@pytest.fixture(scope="module")
def c():
    set_sap(MockSap())
    with TestClient(app) as client:
        client.post("/login", data={"username": "admin", "password": "admin123"})
        yield client


def test_parse():
    assert notify.parse_emails("a@bharatsteels.in, B@Bharatsteels.in\nbad\na@bharatsteels.in") == \
        ["a@bharatsteels.in", "b@bharatsteels.in"]
    assert notify.parse_phones("98765 43210\n+91 91234-56789\n123") == ["919876543210", "919123456789"]
    assert notify.wa_param("a\nb\t c      d") == "a  b   c    d"


def test_settings_page_and_push_alert(c, net):
    ok(c.get("/notifications"), "Who gets the alert", "Ready", "Microsoft 365", "bsc_prod_ready_link", "https://prod.bharatsteels.in/go/{{link}}")
    ok(c.post("/notifications", data={"emails": "prod@bharatsteels.in\nplanning@bharatsteels.in", "mail_on": "on",
                                      "phones": "9876543210\n9800000000", "wa_on": "on"}, follow_redirects=True),
       "2 email address(es), 2 WhatsApp number(s)")
    r = ok(c.post("/sales/push", data={"pick": ["28531:0"]}), "Mail: sent to 2", "WhatsApp: sent to 1, failed 1",
           "not a WhatsApp number")
    mail = [x for x in SENT if "sendMail" in str(x.url)][0]
    m = json.loads(mail.content)["message"]
    assert "SO 28531" in m["subject"] and "ASHOK LEYLAND LIMITED" in m["subject"] and "[DEMO]" in m["subject"]
    assert "https://prod.bharatsteels.in/wo/" in m["body"]["content"] and "JW-012344" in m["body"]["content"]
    assert {r["emailAddress"]["address"] for r in m["toRecipients"]} == {"prod@bharatsteels.in", "planning@bharatsteels.in"}
    wa = [x for x in SENT if "sendTemplateMessage" in str(x.url)][0]
    b = json.loads(wa.content)
    pv = {p["name"]: p["value"] for p in b["parameters"]}
    assert b["template_name"] == "bsc_prod_ready_link" and set(pv) == {"so_no", "customer", "sizes", "tons", "link"}
    assert re.fullmatch(r"w\d+", pv["link"])
    r2 = c.get(f"/go/{pv['link']}", follow_redirects=False)
    assert r2.headers["location"] == f"/wo/{pv['link'][1:]}"
    assert all("\n" not in p["value"] for p in b["parameters"])
    assert pv["customer"] == "ASHOK LEYLAND LIMITED" and pv["tons"] == "2.296"
    assert wa.headers["authorization"] == "Bearer abc"
    ok(c.get("/notifications"), "SO 28531", "Open SO")
    assert "Prepare" in r.text and "RFP-" in r.text


def test_link_for_several_items_and_login_return(c, net):
    SENT.clear()
    c.post("/sales/push", data={"pick": ["28522:0", "28522:1"]})
    b = json.loads([x for x in SENT if "sendTemplateMessage" in str(x.url)][0].content)
    link = {p["name"]: p["value"] for p in b["parameters"]}["link"]
    assert link == "s28522"
    r = ok(c.get("/ready?so=28522"), "SO 28522")
    assert "SO 28531" not in r.text
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as anon:   # someone opening the WhatsApp link who is not logged in
        r = anon.get("/go/s28522", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"
        r = anon.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False)
        assert r.headers["location"] == "/go/s28522"
        r = anon.get("/go/s28522", follow_redirects=False)
        assert r.headers["location"] == "/ready/so/28522"


def test_no_setup_never_blocks_push(c, monkeypatch):
    for k in ("GRAPH_TENANT_ID", "SMTP_HOST", "WATI_API_URL", "WATI_TOKEN", "MAIL_SENDER"):
        monkeypatch.delenv(k, raising=False)
    r = ok(c.post("/sales/push", data={"pick": ["28529:0"]}), "Prepare", "mail is not set up",
           "WhatsApp is not set up")
    assert "RFP-" in r.text


def test_test_button(c, net):
    r = c.post("/notifications/test", follow_redirects=True)
    ok(r, "Mail: sent to 2")
    assert any("WO-TEST" in json.loads(x.content)["message"]["body"]["content"] for x in SENT if "sendMail" in str(x.url))


def test_only_admin(c):
    from app.db import SessionLocal
    from app.models import User
    from app.security import hash_password
    s = SessionLocal()
    if not s.query(User).filter_by(username="pl1").first():
        s.add(User(username="pl1", name="Planner", password_hash=hash_password("planner123"), role="planner"))
        s.commit()
    s.close()
    with TestClient(app) as p:
        p.post("/login", data={"username": "pl1", "password": "planner123"})
        assert p.get("/notifications", follow_redirects=False).status_code in (302, 303, 403)
