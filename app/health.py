"""Connection checklist shown on the System page. Read-only: nothing here writes to SAP."""
from __future__ import annotations

from sqlalchemy import text

from .config import posting_status, settings


def _try(fn):
    try:
        return True, fn()
    except Exception as e:  # report every failure as text
        return False, f"{type(e).__name__}: {e}"


def run_checks(engine, sap) -> list[dict]:
    """Each step: name, state (ok | fail | off | warn), detail, and what to do next."""
    out = []

    def add(name, state, detail, todo=""):
        out.append({"name": name, "state": state, "detail": str(detail)[:400], "todo": todo})

    def _db():
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
        return settings.appdb_url.split("@")[-1]
    ok, d = _try(_db)
    add("App database", "ok" if ok else "fail", d, "" if ok else "Check [appdb] url and that the prodapp_owner login exists.")

    if settings.mode != "live":
        add("SAP", "off", "Demo mode: sample data, nothing goes to SAP.", "Set [app] mode = live to use the real SAP.")
    else:
        reader = getattr(sap, "reader", sap)
        ok, d = _try(reader.ping)
        add("SAP read login (SQL)", "ok" if ok else "fail",
            f"{settings.sql_server}/{settings.sql_database} as {settings.sql_user}: {d}",
            "" if ok else "Run setup_database.sql once to create the read-only prodapp_reader login, then set it in [sap_sql].")
        if settings.sql_user.lower() == "sa":
            add("Read login is not 'sa'", "warn", "The app is using the SQL administrator login.",
                "Create prodapp_reader with setup_database.sql and use it here. Never run the app as sa.")
        if ok:
            ok2, d2 = _try(lambda: f"{len(reader.warehouses())} warehouses, "
                                   f"{len(reader.batches('', '38', '', 5))} coil batches readable in 38")
            add("SAP tables readable", "ok" if ok2 else "fail", d2,
                "" if ok2 else "Grant SELECT on the SAP database to prodapp_reader (setup_database.sql).")
        pst = posting_status(settings)
        if not settings.sl_enabled:
            add("SAP Service Layer (posting)", "off", pst[1],
                "Waiting on the SAP side: Service Layer installed and reachable from this server, plus a PRODAPP SAP user. "
                "Then set [service_layer] enabled = yes.")
        else:
            writer = getattr(sap, "writer", None)
            ok3, d3 = _try(writer.ping) if writer else (False, "no Service Layer client")
            add("SAP Service Layer (posting)", "ok" if ok3 else "fail", f"{settings.sl_url}: {d3}",
                "" if ok3 else "Check the Service Layer url, the PRODAPP user and password, and the company database name.")
    add("Group portal sign-in", "ok" if settings.sso_secret else "off",
        f"App key '{settings.sso_app_key}', hub {settings.sso_hub_url}" if settings.sso_secret else "Not set up.",
        "" if settings.sso_secret else "Register 'production' in the group hub and put the same secret in [sso] secret.")
    add("Secure cookies", "ok" if settings.secure_cookies else "warn",
        "On" if settings.secure_cookies else "Off (fine on the office network only)",
        "" if settings.secure_cookies else "Turn [app] secure_cookies = yes once users open the app through the https tunnel.")
    return out
