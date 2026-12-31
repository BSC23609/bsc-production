"""Settings, read from config.ini (path in PRODAPP_CONFIG, else config.ini next to the app)."""
from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


@dataclass
class Settings:
    # [app]
    mode: str = "mock"                 # mock | live
    secret_key: str = "change-me"
    plant: str = "CHENNAI"
    density: float = 7.9               # steel density used in the weight formula
    offset_account: str = "10040039"   # same offset account SMS uses on GI/GR
    endcut_item: str = "ENDCUT"        # item for end cuts / balance of a fully used coil
    scrap_item: str = "OTH000000000218"
    defective_item: str = "ENDCUT"
    default_output_whs: str = "11"
    output_follows_input: bool = True  # output goes into the same warehouse as the input coil (all production types)
    coil_whs: str = "38"               # where our own coils are
    min_coil_qty: float = 1.0          # batches below this (0.149 t ...) are scrap: never offered as a coil
    customer_coil_whs: str = "WHEELS INDIA:45"   # customer name part : warehouse of that customer's own coils (; between)
    job_work_whs: str = "54,45,53,58"  # Job Work: customers' coils are only in these warehouses (54 JobWork General first)
    job_customer_whs: str = "ASHOK LEYLAND:53"   # Job Work only: customer name part : its job-work warehouse
    subcon_whs: str = "52"             # Subcontracting: coil warehouses for subcontractors (52 Chennai - Subcontract)
    vendor_coil_whs: str = ""          # vendor name part : warehouse of the coils for that subcontractor (; between)
    attachments_dir: str = str(BASE_DIR / "data" / "attachments")
    weight_warn_pct: float = 5.0       # warn when entered weight differs from formula by more than this
    secure_cookies: bool = False       # set yes when users reach the app over HTTPS (Cloudflare tunnel)
    port: int = 8077
    max_memory_mb: float = 400         # watchdog: restart (when idle) above this
    daily_restart: str = "03:00"       # watchdog: quiet restart each night; blank = never
    # [udf] which optional SAP header fields to fill (only turn on after the SAP check confirms they accept our values)
    udf_process_type: bool = False     # OIGE/OIGN U_PROCESSTYPE (10 chars)
    udf_customer: bool = True          # OIGE/OIGN U_CustCode / U_CustName on job work and make-to-order
    udf_jobwork_flag: bool = True      # OIGE/OIGN U_VSPWRKFLG = Y on job work
    # [appdb]
    appdb_url: str = f"sqlite:///{BASE_DIR / 'data' / 'prodapp.db'}"
    # [sap_sql]
    sql_server: str = ""
    sql_port: int = 1433
    sql_database: str = "BSC_FINAL"
    sql_user: str = ""
    sql_password: str = ""
    # [service_layer]
    sl_url: str = ""                   # e.g. https://10.10.250.13:50000/b1s/v1
    sl_company_db: str = "BSC_FINAL"
    sl_user: str = ""
    sl_password: str = ""
    sl_verify_ssl: bool = False
    sl_series_gi: int = 0              # 0 = SAP default series
    sl_series_gr: int = 0
    sl_series_wtr: int = 0
    sl_series_wtq: int = 0
    sl_enabled: bool = False           # no = read live SAP data but never post (until the Service Layer is ready)
    # [sso] single sign-on from the group portal (app.thebharatsteelgroup.com)
    sso_secret: str = ""               # the secret shown in the hub: Admin -> Apps -> Production -> Show the secret
    sso_app_key: str = "production"
    sso_hub_url: str = "https://app.thebharatsteelgroup.com"
    sso_auto_create: bool = True       # first visit from the hub creates the account
    sso_default_role: str = "viewer"   # role given to an auto-created account until an admin changes it
    # hosting
    on_vercel: bool = False            # set automatically on Vercel
    admin_password: str = ""           # first admin password (required on Vercel; locally admin123)
    mock_persist: bool = False         # keep demo SAP stock in the app database (Vercel: instances share it)
    extra: dict = field(default_factory=dict)


def posting_status(s) -> tuple[bool, str]:
    """(can post to SAP?, reason if not)."""
    if s.mode != "live":
        return True, ""
    if not s.sl_enabled:
        return False, "Posting to SAP is switched off until the SAP Service Layer is ready. You can save drafts."
    if not s.sl_url:
        return False, "The SAP Service Layer address is not set in config.ini."
    return True, ""


def _get(cp, section, key, default, cast=str):
    if not cp.has_section(section) or not cp.has_option(section, key):
        return default
    raw = cp.get(section, key).strip()
    if raw == "":
        return default
    if cast is bool:
        return raw.lower() in ("1", "true", "yes", "y", "on")
    return cast(raw)


