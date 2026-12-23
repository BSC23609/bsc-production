# BSC Production app

Production entry for Bharat Steel Chennai: masters, BOM, work orders, material indent and issue,
WIP completion, quality inspection and weight adjustment. Production happens here, not in SAP; the app
reads stock and batches from SAP and posts the stock transactions back to SAP.

## How it talks to SAP

| Direction | How | What |
| --- | --- | --- |
| Read | SQL, read-only login on BSC_FINAL | items, batches + coil/TC fields, bins, stock, batch price, sales orders, customers |
| Write | SAP Service Layer only (never SQL) | Goods Issue, Goods Receipt, Stock Transfer, Inventory Transfer Request, batch fields |

Rules built in:
- Every output (plate, sheet, defective, scrap, end cut) is received at the input batch's price per ton. GI price = GR price.
- Goods Issue qty = total of all output lines, so GI value = GR value.
- A WIP's Goods Issue and Goods Receipt post in **one** Service Layer `$batch` changeset: both or neither.
- Every SAP document carries a marker like `[PRD-WIP-12]` in Comments. A retry looks for it in SAP first, so a
  timeout can never post twice.
- Output batches follow the SMS numbering: `JW-011997` -> `JW-011997-A, -B ...`; second stage `JW-011997-A1 ...`.
  Coil no., mother coil, heat no., TC no., grade, size and pieces are written onto each new batch.
- Weight = thickness x width x length (mm) x 7.9 x pieces / 1,000,000,000, rounded on the line total.

## What's in PRD-02

- **Group look and sign-in.** Same logo, colours and font as the group portal. With `[sso] secret` set, people
  open Production from app.thebharatsteelgroup.com and are signed in without a password (first visit creates
  a *viewer* account; an admin raises the role under Users). Username/password login still works.
- **Shop floor screen** at `/floor`, made for a tablet on the line: pick the machine, tap the job, tap the
  time buttons (setting, cutting, breakdown), count pieces with + / - buttons, enter scrap, post. It refuses to
  post more than the coil balance. A finished entry shows the new batch numbers and a print button.
- **Stock in SAP** (live batch stock with coil no., size, price), **Production register** (yield, scrap, run
  time and tons per run hour by machine, CSV download), printable **job card** and **production slip**.
- **Posting switch.** `[service_layer] enabled = no` keeps the app reading live SAP while every Post button stays
  off. Entries are saved as drafts and can be posted later from the office screen once posting is switched on.
- **Connection check** under System: app database, SAP read login, Service Layer, sign-in, cookies; each with
  what to do if it fails.
- Upgrading from PRD-01 keeps all data; new columns are added on start.

## Sales -> Ready for production -> Work order (PRD-10)

Sales push sales orders (Open SO or SO upload). They do not become work orders: each line that needs cutting
lands in **Production -> Ready for production** with an RFP number (menu shows how many are waiting), coil
suggested (small to big, FIFO) and the production team is alerted. Production opens **Prepare**, checks the coil,
picks the process type and output; for a two-step process (e.g. CTL + Shearing / Blanking) a second table
"Planned output - process 2" appears, filled from process 1 (same thickness, width, grade, item; pieces copied or
manual) and editable (blank sizes, several lines per process-1 line). **Generate program** turns it into a work
order (WO number, Planning) and makes the process-2 work orders. Ready items cannot be released and are not in the
Work orders list (filter "Ready" shows them).

## Cutting program sheet (PRD-21)

Machines: CTL-1 = CTL 6-25 MM, CTL-2 = CTL 01-06 MM, SHEAR = Shearing 06-25 MM (first-build names renamed on start).
Generate program opens /wo/<id>/sheet, the plant's CUTTING PROGRAM form: cutting order no. (BSCQMS-PRD-CTP-...,
given on print), machine, operation type (Cut to Length / Sheet to Sheet / ... from the process), operator,
location (MDS-OWN, or the customer for job work), vendor code / name, painting, printing, colour, remarks.
Save & print releases the work order, opens its WIP entry (shown as status "Execute" = WIP Draft) and opens the
landscape print with the handwritten columns blank (setting / processing time, actual qty, good, defective, scrap,
cutting remarks, packing, sticker). Buttons on the print: Go to WIP / completion, Next item, Work order.
The WO view has Cutting program / Print cutting program. New work_orders columns prog_* (schema PRD-21).

## Coils FIFO first, machine suggestion, output item (PRD-19)

- Coil order everywhere: oldest received first (FIFO), then smaller first on the same day (calc.coil_order_key,
  SQL ORDER BY InDate, Quantity). Suggested coil = oldest coil that covers the need.
- Batch search shows the quantity in its own column on the left, then batch, item and received date.
- Prepare / work order form: suggested coil shows Received date and days in stock, FIFO 1st tag, and a
  "Other coils of this size (oldest first)" select to switch coil (/api/coil-options).
- Machines seeded on first start: CTL-2, CTL 6-25 MM, Shearing (edit in Planning > Machines). Suggested machine:
  CTL from 6 mm -> CTL 6-25 MM, below -> CTL-2; Shearing / Blanking -> Shearing. Operators: add in Planning > Operators.
