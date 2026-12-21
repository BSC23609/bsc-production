"""First-run data and the group's app catalogue (all editable later in Admin → Apps)."""
from sqlalchemy.orm import Session

from .config import get_settings
from .models import App, AppAccess, AuditLog, User
from .security import hash_password, new_app_secret

# The group's apps. Keys never change once people are linked to them (grants, "ID in that app"
# and the APPDB_<KEY> lookup setting all hang off the key). Each app starts as a plain link and is
# switched to "Single sign-on" in Admin → Apps once that app has its receiver and secret deployed.
CATALOGUE_VERSION = "catalogue_2026_12_21"  # + Production (production.bharatsteels.in)
# Old tiles removed for good (with their access lists) when this version is applied.
REMOVED_KEYS = ("visitor-gatepass", "digital-reports", "metfraa-costing")
CATALOGUE = [
    dict(key="bsc-portal", name="Tickets", company="BSC", icon="ticket", sort_order=10,
         description="BSC Portal: Tickets, Outpass, Expense, OT, Canteen",
         url="https://app.bharatsteels.in", identity_field="employee_code"),
    dict(key="qms", name="QMS", company="BSC", icon="shield", sort_order=20,
         description="Inspections, generator logs and plant checks",
         url="https://qms.bharatsteels.in", identity_field="employee_code"),
    dict(key="metfraa-portal", name="Metfraa Portal", company="METFRAA", icon="grid", sort_order=10,
         description="KPI, Site Visits, Expense, EHS, Gate Pass, Plant",
         url="https://app.metfraa.com", identity_field="employee_code"),
    dict(key="worktracker", name="Work Tracker", company="GROUP", icon="clipboard", sort_order=10,
         description="Task allocation, deadlines and reminders",
         url="https://tasks.bharatsteels.in", identity_field="email"),
    dict(key="ats", name="ATS", company="GROUP", icon="users", sort_order=20,
         description="Recruitment and job applications",
         url="https://ats.thebharatsteelgroup.com", identity_field="email"),
    dict(key="mis", name="MIS", company="BSC", icon="chart", sort_order=30,
         description="MIS reports and dashboards",
         url="https://mis.bharatsteels.in", identity_field="email"),
    dict(key="sales-trainer", name="Sales Trainer", company="GROUP", icon="chat", sort_order=40,
         description="Sales-call insights and training",
         url="https://trainer.bharatsteels.in", identity_field="employee_code",
         sso_path="/api/sso"),  # Sales AI Suite: Emp No login, receiver at /api/sso
    dict(key="sail-branding", name="SAIL Branding", company="BSC", icon="chart", sort_order=40,
         description="SAIL branding budget: lifting, activities and claims",
         url="https://sail.bharatsteels.in", identity_field="email", sso_path="/api/sso", launch_mode="sso"),
    dict(key="crm", name="Customer CRM", company="BSC", icon="users", sort_order=35,
         description="Customers live from SAP, ledger forms, feedback, follow-ups and leads",
         url="https://crm.bharatsteels.in", identity_field="email", sso_path="/api/sso", launch_mode="sso"),
    dict(key="docs", name="Document Register", company="BSC", icon="doc", sort_order=45,
         description="Company documents, insurance and licences, with valid-till alerts",
         url="https://docs.bharatsteels.in", identity_field="employee_code", sso_path="/api/sso", launch_mode="sso"),
    dict(key="production", name="Production", company="BSC", icon="grid", sort_order=25,
         description="CTL and shearing production: work orders, shop floor, posting to SAP",
         url="https://production.bharatsteels.in", identity_field="email"),  # receiver at /auth/sso
    dict(key="it-assets", name="IT Assets & Vault", company="GROUP", icon="lock", sort_order=50,
         description="Asset register and password vault",
         url="https://it-valute.vercel.app", identity_field="email"),
]

# Who gets a newly added app straight away.
FIRST_ACCESS = {"sail-branding": ("gourav@bharatsteels.in", "ai@bharatsteels.in"), "crm": ("ai@bharatsteels.in",),
                "docs": ("ai@bharatsteels.in", "gourav@bharatsteels.in", "baktha@bharatsteels.in", "jeeva@bharatsteels.in"),
                "production": ("ai@bharatsteels.in",)}


def apply_catalogue(db: Session) -> None:
    """Bring the app list in line with CATALOGUE, once per CATALOGUE_VERSION.

    Updates names/addresses of known apps, adds new ones and hides (never deletes) apps that are
    no longer listed. Leaves alone what admins set per app: sign-in mode, secret, 'open to everyone',
    and every person's access.
    """
    if db.query(AuditLog).filter(AuditLog.action == CATALOGUE_VERSION).first():
        return
    keys = set()
    for entry in CATALOGUE:
        entry = dict(entry)
        has_sso = entry.pop("sso", True)
        sso_path = entry.pop("sso_path", "/auth/sso")
        keys.add(entry["key"])
        app = db.query(App).filter(App.key == entry["key"]).first()
        sso_url = entry["url"].rstrip("/") + sso_path if has_sso else None
        launch_mode = entry.pop("launch_mode", "link")   # only used when the app is first added
        if app:
            for field, value in entry.items():
                setattr(app, field, value)
            app.sso_url = sso_url
            if not has_sso:
                app.launch_mode = "link"
            app.is_active = True
            if not app.sso_secret:
                app.sso_secret = new_app_secret()
        else:
            db.add(App(launch_mode=launch_mode, sso_url=sso_url, sso_secret=new_app_secret(), **entry))
    for app in db.query(App).filter(App.key.in_(REMOVED_KEYS)).all():
        db.delete(app)
    for app in db.query(App).filter(App.key.notin_(keys), App.key.notin_(REMOVED_KEYS)).all():
        app.is_active = False
    db.flush()
    # People given an app when it is added (not "open to everyone"); admins can change this in Admin → People.
    for key, emails in FIRST_ACCESS.items():
        app = db.query(App).filter(App.key == key).first()
        for email in emails:
            user = db.query(User).filter(User.email == email).first()
            if app and user and not db.query(AppAccess).filter_by(user_id=user.id, app_id=app.id).first():
                db.add(AppAccess(user_id=user.id, app_id=app.id, external_id=email))
    db.add(AuditLog(action=CATALOGUE_VERSION, note=f"{len(CATALOGUE)} apps"))


def bootstrap(db: Session) -> None:
    s = get_settings()
    if db.query(User).count() == 0 and s.bootstrap_email and s.bootstrap_password:
        db.add(User(
            email=s.bootstrap_email, name=s.bootstrap_name, company="GROUP",
            password_hash=hash_password(s.bootstrap_password),
            must_reset_password=True, is_superadmin=True,
        ))
        db.add(AuditLog(action="bootstrap_admin", email=s.bootstrap_email))
    apply_catalogue(db)
    db.commit()