def load_settings(path: str | None = None) -> Settings:
    path = path or os.environ.get("PRODAPP_CONFIG") or str(BASE_DIR / "config.ini")
    cp = configparser.ConfigParser(interpolation=None)
    if Path(path).exists():
        cp.read(path, encoding="utf-8-sig")
    s = Settings()
    s.mode = _get(cp, "app", "mode", s.mode).lower()
    s.secret_key = _get(cp, "app", "secret_key", s.secret_key)
    s.plant = _get(cp, "app", "plant", s.plant)
    s.density = _get(cp, "app", "density", s.density, float)
    s.offset_account = _get(cp, "app", "offset_account", s.offset_account)
    s.endcut_item = _get(cp, "app", "endcut_item", s.endcut_item)
    s.scrap_item = _get(cp, "app", "scrap_item", s.scrap_item)
    s.defective_item = _get(cp, "app", "defective_item", s.defective_item)
    s.default_output_whs = _get(cp, "app", "default_output_whs", s.default_output_whs)
    s.output_follows_input = _get(cp, "app", "output_follows_input", "yes" if s.output_follows_input else "no"
                                  ).strip().lower() in ("1", "yes", "true", "on")
    s.attachments_dir = _get(cp, "app", "attachments_dir", s.attachments_dir)
    s.coil_whs = _get(cp, "app", "coil_whs", s.coil_whs)
    s.min_coil_qty = _get(cp, "app", "min_coil_qty", s.min_coil_qty, float)
    s.customer_coil_whs = _get(cp, "app", "customer_coil_whs", s.customer_coil_whs)
    s.job_work_whs = _get(cp, "app", "job_work_whs", s.job_work_whs)
    s.job_customer_whs = _get(cp, "app", "job_customer_whs", s.job_customer_whs)
    s.subcon_whs = _get(cp, "app", "subcon_whs", s.subcon_whs)
    s.vendor_coil_whs = _get(cp, "app", "vendor_coil_whs", s.vendor_coil_whs)
    s.weight_warn_pct = _get(cp, "app", "weight_warn_pct", s.weight_warn_pct, float)
    s.secure_cookies = _get(cp, "app", "secure_cookies", s.secure_cookies, bool)
    s.port = _get(cp, "app", "port", s.port, int)
    s.max_memory_mb = _get(cp, "app", "max_memory_mb", s.max_memory_mb, float)
    s.daily_restart = _get(cp, "app", "daily_restart", s.daily_restart).strip()
    s.udf_process_type = _get(cp, "udf", "process_type", s.udf_process_type, bool)
    s.udf_customer = _get(cp, "udf", "customer", s.udf_customer, bool)
    s.udf_jobwork_flag = _get(cp, "udf", "jobwork_flag", s.udf_jobwork_flag, bool)
    s.appdb_url = _get(cp, "appdb", "url", s.appdb_url)
    # password kept on its own line so symbols like # @ : / need no escaping in the url
    _pw = _get(cp, "appdb", "password", "")
    if _pw and ":PASSWORD@" in s.appdb_url:
        from urllib.parse import quote_plus
        s.appdb_url = s.appdb_url.replace(":PASSWORD@", ":" + quote_plus(_pw) + "@", 1)
    s.sql_server = _get(cp, "sap_sql", "server", s.sql_server)
    s.sql_port = _get(cp, "sap_sql", "port", s.sql_port, int)
    s.sql_database = _get(cp, "sap_sql", "database", s.sql_database)
    s.sql_user = _get(cp, "sap_sql", "user", s.sql_user)
    s.sql_password = _get(cp, "sap_sql", "password", s.sql_password)
    s.sl_url = _get(cp, "service_layer", "url", s.sl_url).rstrip("/")
    s.sl_company_db = _get(cp, "service_layer", "company_db", s.sl_company_db)
    s.sl_user = _get(cp, "service_layer", "user", s.sl_user)
    s.sl_password = _get(cp, "service_layer", "password", s.sl_password)
    s.sl_verify_ssl = _get(cp, "service_layer", "verify_ssl", s.sl_verify_ssl, bool)
    s.sl_series_gi = _get(cp, "service_layer", "series_goods_issue", s.sl_series_gi, int)
    s.sl_series_gr = _get(cp, "service_layer", "series_goods_receipt", s.sl_series_gr, int)
    s.sl_series_wtr = _get(cp, "service_layer", "series_stock_transfer", s.sl_series_wtr, int)
    s.sl_series_wtq = _get(cp, "service_layer", "series_transfer_request", s.sl_series_wtq, int)
    s.sl_enabled = _get(cp, "service_layer", "enabled", s.sl_enabled, bool)
    s.sso_secret = _get(cp, "sso", "secret", s.sso_secret)
    s.sso_app_key = _get(cp, "sso", "app_key", s.sso_app_key)
    s.sso_hub_url = _get(cp, "sso", "hub_url", s.sso_hub_url).rstrip("/")
    s.sso_auto_create = _get(cp, "sso", "auto_create", s.sso_auto_create, bool)
    s.sso_default_role = _get(cp, "sso", "default_role", s.sso_default_role)
    _apply_env(s)
    return s