- Output item filled from the size when empty (/api/cut-item; CTL item when no item of that length).
- Production type defaults: from a sales order Make to Order, from a stock order Make to Stock; can be changed.

## New stock order (PRD-15)

Sales > Stock order > + New stock order: sizes (grade, thick, width, length, pieces or tons) to cut for stock.
Saved as STK-yyyy-nnnnn; each coil size becomes a Make to Stock item in Ready for production (coil suggested,
SAP plate item found by size), grouped as "Stock order STK-..." with Prepare stock order (item by item, like an SO).
The Stock order page lists open stock orders and their status; posted output joins the stock list from SAP.
New column work_orders.stock_ref (schema PRD-15).

## BOM removed (PRD-14)

The BOM menu, pages and the BOM choice on the work order form are gone. The boms / bom_outputs tables and
work_orders.bom_id stay in the database (unused) so nothing old breaks.

## Sales > Stock order (PRD-13)

Cut stock already made and on hand in SAP (every batch that is not a coil, scrap or end cut), grouped by
grade x thickness x width x length with pieces and tons; filters for thickness, width, grade, warehouse and text,
click a size for its batches, Download gives a CSV for Excel. Pieces come from the batch (U_Pcs); when a batch
has none they are worked out from the weight (marked *). Open to every logged-in user. SAP read:
SqlReader.finished_stock (OBTN/OBTQ/OITM, item name not like %COIL%).

## One Prepare per sales order; coil output for Fold Back (PRD-12)