# Environment variables win over config.ini. This is how the app is configured on Vercel.
ENV_MAP = {
    "PRODAPP_MODE": ("mode", str), "SECRET_KEY": ("secret_key", str), "PLANT": ("plant", str),
    "DATABASE_URL": ("appdb_url", str), "SSO_SECRET": ("sso_secret", str), "SSO_APP_KEY": ("sso_app_key", str),
    "SSO_HUB_URL": ("sso_hub_url", str), "SSO_AUTO_CREATE": ("sso_auto_create", bool),
    "SSO_DEFAULT_ROLE": ("sso_default_role", str), "ADMIN_PASSWORD": ("admin_password", str),
    "SECURE_COOKIES": ("secure_cookies", bool), "MOCK_PERSIST": ("mock_persist", bool),
    "ATTACHMENTS_DIR": ("attachments_dir", str), "SL_ENABLED": ("sl_enabled", bool),
}


def pg_url(url: str) -> str:
    """Neon gives postgresql://...; SQLAlchemy needs the psycopg (v3) driver named."""
    for pre in ("postgres://", "postgresql://"):
        if url.startswith(pre):
            return "postgresql+psycopg://" + url[len(pre):]
    return url


def _apply_env(s: Settings):
    for env, (attr, cast) in ENV_MAP.items():
        raw = os.environ.get(env, "").strip()
        if raw == "":
            continue
        setattr(s, attr, raw.lower() in ("1", "true", "yes", "y", "on") if cast is bool else raw)
    s.mode = s.mode.lower()
    s.appdb_url = pg_url(s.appdb_url)
    s.sso_hub_url = s.sso_hub_url.rstrip("/")
    if os.environ.get("VERCEL"):
        s.on_vercel = True
        s.secure_cookies = True
        if not os.environ.get("MOCK_PERSIST"):
            s.mock_persist = True
        if not os.environ.get("ATTACHMENTS_DIR"):
            s.attachments_dir = "/tmp/attachments"   # the only writable place on Vercel; files do not last


settings = load_settings()


_INTEG: dict | None = None


def integration(name: str, default: str = "") -> str:
    """Optional integration keys (WATI, mail, Claude OCR, APP_BASE_URL).
    Environment variable first (Vercel), else config.ini [integrations] (SAP server install)."""
    global _INTEG
    v = os.environ.get(name, "").strip()
    if v:
        return v
    if _INTEG is None:
        cp = configparser.ConfigParser()
        cp.read(os.environ.get("PRODAPP_CONFIG") or str(BASE_DIR / "config.ini"), encoding="utf-8-sig")
        _INTEG = {k.upper(): val.strip() for k, val in cp.items("integrations")} if cp.has_section("integrations") else {}
    return _INTEG.get(name.upper(), "") or default


def _mapped(mapping: str, card_name: str | None) -> str:
    name = (card_name or "").upper()
    for part in (mapping or "").split(";"):
        if ":" in part:
            key, whs = part.rsplit(":", 1)
            if key.strip() and key.strip().upper() in name:
                return whs.strip()
    return ""


def _codes(csv: str) -> list[str]:
    return [x.strip() for x in (csv or "").replace(";", ",").split(",") if x.strip()]


def coil_whs_for(card_name: str | None) -> tuple[str, bool]:
    """Warehouse to take coils from for this customer, and whether it is the customer's own (only that one).
    e.g. Wheels India orders use only the Wheels India coils in warehouse 45."""
    from . import config as _c
    st = _c.settings
    w = _mapped(st.customer_coil_whs, card_name)
    return (w, True) if w else (st.coil_whs or "38", False)


def coil_scope(wo_type: str | None, card_name: str | None) -> dict:
    """Which coil warehouses a work order may use.
    Job Work: the customer's own warehouse if known (Wheels India 45), else the job-work warehouses (45, 53, 58).
    Subcontracting: the vendor's warehouse if known, else the subcontracting warehouses.
    Make to Order / Stock: our coils (38); a mapped customer (Wheels India) still gets only its own."""
    from . import config as _c
    st = _c.settings
    t = (wo_type or "").upper()
    if t == "JOB":
        w = _mapped(st.customer_coil_whs, card_name) or _mapped(st.job_customer_whs, card_name)
        lst = [w] if w else _codes(st.job_work_whs)
        return {"list": lst, "default": lst[0] if lst else (st.coil_whs or "38"), "lock": bool(lst),
                "note": (f"Job work: this customer's coils only (warehouse {w})" if w
                         else f"Job work: customer coils only (warehouse {', '.join(lst)})")}
    if t == "SUB":
        w = _mapped(st.vendor_coil_whs, card_name)
        lst = [w] if w else _codes(st.subcon_whs)
        return {"list": lst, "default": lst[0] if lst else (st.coil_whs or "38"), "lock": bool(lst),
                "note": (f"Subcontracting: this vendor's coils only (warehouse {w})" if w
                         else f"Subcontracting: coils only from warehouse {', '.join(lst)}" if lst
                         else "Subcontracting warehouses not set yet in config.ini (subcon_whs)")}
    w, own = coil_whs_for(card_name)
    return {"list": [w] if own else [], "default": w, "lock": own,
            "note": f"Customer's own coils only (warehouse {w})" if own else ""}