Ready for production shows one **Prepare SO** button per sales order. It opens the first waiting item; a strip at
the top lists all items of the SO (done ones ticked with their WO number). **Generate program** makes the item a
work order and opens the next item, which gets the same process type if it still had the default; **Save & next
item** keeps the current one in Ready. After the last item the Work orders list opens filtered to the SO.
When process 2 makes a coil (Fold Back, Recoiling) its output is filled with the coil item of the same grade,
thickness and width (/api/coil-item, the input coil's item first) and the process-1 tons; no length or pieces.
The WhatsApp button link /go/s<SO> opens Prepare SO.

## Production program (PRD-08)

For a job with more than one process (CTL + Fold Back, CTL + Shearing / Blanking, Slitting + Fold Back,
Recoiling + Fold Back, Slitting + NCTL), press **Generate program** on the pushed draft or on the work order.
The work order becomes process 1; one process-2 work order is made per output line with the same thickness,
width, grade, item and tons, and pieces either copied from process 1 or left for the planner. Process 2 waits
("waiting for process 1", cannot be released). When process 1 is posted, process 2 takes the batch that was
produced (and the actual pieces, if copying), ready to check and release. A second posting of the same line makes
one more process-2 work order; cancelling the process-1 WIP puts process 2 back to waiting. The steps of each
process type are editable under Planning > Process types ("CTL|Fold Back").

## Sales: open SO from SAP (PRD-05)

Menu **Sales -> Open SO (from SAP)** lists every open sales order line read live from SAP (date range, search by
SO no., customer, item or PO; "To push only" hides orders already in production). Lines that need cutting are
ticked; trading lines (angles etc.) cannot be ticked. **Push to production** on an order (or **Push all ticked**)
makes draft work orders exactly like the PDF upload: grouped by coil size, coil picked from stock, SAP SO line
linked on every output line. Pushed lines show their work order and are not offered again. The shop-floor
screen is no longer in the menu.

## Work orders from a sales order PDF (PRD-04)

Work orders -> **From sales order (PDF)** (or *Upload sales order* in the menu). Drop one or more SO PDFs:

- The SAP print is read directly (SO no., date, PO, executive, bill-to / ship-to with GSTIN, every line with
  size, grade, cut length, material no., tons and pieces). Scans and phone photos are read by Claude when
  `ANTHROPIC_API_KEY` is set (optional `ANTHROPIC_MODEL`); without it, upload the PDF printed from SAP.
- Lines that need cutting are grouped by coil size (thickness x width x grade) into **draft** work orders
  (Make to Order, status Planning): coil picked from SAP stock (smallest that covers the order; if one coil is
  not enough the pieces are shared over several coils, one draft each), SAP sales order line linked, output
  items matched by name, pieces and tons from the SO, SO file attached, PO / ship-to / material no. in remarks.
- Trading lines (angles, channels...) are listed as not needing a work order.
- Each draft shows what to check. Open it, correct anything, **Save**, then **Print job card**.
- Uploading the same SO again makes nothing new unless "make new drafts" is ticked.

## Online demo on Vercel + Neon (PRD-03)

The same code also runs on Vercel with a Neon Postgres database, in demo mode (sample SAP data), so
the screens can be used and reviewed from any phone, tablet or PC before SAP is connected.

- `api/index.py` + `vercel.json` (region `sin1`, next to Neon Singapore). Settings come from Vercel
  environment variables instead of config.ini:

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | Neon connection string (Connection details -> pooled) |
| `SECRET_KEY` | any random text, 32+ characters |
| `ADMIN_PASSWORD` | password for the first `admin` login (the site refuses to start without it) |
| `PRODAPP_MODE` | `mock` |
| `SSO_SECRET` | optional, from the group portal, for sign-in from app.thebharatsteelgroup.com |

- Demo SAP stock is kept in the Neon database, so every Vercel instance shows the same stock and
  postings survive restarts. Uploaded attachments are not kept on Vercel.
- Vercel cannot reach the SAP server, so live SAP mode stays on the server install below.
- Deploy: `push.bat` in this folder commits and pushes to GitHub `BSC23609/bsc-production`; Vercel
  builds every push to `main`. `config.ini` and `data\` are never pushed (.gitignore).

## Where things stand (21 Dec 2026)

Nothing on the SAP side is confirmed yet, so run it in this order:

| Stage | config.ini | Needs | What works |
| --- | --- | --- | --- |
| 1. Trial | `mode = mock` | nothing | everything, on sample data |
| 2. Live reading | `mode = live`, `[service_layer] enabled = no` | the read-only SQL login (step 2 below, you can do it yourselves) | real coils and stock, work orders, shop-floor drafts, reports. No postings. |
| 3. Live posting | `[service_layer] enabled = yes` | Service Layer running on the SAP server + `PRODAPP` SAP user (Vestrics) | full production posting |
| 4. Outside access | `secure_cookies = yes` | outbound port 7844 from the server (CtrlS) + tunnel hostname | tablets and phones off the office network, group sign-in |

The server sits in the CtrlS data centre, so until stage 4 the app opens only inside the RDP session
(`http://localhost:8077` in the server's browser). Stages 1 to 3 can all be tried that way.

## Install on the SAP server (10.10.250.13)

1. Copy this folder to `C:\BSC Apps\bsc-production`.
2. In SSMS (as sa) open `setup_database.sql`, change the two passwords, run it.
   It creates the app's own database `BSC_PRODUCTION` and a **read-only** login on `BSC_FINAL`.
3. In SAP, create a user for the app (e.g. `PRODAPP`) with a licence that can post inventory documents,
   authorised for Goods Issue, Goods Receipt, Inventory Transfer and Transfer Request.
4. PowerShell as Administrator, in the folder: `powershell -ExecutionPolicy Bypass -File .\setup.ps1`
   First run creates `config.ini` and opens it. Fill it in (keep `mode = mock` for the first trial), save, run setup.ps1 again.
5. Open `http://localhost:8077`, log in as `admin` / `admin123`, change the password, add users.

## Going live

1. Point `config.ini` at a **test copy** of the company first (restore BSC_FINAL as TestBSC_211226, set
   `database` and `company_db` to TestBSC_211226), `mode = live`.
2. Run `.venv\Scripts\python.exe -m app.check_sap` - read-only check of every query, the Service Layer login,
   the scrap/end-cut items and the offset account. Posts nothing.
3. Enter a few real jobs on TestBSC_211226 and compare the GI/GR with what SMS posts for the same coils.
4. Switch `database` / `company_db` to BSC_FINAL, restart the task (`Restart-ScheduledTask` or re-run setup.ps1).
5. Cut over one line at a time; finish open SMS schedules in SMS.

## Remote access (Cloudflare tunnel)

The tunnel needs the server to reach Cloudflare **outbound** on TCP and UDP port **7844**
(`region1.v2.argotunnel.com`, `region2.v2.argotunnel.com`) and TCP 443 (`api.cloudflare.com`,
`update.argotunnel.com`). Nothing inbound is opened. Add to the cloudflared config, then set `secure_cookies = yes`:

```yaml
ingress:
  - hostname: prod.bharatsteels.in
    service: http://localhost:8077
```

## Group portal sign-in

1. Deploy the hub change in `hub-patch/` (adds the Production tile, key `production`, identity = email).
2. In the hub: Admin -> Apps -> Production -> switch to *Single sign-on*, copy the secret.
3. Put it in `config.ini` under `[sso] secret`, restart the app.
4. Under Users, fill each person's work email so the portal sign-in lands on their existing account and role.

## Shop floor tablets

Once the tunnel is up (stage 4), open `https://prod.bharatsteels.in/floor`, sign in with a *production* role user, and use the browser's *Add to Home screen* so it opens full screen.
Give each line its own login if you want the register to show who entered what.

## Day-to-day

- Logs: `logs\server.log`. Every SAP call (sent / received) is in the app under **SAP posting log**.
- A posting marked **Uncertain** means SAP did not reply. Do not re-enter it; press **Retry** - it checks SAP first.
- Roles: admin, planner, production, quality, stores, accounts, viewer.
- Demo mode (`mode = mock`) uses sample batches from BSC_FINAL and posts nothing to SAP.
- Tests: `.venv\Scripts\python.exe -m pytest` (needs `pip install pytest`).
- Build: see the footer of any page (PRD-02).
