# Supplier Risk & Supply Chain Resilience — local pilot

A web app for buyers, planners, supplier quality engineers and approvers at a manufacturer with several plants. It answers four questions:

1. Which parts, plants and PO lines does a disruption affect?
2. When does each plant first run short, and by how many units?
3. Can a qualified backup cover the gap in time?
4. What does each response cost, who owns it, and what work is left?

Stack: **React + TypeScript (Vite)** frontend, **FastAPI** backend, **PostgreSQL 16** via SQLAlchemy. All data is synthetic, and the app makes no calls to outside services.

> **Status:** a working pilot that runs on one machine with demo data. It is not set up for production use yet; see [Pending and not built](#pending-and-not-built).

## At a glance

![Leadership dashboard: revenue at risk, parts projected short, top risks](docs/screenshots/leadership.png)

| | |
|---|---|
| ![Supply chain map with a hurricane scenario over Houston](docs/screenshots/map.png) | ![Assistant answering "Which plants run short next week and why?"](docs/screenshots/assistant.png) |
| **Supply chain map.** Click anywhere to simulate a regional event and see which tier-1 and tier-2 suppliers, parts, customers and revenue it hits. | **Assistant.** Ask in plain English; answers come from the app's own data with the reasons and links, and nothing leaves the server. |
| ![Daily exceptions queue](docs/screenshots/exceptions.png) | ![Backup readiness](docs/screenshots/readiness.png) |
| **Daily Exceptions.** One ranked morning queue of what changed and what needs a decision. | **Backup Readiness.** Time-to-Survive against Time-to-Recover for each part if its main supplier stopped today. |
| ![Single points of failure](docs/screenshots/single-points.png) | ![Planning](docs/screenshots/planning.png) |
| **Single Points of Failure.** Sole-source and single-source parts, ranked, each with a suggested mitigation. | **Planning Ahead.** Stress-test suppliers, tier-2 companies or countries going down, size safety stock, rank dual-sourcing needs, replay past incidents. |

**What it does**

- **Shortage projection.** Day by day, per part and plant, from stock, demand and open POs. It shows when each plant first runs short and by how much.
- **Incident response.** Record an outage, compare alternate sources, stock transfers, expedites and lot releases by cost and coverage, then send the chosen plan for approval.
- **Supplier risk.** Scoring, on-time delivery, financial health, country risk, trade-compliance screening, single points of failure and tier-2 dependencies.
- **Planning ahead.** Stress tests, safety stock, dual-sourcing candidates and replays of past disruptions.
- **Working with suppliers.** A link-based supplier portal, automatic chasing, surveys, containment and corrective actions.
- **Leadership.** Revenue and margin at risk, data gaps to fix, outcomes of past decisions, and monthly PDF and Excel reports.
- **Integration.** CSV and Excel imports, read-only ERP connections, scheduled imports and a keyed read-only API.
- **Built-in assistant.** Rule-based, with no outside service: plain-English questions, incident summaries, a suggested response, and a prediction of which POs are likely to be late.
- **Practitioner details.** Firm orders are kept apart from forecast. Shortages that rest on missing data are set aside as data gaps to fix. Margin at risk is shown next to revenue. Suppliers carry trade-compliance screening. Sole source is told apart from single source. Backup readiness is framed as Time-to-Survive and Time-to-Recover.

**Engineering:** 234 backend tests run on both SQLite and PostgreSQL, plus 33 Playwright browser tests. The API is typed through OpenAPI, schema changes go through Alembic migrations, and every change is recorded in a hash-chained audit log. Sign-in is a role-based demo picker or OpenID Connect single sign-on. The interface comes in English, Spanish and German, with dark mode.

**Repository layout**

| Folder | What is in it |
|---|---|
| `backend/app/` | FastAPI app: models, importer, shortage engine, scoring, assistant, reports |
| `backend/migrations/` | Alembic migrations, the only source of the database schema |
| `backend/tests/` | pytest suite, run on SQLite and PostgreSQL |
| `frontend/src/` | React + TypeScript pages and components |
| `frontend/e2e/` | Playwright browser tests |
| `samples/` | Demo data and blank import templates (CSV) |
| `docs/screenshots/` | The images above |

## Run it

Requirements: Python 3.12 and Node 20 or later. Docker and a system PostgreSQL are not required.

```bash
make setup
```

```bash
make backend
```

```bash
make frontend
```

Then open <http://localhost:5173> and pick a demo user.

- **Database.** If `DATABASE_URL` is not set, the backend starts an embedded PostgreSQL 16 (the `pgserver` pip package). Its data lives in `~/.supplier-risk/pgdata`, which you can change with `PGSERVER_DIR`. That path must not contain spaces, which is why the data is not kept in this folder. To use your own server, set `DATABASE_URL=postgresql://user:pass@host/db`.
- **Schema and migrations.** The schema comes only from Alembic migrations in `backend/migrations/`. The API runs `upgrade head` at start-up, and `make migrate` does the same by hand. After changing `models.py`, run `make migration m="what changed"`, review the generated file and commit it. A test fails if the models and migrations drift apart. A database created before migrations existed is stamped at the baseline, then upgraded.
- **Seed.** The first start loads the demo automatically. `make seed` drops everything, rebuilds through the migrations, and loads the demo again. Seed dates are relative to today, and `DEMO_TODAY=YYYY-MM-DD` pins them.
- **Tests.** `make test` runs on SQLite in memory. `make test-pg TEST_DATABASE_URL=postgresql://...` runs the same suite on PostgreSQL. `make e2e` runs the browser tests (see below).
- **Upload limits.** `MAX_UPLOAD_MB` (default 5) and `MAX_IMPORT_ROWS` (default 50,000) cap one CSV import. Any request body is capped at twice the upload limit plus 64 KB.

### Demo identities (clearly labelled, local only)

You pick a seeded user and there is no password. The UI sends the choice in the `X-Demo-User` header, and the API checks the role on every write.

| User | Role | Can |
|---|---|---|
| ana.buyer, raj.planner, quinn.sqe | analyst | record incidents, run scenarios, propose decisions, mark them done, edit source data, import, assess |
| pat.approver | approver | everything an analyst can, plus approve or reject decisions, verify closure, approve, restrict or hold suppliers, change source approval status |
| val.viewer | viewer | read only |

### Single sign-on (OpenID Connect)

Set `AUTH_MODE=oidc` to turn off demo identities and require sign-in through your identity provider (Entra ID, Okta, Keycloak, Google Workspace or any OIDC provider).

- **Sign-in.** The UI uses Authorization Code + PKCE as a public client and sends the access token as a bearer token. The redirect URI to register is `http://<host>/auth/callback`, and the IdP must allow CORS on its token endpoint for that origin, as SPA clients normally do.
- **Checks.** The API checks the signature against the IdP's JWKS (asymmetric algorithms only), plus issuer, audience and expiry.
- **Roles.** Roles come from the IdP's groups on **every request**, so a change there takes effect right away and is written to the audit log. Approver groups win, then analyst groups. Anyone else is a viewer.
- **Accounts.** Users are created on first sign-in. The `X-Demo-User` header is refused, and the demo picker is gone.

| Variable | Meaning |
|---|---|
| `OIDC_ISSUER` | issuer URL (discovery at `/.well-known/openid-configuration`) |
| `OIDC_CLIENT_ID` | the SPA client id |
| `OIDC_AUDIENCE` | expected `aud` of the access token (default: client id) |
| `OIDC_APPROVER_GROUPS`, `OIDC_ANALYST_GROUPS` | comma-separated group names |
| `OIDC_ROLE_CLAIM` | claim holding the groups (default `groups`) |
| `OIDC_USERNAME_CLAIM` | default `preferred_username`, falling back to `email`, then `sub` |
| `OIDC_SCOPES` | default `openid profile email` |

To try it locally, run `make mock-idp` in one terminal and `make backend-sso` in another (instead of `make backend`), then `make frontend`. The mock IdP is **dev only**: it has no passwords and three people, Kim (analysts), Lee (approvers) and Sam (no app group → viewer). Tokens last an hour, and when one expires the user is asked to sign in again. There are no refresh tokens yet.

### Audit log and demo reset

- **Append-only audit log.** Database triggers reject `UPDATE`, `DELETE` and, on PostgreSQL, `TRUNCATE` on `audit_log`. Each entry also stores a SHA-256 hash of its content chained to the previous entry. **Audit Log → Verify now** (or `GET /api/audit/verify`) recomputes the chain and names the first entry that does not match.
  - The triggers stop the app and casual SQL. Someone who owns the tables can still drop a trigger, and the hash chain is what makes that visible.
  - In production, run the app as a database role that has no DDL rights and only `INSERT`/`SELECT` on `audit_log`, and copy the latest hash somewhere outside the database regularly.
- **Demo reset.** `POST /api/admin/reset-demo` wipes everything, the audit log included. It returns 404 unless `ENABLE_DEMO_RESET=1` and `AUTH_MODE=demo`. It also needs an approver and the body `{"confirm": "RESET DEMO DATA"}`. Use `make seed` locally instead.

### Daily Exceptions queue and morning summary

Exceptions are a worked queue, not a list that is recalculated and forgotten.

- **Stored and keyed.** Each detected condition is stored under a stable key (type, record, part and plant), so the work people do on it survives the next data load.
- **When it recalculates.** After every import and source edit, on the first request of a new day, and when someone clicks **↻ Recalculate**. Each run is logged with what changed.
- **Workflow.** Analysts and approvers can **acknowledge**, **assign** (the owner sticks across recalculations), **snooze** until a date (with a reason, at most 30 days), **resolve** (with a note), **reopen** and **comment**. Several items can be selected at once for acknowledge, assign, snooze or resolve; if any item can't take the action, none are changed. Viewers can only look.
- **The system keeps it honest:**
  - **Cleared.** When the data no longer shows the problem, the item clears itself. If the problem returns, it comes back as open.
  - **Reopened.** A snoozed, acknowledged or resolved item reopens by itself when it **gets worse**: its severity goes up or its shortage date moves earlier. A snooze also ends on its date.
- **Response targets.** High-severity items should be acknowledged within 24 hours and medium within 72. Open items past that are flagged ("⏱ 30 h, no response") and have their own filter.
- **History.**
  - Every item has an activity timeline of system changes, actions and comments, and every action is also written to the audit log.
  - The last run of each day is that day's snapshot, and the 14-day trend on the Exceptions page comes from these snapshots.
  - Demand changes are now kept in full, one row per change and import, and shown on the part page.
- **Morning summary.**
  - **My day** has a *Since yesterday* panel (got worse, new, came back, cleared) and a preview of the morning email.
  - `make digest` recalculates the queue and writes one HTML email per analyst and approver to `backend/outbox/<date>/`. Schedule it before the shift starts and send it through your mail relay. `APP_URL` sets where its links point.
- **Demo data.** The seed records the queue as it stood "yesterday" before loading this morning's PO and demand files. The demo therefore opens with real *new* and *got worse* items, one acknowledged item with a comment, and one snoozed item.

### Shortage planning: partial and multi-site outages, combined responses, cost

- **Partial outages.** An incident can say the site still ships a share of normal output (for example 50%). Each open PO line from that site then keeps that share (rounded down) and only the rest is blocked. 0% means fully down.
- **Multi-site incidents.** One event (a storm, a power cut) can hit several supplier sites. Each extra site has its own restart date, restart→ship days and share still shipping. The impact table merges a part/plant bought from two hit sites into one row and flags it.
- **Held lots.** Stock on hold or in quarantine is loaded lot by lot (`lots` import: lot number, quantity, reason, expected release date). It is never counted as usable. Part pages list held lots, and the impact table shows how much is on hold.
- **Combined responses.** In the what-if you can add, besides the main backup source:
  - **Plant transfer.** Stock comes from another plant after N days. It is capped at the donor's usable stock, and the app warns if the donor would then run short.
  - **Expedite a PO.** An open PO line is pulled to an earlier dock date. A line from a site that is down cannot be expedited.
  - **Release a held lot.** A lot counts from its release date. If no release date is known, the response is refused rather than guessed.
  - **Another alternate source.**
  Each response is shown on its own. With two or more, a **combined plan** column shows them together, and alternates on the same capacity pool share what is left of it.
- **Order minimums and multiples.** Sources can have a minimum order quantity and an order multiple. The order is rounded up, and the extra quantity is shown. If capacity is below the minimum, nothing can be ordered from that source.
- **Supplier calendars.** Site shutdowns (`site_closures` import) don't count towards activation and production days, and nothing ships on a closed day. The arrival date says which shutdown delayed it.
- **Cost of being short.** Each part can carry a cost per unit short per day, editable on the part page or overridden in the what-if. Every option is costed as response cost + backlog unit-days × rate. The best option is the one with the lowest total. If the rate is unknown, cost is shown as unknown (never $0) and options are ranked by shortage instead.
- **Decisions per response.** A decision records which response it carries out. "Combined plan" proposes one decision per step, each with its own quantity, cost and date.
- **Old scenarios.** Scenarios saved before this change still open and reproduce identically.

### Supplier evaluation: suggested risk, review dates, actions, on-time delivery

- **Suggested overall risk.** As you score the seven dimensions, the assessment form shows a suggested overall risk. It gives the weighted score, where it sits on the scale, the biggest contributors, and any rule that raised it. The final risk follows the suggestion unless you change it. If you pick a different one, you must write a reason (at least 10 characters). The reason is saved with the assessment and in the audit log. The list, profiles and Suppliers table mark overridden assessments.
- **Reassessment dates.** Each assessment gets a next-review date from its final risk: critical every 90 days, high 180, medium 365, low 730. You can set an earlier date but not a later one. The Suppliers table and profiles show overdue, due-soon and never-assessed suppliers.
- **Supplier actions, created automatically.** Each queue refresh (new day, import, edit or manual refresh) opens an action, with an owner and due date, for each of these:
  - a certificate expiring within 60 days, or already expired (due 14 days before expiry)
  - a reassessment due within 30 days or overdue (owned by the last assessor)
  - a supplier of A-critical parts that has never been assessed

  Each condition opens one action. The system closes it, with a note, when the condition goes away: a renewed certificate is imported, a newer certificate supersedes it, or a new assessment is saved. A **Supplier Actions** page lists them, and so do supplier profiles and **My day**. You can mark actions done (with a note), reassign them, or move the due date (with a reason), and add manual ones. Overdue actions show in the nav badge and the morning email.
- **On-time delivery, two ways.** OTD is measured against the supplier's **original commitment** and, separately, against the date the buyer **requested** (new optional `requested_date` column in the receipts import). A gap between the two means the supplier's own promises already miss what the business needs.
- **Tolerance window.** Each supplier has a buyer-set window: how many days early and late still count as on time (default: any days early, 0 days late, which is the old rule). Changing it on the profile recalculates OTD everywhere and is audited. The metric cards show how many lines were late or too early.

### Engineering hygiene: browser tests, typed API, paging and search, upload limits

- **Browser tests (Playwright).** `make e2e` (or `npm run test:e2e` in `frontend/`) starts its own API on port 8100 and UI on port 5180. The API uses a separate `sre2e` database on the embedded PostgreSQL, wiped and reseeded on every run, so the demo data is never touched. The tests sign in through the demo picker, open every page with no script errors, use ⌘K search, override a suggested risk (needs a reason), search, complete and page through supplier actions, find the change in the audit log, refuse an oversized file, import a CSV, and check that a viewer cannot change anything. The first time, run `npx playwright install chromium`. A failure leaves a trace and screenshot in `frontend/playwright-report/`.
- **Typed API data.** The main list endpoints declare their response shapes (`backend/app/schemas.py`). The API checks every response against them, and an undeclared field is an error rather than a silent drop. `npm run gen:api` exports the OpenAPI schema to `frontend/openapi.json` and generates `frontend/src/api-types.ts`. `frontend/src/types.ts` gives the shapes short names. A backend test fails if the exported schema is stale, and `npm run typecheck` fails if the UI uses a field the API no longer sends. After changing a response shape, run `npm run gen:api` and keep both generated files.
- **Paging and search on the server.** Lists that grow without bound are paged and searched in the database: the audit log, supplier actions, decisions, incidents and import history. Each returns `{items, total, limit, offset}` (50 per page by default, at most 200). The search box matches every word you type, in any case, across the main text fields; `%` and `_` are matched literally. The pages show "26–50 of 213" with Previous / Next, and changing a filter goes back to page 1. Incidents sort on the server by clicking a column. Suppliers and parts are master data (hundreds at most), so they still load in full, but `?q=` searches them on the server too. ⌘K search asks the server for incidents as you type.
- **Upload limits.** The import screen shows the limit and refuses a larger file before reading it. The server refuses an oversized CSV (413, with the size and the limit) or one with too many rows, and stores nothing. A request body over the cap is refused before it is parsed, including a chunked upload sent without a length. File names are limited to 200 characters.

### Seeing the whole chain: products and customers, tier 2, map, single points

- **Bill of materials and customer impact.** New `products` (code, customer, plant, builds per day, price) and `bom` (product, part, quantity per) imports. A part's page shows which products and customers use it, the revenue per day it carries and its days of cover. When the current plan runs it short, it shows which customers go short and by how much. An incident shows **Customers hit if nothing is done**, using the outage projection for every affected part.
- **Tier-2 suppliers.** New `tier2` import: which company supplies each site, with what material, for which part (or the whole site), where, at what share, and whether it is verified or assumed. Supplier profiles list them under **Supply base**, and part pages list them for each source.
- **Supply Chain Map.** Plants, tier-1 sites, tier-2 companies and the lanes between them, drawn on a world map (plants and sites now have optional `lat`/`lon` columns). Click anywhere, or pick a preset (Houston hurricane, southern Taiwan typhoon, Nuevo León flood, Ohio Valley ice storm), set a radius and outage length, and see the sites and tier-2 companies inside, the sites hit **through** tier 2, the parts that run short and the customers, units and revenue at risk. It is a what-if only: nothing is saved.
- **Single Points of failure.** Every part × plant whose supply hangs on one approved source, one supplier, one country, no approved source, or one tier-2 company that every source shares (it looks dual-sourced, but isn't). Ranked by severity, then the revenue it carries, with filter chips per flag.

### Quality: lot containment and supplier corrective actions

- **Containment.** When a supplier's parts are suspect, open a containment from **Containment** or from the part page. Name the part, the supplier site and the suspect lots (pick them from the site's receipts) or a received-date range. The app finds every matching receipt (receipts now carry a `lot_number` column) and shows, for each lot, where that material is now:
  - **On hand.** Taken from a lot record if there is one; otherwise estimated first-in-first-out (the plant's usable stock is assumed to be the most recently received material). Estimates are marked "est.".
  - **Already used.** Received minus on hand, traced through the bill of materials to the products and customers that may contain suspect parts.
- **What holding it does.** Before you hold, the page shows the 28-day projection at each plant without the containment and with all its suspect stock held: the new first shortage date, the extra units short and the customers who go short. **Hold** takes the stock out of usable stock everywhere: part pages, days of cover, the Daily Exceptions queue and new scenarios.
- **Disposition.** Each lot on hand is sorted (good + rejected = on hand), scrapped, returned to the supplier, or used as is. Using it as is is a deviation, so only an approver can do it, with a reason. Good units go back to usable stock. A containment closes once every lot on hand has a disposition. If suspect parts were already used, you must also record whether customers were notified.
- **Corrective actions (SCAR, 8D).** Issue one from a containment (problem and lots copied over) or from **Corrective Actions** or a supplier profile. It moves through four stages, each with a due date:
  1. Containment: 2 days (1 if critical).
  2. Root cause and corrective action: 14 days.
  3. Implementation: 30 days.
  4. Verify effectiveness: 60 days after implementation.

  You record the supplier's response to each stage and accept it or reject it. A rejection needs a reason and gives the supplier 7 more days. Each open stage is a Supplier Action for the owner, so it shows on My day and in the overdue badge, and it closes itself when the stage moves on.
- **Did the fix work?** Verification compares receiving-inspection DPM in the 90 days before the request with DPM since implementation. The verdict is "effective" when at least 3 inspected receipts since the fix show no defects, or the DPM has at least halved. A fix that isn't effective goes back to root cause. Closing it as effective against the data needs an approver and a reason.

### Outside risk signals: alerts, financial health, country risk, commodity prices

Everything here arrives as a CSV through **Imports**, the same as every other feed. The app makes no live calls to news, weather, credit or market services. The demo feeds are synthetic and labelled "(synthetic)". To connect real feeds, drop each provider's export into a folder and add a folder connection on **Integrations** that imports it every day.

- **Alerts** (`alerts` template: ref, kind, title, source, url, a point and radius *or* a country, severity, start, expected days). **Outside Signals → Alerts** checks each alert against the chain, the same way a region event on the map does:
  - **Supplier site inside**: a tier-1 site is in the circle or country.
  - **Hits through tier 2**: no tier-1 site is inside, but a tier-2 company they rely on is.
  - **No exposure**: the nearest site and its distance are shown.

  Each exposed alert shows the parts that run short, the finished units and revenue at risk, and the customers. You can **mark it reviewed**, **dismiss** it (with a note), or **open an incident**. The incident covers every hit site, directly or through tier 2, starts on the alert's start date (or today) and restarts after the expected days. Re-importing an alert updates it but keeps its triage.
- **Supplier financial health** (`financials` template: rating AAA..D, default probability, bankruptcy filing, going-concern warning). Each supplier gets a level, its flags, and the parts it is the only approved source for, with the revenue per day behind them. A **high** reading opens a Supplier Action for the supplier's owner, due in 7 days. It closes itself ("no longer high risk") once a better reading arrives. The supplier profile shows a **Financial health** card with the history.
- **Country risk** (`country_risk` template: overall and political risk 1–5, tariff %, sanctions). For each country you source from, directly or through tier 2, the page shows the sites, the parts with no source elsewhere, the estimated yearly spend and what the tariff costs. A **sanction** opens an action for each supplier with a site there, due in 3 days.
- **Commodity prices** (`commodity_prices` and `part_commodities` templates). The page shows the 30- and 90-day moves with a six-month sparkline, and what each move does to your parts. Each part page lists its raw-material exposure.

### Planning ahead: stress tests, safety stock, dual sourcing, replay

**Planning Ahead** is about the weak spots before anything breaks. Every number uses the same rules as the rest of the app (region events, the projection engine, single points of failure, backup readiness).

- **Stress test.** Pick suppliers, tier-2 companies or countries (the top 10 by revenue are pre-selected) and an outage length. The app takes each one down on its own, ranks them by revenue at risk, and then takes them all down together. "All at once" is not the sum of the rows, because a part covered by one target's backup can lose that backup too. Analysts can **save a run**, and a later run of the same kind and length shows the previous run's numbers beside its own.
- **Safety stock.** For each part and plant, a recommended buffer = statistical buffer + supplier-risk buffer:
  - **Statistical:** demand and lead-time variability at a 98% (A), 95% (B) or 90% (C) service level.
  - **Supplier-risk:** the days until a backup can ship, or an assumed recovery time when there is no backup or every source shares a tier-2 company. It is half as big again for a supplier in poor financial health or a high-risk country.

  The buffer is compared with the lowest stock the current plan reaches in the next 28 days, and costed at 25% of unit cost a year.
- **Dual sourcing.** Parts ranked by how badly they need a second source: single-point flags + criticality + the main supplier's assessed risk, financial health and country risk. Each one lists the quickest route:
  - finish qualifying a backup;
  - extend a site that already makes the part for another plant;
  - ask for a second material supplier;
  - find a new source.

  Candidates that rely on the same tier-2 company are crossed out, because they would not remove the risk.
- **Replay a past incident.** From **Replay past incidents** or the **Replay** button on any incident:
  - **Timeline:** recorded, scenarios, decisions proposed, approved, completed and verified, the real restart, closed.
  - **Response times** against targets: first scenario 4 h, first decision 24 h, approval 8 h.
  - **What we learn:** a short list drawn from the above.

  Record when each site really restarted, and the app re-runs each saved scenario on its frozen inputs with only that date changed. It shows whether the chosen response would still have worked. Closing an incident now records when it closed.

### Working with suppliers: portal, automatic chasing, surveys

Suppliers can now answer for themselves, and the app chases them when they don't.

- **Supplier portal.** On a supplier's profile, **Supplier portal → New portal link** makes a private link for one person or inbox (it lasts 90 days by default, up to a year, and at most five can be active at once). The link is shown once to copy; the app keeps only a fingerprint of it, and **Revoke** stops it at once. Whoever opens the link sees a separate, simple page with only that supplier's open order lines and surveys, nothing else from the app. They can:
  - **confirm** a delivery date;
  - **give a new date** with a short reason (a date that has passed must be replaced, not confirmed);
  - **answer a capacity survey**.

  A new date takes effect straight away: the shortage projection and the exceptions queue use it, and the PO's date history records it.
- **Supplier Responses → Answers to enter.** The ERP stays the master, so each answer waits here until a buyer has typed it into the ERP and clicks **Entered in ERP**. If the next ERP file still carries the old date, the ERP date wins and the row says **ERP differs**.
- **Automatic chasing.** Every refresh checks what each supplier still owes: lines unconfirmed 2 days after ordering, lines whose date has passed, and overdue surveys. Each supplier gets at most one reminder a day listing everything, and an item is chased again only every 3 days. After 3 reminders with no answer, the line's buyer gets a supplier action to call. An answer resets the count and closes that action by itself. Reminders are **not e-mailed from the app**: **Write to outbox** saves each one as an `.eml` file (in `backend/outbox/chase/<date>/`, or `CHASE_OUTBOX`) for your mail relay. Turn chasing off per supplier with **Send automatic reminders**; a supplier with no e-mail on file shows **no e-mail on file** instead.
- **Capacity and continuity surveys.** **Surveys → Send a survey** asks a supplier, for each part it makes for you, its weekly capacity, how busy it is and its lead time, plus its continuity plan, its own key suppliers and the risks it sees. The review sets the answers against what the app knows:
  - a quoted lead time more than 3 days away from the measured order-to-receipt time;
  - capacity below your weekly demand, as the share it could cover alone;
  - running at 90% or more.

  Declared sub-suppliers already on file are marked; a new one can be added to the supply chain map as an **unverified** tier-2 link in one click. **Mark reviewed** closes the survey. The continuity answer shows on the supplier's profile.

### Leadership: money at risk, decision outcomes, monthly report, Excel export

A page for people who need the big picture rather than the daily queue.

- **Leadership dashboard.** Open **Leadership** in the menu. Four headline figures, each with its change against the figures recorded about 30 days ago:
  - **revenue at risk** over the next 28 days, from every part projected to run short;
  - **parts projected short**, and how many are critical;
  - **revenue per day on single-source parts**;
  - **high-risk suppliers**.

  Below them sit the smaller figures: extra cost from commodity prices, open incidents, overdue actions, high exceptions, decisions waiting, and response spend in the last 30 days. Then come:
  - a week-by-week trend of revenue at risk;
  - the top 10 risks with their customers, primary supplier, owner and whether a plan is in place;
  - where the money at risk sits, by customer and by supplier.
- **Did our decisions work?** Every approved decision is judged against what happened at the plant:
  - **Worked:** no stock-out was recorded from approval to the end of the plan's window.
  - **Fell short:** stock ran out, or, for an incident with a known restart date, the replay still leaves a shortage.
  - **Too early:** the window is still running.
  - **No data:** no stock was counted in the window.

  Each row says why, what the plan cost, and the revenue its units cover.
- **Monthly report.** Pick a month and click **Download PDF** (two pages: headline figures, summary, trend, top risks, decision outcomes and incidents) or **Download Excel** (the same content as sheets).
  - The current month uses today's figures.
  - A past month is rebuilt from the last figures recorded in that month, so it shows what was known then.
- **Any table to Excel.** Hover over (or tab into) any table in the app and click **⤓ Excel**. You get the rows as shown on screen, with numbers, money and dates as real Excel values. Text is never turned into a formula. Every report download and table export is written to the audit log.
- **Where the figures come from.** Every queue refresh records the day's figures, so the trend builds up as the app is used. The demo adds twelve weeks of **sample history** before the first data load; the chart draws it dashed and the PDF labels it.

### Data and integration: Excel uploads, ERP connections, scheduled imports, an API

Data can now come in without anyone uploading a CSV, and other systems can read the results.

- **Excel uploads.** On **Imports**, choose a `.xlsx` file instead of a CSV. The app uses the sheet named like the data type (e.g. `po_lines`), otherwise the first sheet. Dates and times formatted as dates in Excel come through as dates; formulas give their saved result. Older `.xls` files are refused: save as `.xlsx` or CSV. The preview says which sheet was read, and everything after that is the normal import with the same checks.
- **ERP connections.** Open **Integrations** in the menu. A connection brings one kind of data (the same columns as the import template) from one of two places:
  - **ERP database:** a read-only `SELECT` against the ERP's reporting database (e.g. a SAP or Oracle reporting view). The address and password are never typed into the app: the server reads them from an environment variable named `ERP_<NAME>_URL` (e.g. `ERP_SAP_URL=oracle+oracledb://user:password@host/service`), and the form only picks the variable's name. Only one `SELECT` is accepted, the transaction is always rolled back, and on PostgreSQL it runs read-only with a time limit.
  - **Folder:** the newest file matching a pattern (e.g. `stock_*.xlsx`) in a folder under the import folder (`IMPORT_ROOT`, default `backend/inbox`), for systems that drop a nightly export. Paths outside that folder are refused.
- **Running.** **Run now** (analysts and approvers) or a daily time. Each run goes through the normal import checks and is written to the import history and audit log as `connection:<id>`. On row errors a connection either skips the bad rows or stops without importing anything. A file or query result identical to the last good run is recorded as "no change". After a good run the exceptions queue refreshes. **History** lists every run. Approvers create, edit and **Test** connections; a test reads the data and says what an import would do, without changing anything.
- **Scheduled imports.** Run `make imports` from cron (e.g. every 15 minutes), or start the API with `RUN_SCHEDULER=1` to run them inside the server. Each connection runs at most once a day, even with several schedulers. If the scheduler was not running at the set time, today's run happens at its next check, and **Integrations** shows it as waiting until then; earlier missed days are not re-run (the next run brings the data up to date anyway).
- **An API for other systems.** On **Integrations → API for other systems**, an approver creates a key for a dashboard or planning tool. It is shown once, stored only as a fingerprint, expires (1–730 days) and can be revoked. Send it as `Authorization: Bearer srk_…` or `X-API-Key`. Read-only endpoints under `/api/v1`: `summary` (headline figures), `shortages` (by plant), `exceptions` (by status and severity, paged) and `suppliers`. Each key is limited to 120 calls a minute. Unknown, revoked and expired keys get the same answer. Signed-in app sessions cannot use `/api/v1`, and keys cannot use the rest of the API.
- **In the demo.** The ERP is a small SQLite stand-in (`backend/erp_demo/erp.sqlite`) with a SAP-style open purchase order table, in which one VLV-400 delivery has been pushed out 6 days since the last import. The morning stock file is an Excel file in `backend/inbox/erp/stock/`. Both connections show two past nightly runs, and there is one example API key, whose secret was not kept.

### Team and usability: discussions, mentions, saved views, approvals on a phone, languages, dark mode

- **Discussions and @mentions.** Every incident page ends with a **Discussion**. Every decision has one too, opened from **💬 n comments** in any decisions table or on its approval card. Type `@` to pick a person; they are notified.
  - Analysts and approvers write; viewers read.
  - You can edit or delete your own comments. Approvers can also delete anyone's. A deleted comment keeps its place in the thread without its text.
  - The audit log keeps each comment, edit and deletion, with the old text.
- **Notifications.** The 🔔 in the header counts what is unread:
  - **mentions**;
  - **replies** in a discussion you follow. You follow a discussion once you've commented or been mentioned in it. You also follow it as a decision's proposer or owner, or as the person who recorded an incident.

  Click one to go to the discussion. Opening a discussion marks its notifications read. The morning summary e-mail lists unread mentions.
- **Saved views.** On **Daily Exceptions**, **Incidents**, **Decisions** and the **Audit Log**, filters are kept in the page address, so a filtered page can be bookmarked or shared.
  - **☰ Views → Save current filters…** names the current set.
  - ☆ makes a view the default, which opens whenever you open the page without filters. **All (no saved filters)** goes back to everything.
  - Views are personal: nobody else sees them, and viewers can save views too.
- **Approvals, made for a phone.** **Approvals** in the menu (with the count waiting) lists the decisions to approve and the closures to verify. Each card shows:
  - the cost, quantity, owner and due date;
  - the reason;
  - when the decision came from a saved scenario, the worst shortage without and with the response;
  - its discussion.

  **Approve** asks for an optional note. **Reject** and **Verify closure** need one. The buttons are large and the layout fits a 375-pixel-wide screen. Analysts see their own decisions in progress here. A link to any decision (from a notification, say) opens its card, even after it is approved or closed.
- **Languages.** **⚙ → Language** offers English, Español and Deutsch, or the browser's language (the default). Everywhere, dates and numbers follow the choice (e.g. "mié 9 de dic", 1.234,5 in German). The menu, header, notifications, discussions, saved views, approvals and preferences are translated. The rest of the page text is still English.
- **Dark mode.** **⚙ → Theme**: same as the device (the default), light or dark. Every page, chart and the map have dark colours.
- Language and theme are saved per person on the server, so they follow you to another browser.
- **In the demo.** Pat has two decisions waiting on **Approvals**: Ana's air freight for the VLV-400 delivery the ERP pushed out, and Raj's bracket pull-in. Ana mentioned Pat on the first and Raj replied, so Pat's bell shows 2. The Nashville incident has an after-action note that mentions Raj. Ana has a saved view, **My high, PLT-A**, on Daily Exceptions.

### AI assistance: ask in plain English, incident summaries, suggested responses, likely-late POs

Everything here is worked out by the app from its own records with fixed rules. No outside AI service is called and nothing leaves the server, so the same question on the same data gives the same answer, and each answer shows its reasons and links to the records behind it. Answers are marked **✦ Assistant**.

- **Ask in plain English.** **Assistant** in the menu, or type a question into ⌘K search and pick **Ask: "…"**. It understands:
  - **shortages**, e.g. "Which plants run short next week and why?";
  - **likely-late POs**;
  - **what is waiting for my approval**;
  - **open incidents**;
  - **my work today**;
  - **a supplier**, e.g. "How is Sensorix doing?";
  - **a part**, e.g. "What happens with GSK-100?" or "the gaskets".

  It picks out plants (by code or city), parts (by number or name), suppliers and site codes, and time windows: today, tomorrow, this week, next week, the next N days or weeks, and "by 2026-12-20".

  Each answer has:
  - a short paragraph;
  - a table, where clicking a row opens the record;
  - links, and follow-up questions;
  - a line on how the answer was worked out.

  A shortage answer lists every part/plant that is short during the window. Its reasons come from the records: a pushed-out or late PO, a demand jump, a missing or old stock count, held lots, a supplier site that is down, or a PO likely to be late. If none applies, the answer gives the plain numbers (stock, demand and receipts). Questions are English only. Anything it doesn't understand gets a list of example questions.
- **Summary for leadership.** Every incident page opens with a short write-up in four parts:
  - **What happened:** sites, restart and the latest note.
  - **Impact:** parts and plants, single sources, which parts run short and when, finished units and sales at risk.
  - **What we are doing:** the decisions and their status, or the suggested response when none is recorded.
  - **Open points:** approvals waiting, overdue decisions, an unknown restart date, missing data.

  **Copy text** puts it on the clipboard for an e-mail. It is marked as not reviewed by a person.
- **Suggested best response.** Under the affected parts, for the part you have selected, the app tries every response the records allow:
  - each alternate source that is not disqualified;
  - a transfer from each plant that holds stock;
  - expediting each open PO from a site that is still running;
  - releasing each held lot that has a release date.

  It tries them one at a time and together, then ranks them. When the part has a cost of being short, the ranking is by total cost (response + shortage). Without one, it is by shortage left, then cost. Each option shows how much of the shortage it covers, what is still short, its cost and what to check first.

  A transfer that would make the sending plant run short only moves the problem. It is never picked as best and is left out of the combined plan. **Save as scenario** saves the option as a normal scenario, from which you record decisions as before.
- **Likely-late POs.** **Assistant → Likely late POs** gives every open PO line a chance of arriving late. Each line shows:
  - the chance, in bands: high 50%+, medium 25–49%, low under 25%;
  - the typical delay;
  - the reasons;
  - what a slip would do at the plant (a new or earlier shortage, or none).

  **How good is this?** tests the method on the last 180 days of deliveries, each predicted with only what was known a week before it was due. Lines with a high chance also show up as a reason in shortage answers. The rules are in *Calculation rules* below.

### Practitioner polish: firm vs forecast, data gaps, margin, compliance, sole source, TTS/TTR

Batch 15 deals with what someone who has worked in supply chain would pick out.

- **Firm orders vs forecast.** The demand import has an optional `firm_qty` column: the part of `qty` backed by firm customer orders. The rest is forecast. A blank means all firm, the cautious reading. When a part runs short only against forecast:
  - its exception drops one severity level (high → medium, medium → low);
  - its title ends "against forecast only";
  - Leadership and the Assistant say so too.

  When firm orders run short as well, the exception says from when. In the demo, PLT-B's gaskets are firm for two weeks and mostly forecast after that.
- **Data gaps are not risks.** A shortage that rests on a missing stock count (stock counted as zero) becomes "Possible shortage …: no stock count on record". Leadership leaves it out of the headline figures and lists it under **Data gaps to fix**, with what it would put at risk if it were real. In the demo, CLP-600 at PLT-B is a $1.63M data gap rather than the top risk. Counting the stock turns it back into an ordinary shortage.
- **Margin at risk.** Products have an optional `margin_pct` (gross margin as a % of price). Leadership, the monthly report and `/api/v1` show margin at risk next to revenue at risk.
- **Trade-compliance screening.** Suppliers have optional `compliance_status` (clear, review or blocked), `compliance_screened_on` and `compliance_notes`. The screening is done elsewhere (denied-party lists, forced-labour laws, conflict minerals); the app records the result. Its effects:
  - **Blocked supplier.** It is not counted as a usable source on Single Points. It is left out of suggested responses. Backup Readiness flags it.
  - **Actions.** A blocked supplier, an open question or a screening more than a year old opens a supplier action.
  - **Display.** Suppliers and supplier profiles show the state.
  - **Re-imports.** A re-import without the columns keeps the screening.
- **Sole vs single source.** Parts have an optional `sole_source` flag, meaning no other supplier in the market can make the part.
  - Single Points labels these "Sole source" rather than "Single source", and gives each flag its usual way out: buffer stock, a long-term agreement or a design change for a sole source, and qualifying a second supplier for a single source.
  - Dual sourcing does not suggest a second supplier for a sole-source part.
- **Time-to-Survive and Time-to-Recover.** Backup Readiness and the Parts page use Simchi-Levi's terms:
  - **TTS:** days the plant runs on stock if the primary stops today.
  - **TTR:** days until the backup's first usable receipt.
  - **Gap:** TTR minus TTS.
- **Wording.** Dates in sentences and titles read like the UI ("Tue, Dec 8") instead of mixing ISO dates and "08 Dec". Counts use real plurals ("1 part", "4 parts") instead of "part(s)".
- **Navigation.** The menu is grouped by the work: Monitor, Respond, Suppliers, Quality, Plan, Data and admin. It scrolls on short screens.

## Demo walkthrough (the gasket example)

1. Go to **Incidents** and record an outage at `ACME-MTY`. Set the start to today, the restart to today + 10 and restart→ship to 2 days.
2. The impact table lists `GSK-100` and `BRK-200` at PLT-A, with 6 open PO lines from the site. BRK-200 is marked single-sourced. PLT-B buys GSK-100 from a different site and does not appear.
3. Pick GSK-100 @ PLT-A. The what-if panel recalculates live as you change the horizon, alternate and quantity sliders. Run the scenario with a 12-day horizon and the alternate `NORTH-AKR`.
   - **Normal supply:** no shortage.
   - **Outage:** first shortage on day 7. Backlog on day 12 is **600**. The 1,000 units on blocked PO lines are listed, including an in-transit line, which you can restore only by giving a reason.
   - **Alternate:** usable from day 7. 600 units were requested, but the shared capacity pool only has 300 left after PLT-B's approved 200. First shortage moves to **day 10** and the day-12 backlog falls to **300**. The premium is **$360** (300 × $1.20) before $180 freight.
4. Save the decision with an owner and due date. Then switch to Pat to approve it, back to Ana to mark it done, and back to Pat to verify closure. **Reproduce** re-runs the engine on the frozen inputs and confirms it gets the same result.
5. **Daily Exceptions** shows the hose PO that moved from Monday to Friday, marked NEW. The plant now runs short on Wednesday, and the row shows the previous, revised and original commit dates, the shortage-date move and the buyer. Click it to acknowledge, snooze, assign, resolve or comment, and see its activity timeline.
6. **Backup Readiness**: VLV-400 @ PLT-A has stock through day 6. Its backup FLOW-IND is first usable on day 14, gated by a 5-day activation, which leaves **7 uncovered days (day 7–13)**. Each input is shown as verified or assumed.
7. **Combined plan.** Record an outage at `ACME-MTY` (restart today + 10) and add `NORTH-AKR` as a second site, 25% still shipping. In the GSK-100 @ PLT-A what-if, add a **plant transfer** of 300 from PLT-B and **release held lot L-2611-07** (150, re-check due on day 5). Doing nothing leaves 600 short, which costs about $25,200 at $12 per unit per day. The combined plan leaves 150 short, about $2,400 all-in, and is marked best. The transfer warns that PLT-B would then run short on Dec 10. Save it, then use **Record decision → Combined plan** to propose one decision per step.
8. **Order minimums and shutdowns.** On the VLV-400 part page, FLOW-IND has a 250-unit minimum in multiples of 50 and a Dec 24 – Jan 1 year-end shutdown. Lot V-1188 (120 units) is on hold for a missing certificate of conformance.
9. **Suggested risk and overrides.** On **Assessments**, Sensorix scores high (3.71, raised by compliance 5) but was recorded as **critical**. The reason is shown with the assessment. Start a new assessment: set every score to 2 and compliance to 5. The suggestion is **high** (2.35 averages to medium, but a 5 is never averaged away). Change the final risk to medium. Save stays disabled until you give a reason, and the review date moves from 180 to 365 days.
10. **Actions and reviews.** **Supplier Actions → All open** lists 11 actions (two are corrective-action stages, see step 13, one is Sensorix's financial health, see step 14, and one is a call to Sensorix after three unanswered reminders, see step 16). Sensorix's reassessment is 10 days overdue (critical: every 90 days), its lapsed IATF certificate is due today, FLOW-IND's ISO 9001 expires Dec 25, Precision Valve's yearly review is due in 15 days, Sealtec and Flowcore supply A-critical parts but have never been assessed, and Acme has a manual continuity-plan action. Import a renewed ISO-55120 (expiry 2029) and the FLOW-IND action closes itself with "Certificate renewed". Sign in as Quinn to see eight on **My day** (seven created automatically, plus the manual Acme continuity-plan action).
11. **On-time delivery.** On the Sensorix profile, OTD is 92.3% against commitment and 84.6% against the requested date. Change the tolerance to 3 days late: OTD against commitment becomes 100% and the change is in the profile's history. Acme already has a window of 3 days early / 1 day late.

12. **The wider chain.** On the GSK-100 @ PLT-A part page, **Downstream and upstream** shows it goes into the ENG-V6 engine for Northway Motors ($160,000 a day) with 6 days of cover, and both sources buy compound from Gulf Elastomers in Houston. The current plan is 100 gaskets short on Dec 22 before a late PO catches up, so 50 engines are short. **Single Points** flags GSK-100 @ PLT-A as high: shared tier 2. On the **Supply Chain Map**, click **Hurricane over Houston**. No tier-1 site is inside the circle, but four are hit through Gulf Elastomers. Over 14 days, 778 finished units ($1.9M) go short, for Northway Motors and Coastal Marine.

13. **Containment and corrective actions.** On **Containment**, click **New containment**: GSK-100 from ACME-MTY, pick the two newest lots, and untick "hold now".
    - The page shows 600 suspect gaskets on hand at PLT-A (estimated) and 300 already used in about 150 V6 engines for Northway Motors.
    - Holding them would move PLT-A's first shortage from Dec 22 to today and leave 300 engines short. Click **Hold**: the Daily Exceptions count goes up.
    - Sort the newest lot: 380 good, 20 rejected. The 380 go back to stock and the first shortage moves to Dec 19.
    - Click **Raise corrective action**. SCAR-0003 opens with the lots copied in, and Quinn gets an action to confirm Acme's containment in 2 days.
    - On **Corrective Actions**, SCAR-0001 (Sensorix sensor drift) is 6 days overdue on root cause. SCAR-0002 (Acme gasket flash) is waiting for verification, but DPM only fell from about 1,600 to 1,050. It is "not effective", so an analyst can only send it back to root cause.

14. **Outside signals.** **Outside Signals** shows 5 new alerts; 4 of them touch the supply chain.
    - **Hurricane watch over Houston.** No supplier site is inside, but it hits ACME-MTY, FLEX-ELP, NORTH-AKR and SEAL-QRO through Gulf Elastomers. HSE-500 at PLT-B has 3.4 days of cover against a 6-day storm, so 93 hoses go short: 56 engines for Northway Motors and 37 kits for Coastal Marine, about $151,000. Click **Open incident for 4 site(s)**: the incident opens with all four sites and the alert's dates.
    - **Warehouse fire in Rotterdam.** The nearest site is 6,277 km away. Dismiss it with a note.
    - **Financial health.** Sensorix is **high**: CCC+ (was B), a 6.4% default probability and a going-concern warning. It is the only approved source for SEN-300 at PLT-B, because Omni is only conditionally approved. Quinn has an action for it. Acme is **medium**: two notches down to B+.
    - **Country risk.** Mexico has a proposed 10% tariff, about $45,000 a year on roughly $449,000 of spend, and BRK-200 @ PLT-A has no source elsewhere.
    - **Commodities.** EPDM rubber is up 20.4% in 90 days, which adds $0.06 to each GSK-100 gasket and $0.18 to each HSE-500 hose. That is $24 a day across all parts.

15. **Planning ahead.** On **Planning Ahead**, click **Run stress test** (suppliers, 14 days).
    - Flexline Hose ranks first on its own: HSE-500 has no backup, so about 378 hoses go short ($618,000).
    - Precision Valve costs nothing, because FLOW-IND covers VLV-400.
    - All seven together: about $2.08M, because GSK-100 loses both of its sources.
    - Save the run. Then switch to **Tier-2 companies**: Gulf Elastomers alone is about $1.9M, the same as the hurricane on the map.
    - **Safety stock.** GSK-100 @ PLT-A needs about 2,500 gaskets: 1,107 for variability plus 14 days, because every source mixes its rubber at Gulf Elastomers. SEN-300's buffer is 21 days, not 14, because Sensorix is in poor financial health.
    - **Dual sourcing.** SEN-300 ranks first. Omni, the backup being qualified, is crossed out because it relies on the same tier-2 company (Formosa Microdevices).
    - **Replay past incidents.** Open the tornado at Precision Valve, six weeks ago:
      - Nashville restarted 6 days late. The approval took 27.5 h against an 8 h target.
      - With the real date, the FLOW-IND plan leaves 800 valves short at the peak, not the 600 planned. Doing nothing would have left 1,200 short.
      - Set the actual restart to the planned date and click **Save and replay**: the plan "did as planned".
16. **Working with suppliers.** Open **Supplier Responses → Chasing**.
    - Sensorix has not confirmed PO-8800/1 after three reminders, so Quinn has an action to call. Its capacity survey is overdue too. Acme owes a new date for PO-4470/1 (it passed on Dec 4) and a confirmation for PO-4512/1.
    - Today's two reminders are ready. Click **Write 2 to outbox** and open one to read the e-mail.
    - **Surveys:** open Northline's answers. It quotes 12 days, but orders to PLT-B have taken 18.4 days on average, and 400 a week would cover only 57% of PLT-A's demand. Gulf Elastomers is already on file; add Lakeshore Polymers as an unverified tier-2 for NORTH-AKR, then **Mark reviewed**.
    - On Acme's profile, **Supplier portal → New portal link**, copy the link and open it in another tab. As Acme, give PO-4470/1 a new date with a reason and confirm PO-4512/1. Back on **Answers to enter**, both are waiting; click **Entered in ERP**. Revoke the link and the portal tab says it is no longer valid.

17. **Leadership.** Open **Leadership**.
    - About $2.23M of revenue (and about $412k of margin) is at risk over the next 28 days, up from the sample history a month ago. The biggest risk is VLV-400 at PLT-A ($1.46M). CLP-600 at PLT-B has no stock count, so it is listed under **Data gaps to fix** ($1.63M if real) instead of in the totals.
    - **Did our decisions work?** shows four decisions:
      - the bracket airfreight worked;
      - the gasket pull-in fell short (PLT-A counted no usable gaskets 20 days ago);
      - the Nashville valve response fell short, per the replay;
      - the gasket buffer build is too early to judge.
    - Under **Monthly report**, download this month's PDF, then pick last month and download it as Excel.
    - Hover over the **Top risks** table and click **⤓ Excel**. The export then appears in the **Audit Log**.

18. **Integrations.** Open **Integrations**.
    - Once their set time has passed, both connections show today's run as waiting, because no scheduler runs in the demo. On **SAP open purchase orders**, click **Run now**: 0 new, 1 changed, 10 unchanged, and 1 new exception. The ERP pushed a VLV-400 delivery out by 6 days, and the Daily Exceptions queue now flags it. **History** shows the run next to the two nightly ones.
    - As Pat (approver), click **Test** on either connection to see the rows it reads and what an import would do, without importing.
    - Under **API for other systems**, create a key, copy it, and call `curl -H "Authorization: Bearer <key>" http://localhost:8000/api/v1/shortages`. Revoke it and the same call gets 401.
    - On **Imports**, upload an Excel file instead of a CSV.

19. **Team and usability.** Switch to Pat.
    - The 🔔 shows 2: Ana mentioned Pat on the air-freight decision, and Raj replied. Click the mention. **Approvals** opens on that card with its discussion: Ana's note and Raj's reply. Type `@ra`, pick Raj Patel, add a line and **Post**. Then **Approve** and **Confirm approval**. Raj now has a notification.
    - Narrow the window (or open it on a phone): the cards stack and the buttons stay large.
    - **⚙ → Language → Español** turns the menu, the approval cards and the dates into Spanish. **Theme → Oscuro** switches to dark. Set them back the same way.
    - As Ana, open **Daily Exceptions → ☰ Views → My high, PLT-A**: 4 items. Click ☆ to make it the default, go to **My day**, then back: the view opens by itself.

20. **AI assistance.** As Ana, open **Assistant** and click **Which plants run short next week and why?**
    - It lists CLP-600, GSK-100 and HSE-500 at PLT-B, each with its reason: no stock count, the 300-unit demand jump, and the hose PO pushed from Monday to Friday. Click a row to open the part.
    - Ask **Which POs are likely to be late?**: PO-4470/1 is already late, and PO-7710/1 (FLEX-ELP, 9 of 26 lines late, pushed out once) has about a 45% chance. **Likely late POs** shows every line and how well the method did on past deliveries.
    - Record the ACME-MTY outage from step 1 and open it. **Summary for leadership** says two parts run short and about $2.2M of sales is at risk, with nothing decided yet. **Copy text** copies it.
    - **Suggested response** for GSK-100 @ PLT-A picks the combined plan of NORTH-AKR plus releasing lot L-2611-07 (41% covered for $540). The transfer from PLT-B covers more, but it would leave PLT-B short, so it is not used. **Save as scenario**, then record the decision as usual.
    - In ⌘K search, type *How is Sensorix doing?* and press Enter.

21. **Practitioner details.**
    - **Daily Exceptions:**
      - CLP-600 at PLT-B reads "Possible shortage …: no stock count on record" with a *data gap* tag.
      - The PLT-B gasket shortage says from when firm orders run short.
    - **Backup Readiness:** VLV-400's backup has a Time-to-Survive of 6 days and a Time-to-Recover of 13, so the gap is 7 days.
    - **Single Points:** HSE-500 is a *Sole source* with buffer-and-agreement advice; BRK-200 is a *Single source* with "qualify a second supplier".
    - **Suppliers:**
      - Sensorix shows *Screening: open question*, and Flexline shows *Screening out of date*. Both have a compliance action.
      - Import `suppliers` with Northline set to `blocked` (and a screening date). Northline then stops counting as GSK-100's backup on Single Points and Backup Readiness.

## What is built

| Area | Where |
|---|---|
| Separate supplier and site records; approved sources keyed by site × part × buying plant with stable IDs; shared capacity pools | `backend/app/models.py` |
| Pure calculation engine: projection, full and partial outage blocking, alternate sizing with order minimums and multiples, supplier calendars, shortage cost, confidence, backup readiness | `backend/app/engine.py` |
| Gathering inputs, freezing scenarios, incident impact, exceptions, OTD/DPM/lead-time metrics | `backend/app/services.py` |
| Supplier evaluation: suggested risk, review policy, OTD tolerance rules, automatic supplier actions | `backend/app/evaluation.py` |
| CSV import: templates, preview, row errors, unresolved mappings, idempotent commit, PO commit history, demand change snapshots | `backend/app/importer.py` |
| API with role enforcement and audit log | `backend/app/main.py`, `backend/app/auth.py` |
| Response schemas, paging and search, request size limit, OpenAPI export | `backend/app/schemas.py`, `backend/app/paging.py`, `backend/app/limits.py`, `backend/app/export_openapi.py` |
| Generated API types and their short names | `frontend/openapi.json`, `frontend/src/api-types.ts`, `frontend/src/types.ts` |
| Browser tests and their isolated API | `frontend/e2e/`, `frontend/playwright.config.ts`, `backend/devtools/e2e_server.py` |
| The wider chain: products and BOM, customer impact, tier-2 links, days of cover, single points of failure, region events | `backend/app/chain.py` |
| Quality: suspect-lot containment, on-hand and used estimates, holds, dispositions, tracing to customers, and supplier corrective actions (8D) with effectiveness checks | `backend/app/quality.py`, `backend/app/quality_api.py` |
| Outside signals: alert exposure and triage, alert → incident, financial flags, country exposure and tariff cost, commodity trends and part cost | `backend/app/signals.py`, `backend/app/signals_api.py` |
| Planning ahead: stress tests (saved and compared), safety-stock recommendations, dual-sourcing priorities, replay of past incidents with actual restart dates | `backend/app/planning.py`, `backend/app/planning_api.py` |
| Working with suppliers: portal links (hashed tokens), PO confirmations and new dates, capacity surveys and their review, automatic chasing with escalation and an .eml outbox | `backend/app/portal.py`, `backend/app/portal_api.py`, `frontend/src/pages/Portal.tsx`, `frontend/src/pages/SupplierWork.tsx` |
| Leadership: revenue at risk from projected shortages, daily snapshots for trends, decision outcomes, the monthly report as PDF and Excel, Excel export of any table (dependency-free PDF and XLSX writers) | `backend/app/leadership.py`, `backend/app/leadership_api.py`, `backend/app/pdf.py`, `backend/app/xlsx.py`, `frontend/src/pages/Leadership.tsx`, `frontend/src/TableExport.tsx` |
| Synthetic seed loaded through the real importer, plus a second PO and demand snapshot | `backend/app/seed.py` |
| Data and integration: Excel upload (dependency-free reader), ERP database and folder connections, daily schedule (`make imports` or `RUN_SCHEDULER=1`), run history, read-only `/api/v1` with API keys | `backend/app/xlsx_read.py`, `backend/app/integrations.py`, `backend/app/integrations_api.py`, `backend/app/api_v1.py`, `backend/app/scheduler.py`, `frontend/src/pages/Integrations.tsx` |
| Team and usability: comments with @mentions on incidents and decisions, notifications (bell and morning summary), saved views per person, a phone-friendly approvals page, English/Spanish/German, light and dark themes | `backend/app/team.py`, `frontend/src/team.tsx`, `frontend/src/i18n.ts`, `frontend/src/pages/Approvals.tsx` |
| Practitioner polish: firm vs forecast demand, data gaps kept out of the totals, margin at risk, trade-compliance screening, sole vs single source, Time-to-Survive / Time-to-Recover, one date style and real plurals | `backend/app/text.py`, `backend/app/services.py`, `backend/app/leadership.py`, `backend/app/evaluation.py`, `backend/app/chain.py`, `backend/migrations/versions/0014_practitioner_polish.py` |
| AI assistance: plain-English questions, incident summaries for leadership, suggested responses ranked by coverage and cost, likely-late PO prediction with a back-test; all computed in the app, no outside service | `backend/app/assist.py`, `backend/app/assist_api.py`, `frontend/src/assist.tsx`, `frontend/src/pages/Assistant.tsx` |
| UI pages: Assistant (ask, likely-late POs), Approvals (to approve, to verify, discussions), Leadership (dashboard, decision outcomes, monthly report), Daily Exceptions, Incidents (summary for leadership, suggested response, scenario comparison, chart, decisions, discussion), Decisions (saved views), Suppliers (profiles, metrics, evidence, status decisions, history), Parts & Sources (source editing, projection, PO history, backup readiness), Backup Readiness, Assessments (live suggested risk), Supplier Actions, Supply Chain Map, Single Points, Outside Signals, Planning Ahead (with incident replay), Supplier Responses (answers, chasing, surveys) and the separate supplier portal, Containment, Corrective Actions, Imports (CSV or Excel), Integrations (ERP connections, API keys), Audit Log | `frontend/src/pages/` |
| UX layer: My day home page, ⌘K search, nav badges, toasts, modals and drawers, sortable tables, filter chips, glossary tips, interactive chart, live what-if preview (nothing saved until you click Save), viewer read-only banner, narrow-screen layout | `frontend/src/ui.tsx`, `frontend/src/Search.tsx`, `frontend/src/pages/Home.tsx`, `frontend/src/components.tsx` |
| CSV templates (headers only) and the dated demo files the seed loads | `samples/templates/`, `samples/demo/` |

## Calculation rules as implemented

- **Grain and units.** Calculations run per part × buying plant × day, in the part's base unit. PO lines in another unit are converted with the part's conversion table (for example 1 BOX = 50 EA). A line whose unit cannot be converted is left out and flagged; it is never counted as a guess.
- **Projection.** Net position = opening usable stock + receipts usable that day − demand. Receipts count at the start of the day and pay down backlog first. Unmet demand carries forward. The ending backlog is the value on the last day, not a sum of daily shortfalls.
- **Receipt timing.** Usable date = dock commit date + plant inspection days. A receipt that arrives after the plant's daily cutoff moves to the next day. A receipt whose usable date is before day 1 (past due) is left out and flagged in the Daily Exceptions queue as past due.
- **Quarantine.** Quarantined stock is never usable.
- **Outages.** A receipt from the outage site is blocked if its usable date falls between the outage start and the first usable post-restart receipt. In-transit shipments are blocked by default. A planner can restore one only by recording why it is unaffected, and only if it really is in transit. Every inbound reference counts once, and duplicates are dropped.
- **Restart vs first receipt.** The site restart date and the first usable receipt are different dates: first usable receipt = restart + production + transit + inspection days. An unknown restart blocks every receipt from that site within the horizon. By default, blocked quantity is **not** rescheduled. An option moves it to the first usable receipt date.
- **Alternate source.** Arrival = day 1 + activation + production + transit + plant inspection, unless the planner enters an override, which is marked as assumed. The usable quantity is capped by approval scope (part, plant and status approved), approved revision = current revision, and the capacity still free in the pool. Missing lead times mean no arrival date is computed. Unknown capacity is flagged, not treated as zero.
- **Partial outage.** A site still shipping p% keeps floor(qty × p / 100) of each blocked PO line in the outage window and blocks the rest. A restored in-transit shipment is kept in full.
- **Several outage sites.** Each hit site's receipts are blocked using its own restart and first-usable dates.
- **Responses.** Transfer arrival = day 1 + transfer days; the stock is already inspected, so no inspection is added. Expedite moves the PO line's usable date (new dock + inspection). Lot release adds the lot on its release date. A combined plan applies responses in the order listed; alternates on the same pool share what is left of it.
- **Order quantity.** Requested quantity is raised to the minimum order, then rounded up to the order multiple. Capacity is rounded down to the multiple. If what's left is below the minimum, the quantity is 0.
- **Calendars.** Activation + production days are counted as working days at the supplier site, skipping closures. A shipment that would leave on a closed day waits for the next open day. Transit and plant inspection are calendar days.
- **Shortage cost.** Backlog unit-days = sum of each day's backlog over the horizon. Shortage cost = unit-days × rate. Total = response cost (premium + freight, transfer freight, expedite or release cost) + shortage cost. The best option has the lowest total; ties go to the smaller backlog.
- **Shared capacity.** A pool's capacity is consumed by approved, completed and verified decisions across all plants. Approving a decision that would over-allocate the pool is refused with HTTP 409. Proposed decisions are shown as pending claims. If a pool's allocation data is incomplete, the approver must record a review note.
- **Unknown vs zero.** A blank CSV cell means unknown. Missing inventory shows as "unknown (not zero)", and the projection uses 0 with **low** confidence. Stale snapshots (older than 3 days), unconfirmed POs and assumed inputs give **medium** confidence.
- **Scenario vs operations.** A scenario freezes its inputs (stock, demand, receipts, outage and alternate parameters) and never changes operational records. A decision records intent only. The app sends no POs and no supplier messages.
- **Firm vs forecast.** Firm demand for a day = `firm_qty`, or all of `qty` when it is blank. The shortage check runs twice, once on all demand and once on firm demand only. A shortage that disappears on firm demand only is "against forecast only" and drops one severity level.
- **Data gap.** A projected shortage for a part/plant with no inventory snapshot. It stays in the queue (as a possible shortage) but is left out of Leadership's revenue, margin and part counts. `revenue_unconfirmed` is what it would add if it were real.
- **Margin at risk** = revenue at risk × the product's `margin_pct` ÷ 100. Products without a margin add nothing, and the figure is flagged as a lower bound.
- **Compliance screening.** The states are clear, review, blocked, not screened, and out of date (a clear screening more than 365 days old). A blocked supplier is never a usable source or backup. Blocked suppliers get an action due in 3 days, open questions in 10, and re-screenings in 14.
- **Time-to-Survive** = first shortage day − 1 if the primary stops today (beyond the horizon if there is none). **Time-to-Recover** = days until the backup's first usable receipt. The gap is uncovered days = max(TTR − TTS, 0).
- **Backup readiness.** Assumes the primary site goes down on day 1. Earliest usable backup receipt = day 1 + max(activation, tooling lead if tooling is not ready, requalification if the revision differs) + production + transit + inspection. Uncovered days run from the first shortage to the day before that receipt. Each input is labelled verified or assumed, and the result lists what would close the gap.
- **Suggested risk.** Weighted average of the seven 1–5 scores. Operational, quality and continuity weigh 1.5; the others weigh 1. Below 2.0 is low, below 3.0 medium, below 3.75 high, and anything higher critical. Floors: any dimension scored 5 makes the suggestion at least high; two or more make it critical. Final risk ≠ suggestion requires a reason of 10+ characters (HTTP 422 otherwise). Assessments recorded before this existed have no suggestion and are not marked as overridden.
- **Review dates.** Next review = assessment date + 90/180/365/730 days for critical/high/medium/low. An earlier date is allowed; a later one is refused. A supplier's status comes from its latest assessment: overdue (past the date), due soon (within 30 days), or never assessed.
- **Automatic actions.** One action per condition, keyed so a refresh never duplicates it. A certificate expiring within 60 days (or expired) opens one, unless another certificate of the same type (and part) at that site is valid beyond 60 days. Revoked certificates are ignored. A closed action is never reopened by the system; a new expiry date or a new assessment is a new condition.
- **Metrics.** Definitions appear in the UI.
  - OTD vs commitment = receipt lines received inside the tolerance window around the **original** commit date ÷ receipt lines with a commit date received in the window. On time means commit − early days ≤ received ≤ commit + late days. With no early limit, early is always on time.
  - OTD vs request = the same against the buyer's requested date. Lines without one are excluded and counted.
  - DPM = defective units ÷ inspected units × 10⁶.
  - Lead time = average days from order date to receipt.
  - The window is selectable (30, 90 or 180 days), with a 6-month monthly trend, and denominators are shown.

- **Customer impact.** A part shortage is shared between the products that use it by usage share (builds per day × quantity per). If a product's build rate is unknown it is split evenly and flagged. Finished units short = part units ÷ quantity per; revenue at risk = finished units × price. A product short of several parts is short by the largest of them, not the sum. Part pages and incidents use the **peak** backlog in the horizon, not the ending one, because a late receipt can clear the backlog after customers have already missed builds. A part with no BOM line shows "customer impact unknown", never zero.
- **Days of cover** = usable stock ÷ average daily demand over the next 28 days.
- **Single points of failure.** Flags and their weight: no approved source (4), sole source (3, a single source the part record marks as the only maker), single source (3), blocked by compliance (1), every source shares one tier-2 company (3, which also covers a backup still in qualification that depends on the same tier-2), single supplier (2), single country (1). High = weight ≥ 3 on an A part; medium = weight ≥ 3, or any flag on an A/B part; low = any other flag.
- **Region event.** A circle (great-circle distance). Sources inside it, or that depend on a tier-2 company inside it (for that part, or for the whole site), are down for the outage length. A part/plant with an approved source outside the area counts as covered. Otherwise gap = outage days − days of cover, and units short = gap × daily demand. An own plant inside the area loses all its products for the outage length.

- **Containment holds.** The ERP's inventory snapshot doesn't know about holds placed in this app, so a held lot is always subtracted from usable stock. Scrapped or returned units are subtracted only from snapshots dated on or before the disposition, because a later snapshot already reflects them. A lot already on a quality hold is never subtracted twice. A receipt can be in only one open containment.
- **Alert exposure.** A point alert is a circle (great-circle distance); a country alert covers every site in that country. Impact uses the region-event rules above, for the alert's expected days. Alerts are listed new first, then direct, tier-2 and no exposure, then by severity and revenue at risk.
- **Financial level.** High: a bankruptcy filing, a going-concern warning, default probability ≥ 5%, or a rating of CCC+ or worse. Medium: default probability ≥ 2%, a rating of B- or worse, or down 2+ notches since the previous reading. "Unknown" means no reading. Only approved sources count as backups, the same rule as the map.
- **Country level.** High: sanctions, or overall risk ≥ 4. Medium: overall risk 3, or any tariff. Spend per year = 90 days of receipts × the approved unit price × 365/90. Tariff cost = spend × tariff %.
- **Commodity cost.** High: up 15% or more over 90 days; medium: 8% or more. Cost change per unit = quantity per unit × price change over 90 days × pass-through %. Per day = per unit × average daily demand over the next 28 days.
- **Stress test.** Same as a region event: the target's sites (or the sites relying on a tier-2 company for the part) are down for N days from today; a part with an approved source outside the target is covered; units short = (N − days of cover) × daily demand, passed to customers by usage share. A country stress test leaves your own plants running.
- **Safety stock.** Statistical = z × √(LT × σd² + d² × σLT²), with z = 2.05 (A), 1.65 (B), 1.28 (C).
  - Demand d and its spread σd come from the next 28 days, missing days counted as 0.
  - LT and σLT come from order-to-receipt days over past receipts from the primary source (3 or more), plus inspection. With fewer receipts, production + transit + inspection is used, with no spread.
  - The supplier-risk buffer only applies when no other approved source can cover:
    - the backup's first usable day − 1, if there is a backup;
    - otherwise an assumed 14 (A), 7 (B) or 0 (C) days;
    - always that assumed recovery time when every source shares a tier-2 company;
    - × 1.5 for a supplier in poor financial health or a high-risk country.
  - Below = the plan's lowest point (counted as 0 if it goes short) is under the recommendation; excess = more than twice it.
- **Dual-sourcing points.** Single-point weight (no approved source 4, single source 3, shared tier-2 3, one supplier 2, one country 1) + criticality (A 2, B 1) + the main supplier's assessed risk (critical 3, high 2, medium 1), financial health (high 2, medium 1) and country risk (high 2, medium 1). High ≥ 8, medium ≥ 5.
- **Chasing.** Owed items: open lines not in transit that are unconfirmed 2+ days after the order date, or whose date is before today; sent surveys past their due date. An item is due a reminder if it was never chased or last chased 3+ days ago. One message per supplier per day. The count is reminders since the supplier's last answer on that line; at 3 the buyer (else the supplier owner) gets an action due tomorrow.
- **Portal answers.** Confirm needs a date that is today or later. A new date must be today to a year ahead, differ from the current one, and come with a reason of 5+ characters; it sets the commit date, keeps the previous and original dates, adds a commit-history row and marks the line confirmed. "In step" = the PO's current commit date equals the answer's date.
- **Survey review.** Measured lead time = average order-to-receipt days over past receipts for that site, part and plant. Weekly demand = the next 28 days ÷ 4. Sub-suppliers match tier-2 links on file for the supplier's sites by name, ignoring case and punctuation.
- **Revenue at risk (leadership).** For every projected shortage in the queue that has not cleared, the units still short at the end of the 28-day horizon go through the customer-impact rule: finished units short × product price. A product short of two parts counts once, the larger. A shortage that catches up within the 28 days shows as "recovers" and adds nothing. Products without a price add nothing and the total is flagged as a lower bound.
  - **By customer** adds up to the total.
  - **By supplier** counts each shortage in full against its primary approved source (split evenly if there are two), so it can add up to more.
- **Leadership change and trend.** Each queue refresh stores the day's figures and top 10 risks (one row per day; the last refresh wins). "Change" compares with the latest stored day at least 30 days earlier. The trend shows the last stored day of each week. A month's report uses today's figures for the current month, otherwise the last stored day of that month, and compares with the last stored day of the month before.
- **Connection runs.** A run reads the data, then imports it like a manual upload under the connection's error rule. Status: **ok**; **partial** (bad rows skipped); **stopped** (row errors with "stop on errors", nothing imported); **failed** (could not read); **no change** (same content as the last good run, by SHA-256). Scheduled runs are unique per connection and day, so two schedulers cannot both run the same day. Times are the server's local time.
- **Who is notified of a comment.** People mentioned (`@username` of an existing user) get a mention. Everyone following the discussion gets a reply. Followers are:
  - everyone who commented or was mentioned before, in comments not deleted;
  - for a decision, its proposer and owner;
  - for an incident, the person who recorded it.

  The author is never notified, and nobody gets two notifications for one comment. An edit notifies only people it newly mentions.
- **Decision outcomes.** Approved, completed and verified decisions are judged.
  - **Window:** the scenario's start plus its horizon, or, with no scenario, the due date + 14 days.
  - **Stock-out:** an inventory count at the plant with no usable stock between approval and the end of the window (or today, if sooner).
  - **Incidents:** when the incident's real restart date is known, the replay decides: a chosen option that still leaves a peak shortage fell short.
  - **Covers:** the units the plan brought in (the chosen option's shortage avoided, or the allocated quantity without a scenario) × product price.
  - **Success rate:** "worked" ÷ (worked + fell short).
- **Replay.** The latest saved scenario per part and plant is re-run on its frozen inputs with each site's restart set to the actual date. The chosen option comes from the decisions made on that scenario (rejected ones are ignored). Units avoided = doing nothing's peak shortage − the chosen option's, both with the real dates.
- **Where suspect material is.** On hand = the lot record's quantity, or a FIFO estimate. Usable stock is assigned to receipts newest first, skipping lots on a quality hold. Used = received − on hand, shared between products by usage, the same rule as customer impact.
- **Likely-late POs.**
  - **History:** each supplier site's receipts of the last 365 days. A receipt is late when it arrives more than the supplier's late tolerance after its commitment. A receipt 90 days old counts half as much as one today.
  - **Smoothing:** the rate is pulled toward the overall late rate, as if every site had 8 extra receipts at the average. A site with only a few receipts never shows 0% or 100%.
  - **The line itself:** each earlier push-out multiplies the odds by 1.8 (at most two count), not confirmed by the supplier by 1.5, and already in transit by 0.35. A line from a site that is down in an open incident is at least 95%, and its predicted date is when the site's output is usable again. A line past its commitment is late (100%).
  - **Delay and effect:** the typical delay is the median lateness of the site's late receipts (or of all late receipts). What a slip would do comes from re-running the part's projection with the line moved by that delay.
  - **Back-test:** each delivery of the last 180 days is predicted with what was known 7 days before its commitment, and scored (Brier score) against a guess that gives every line the overall rate.
- **Shortage questions.** "Short during the window" means the part's projection has a backlog on any day in it, so a shortage that began earlier still counts. The window is capped at 90 days. Reasons are the open exceptions on the same part and plant, open incidents at its sources, held lots, and lines with a high chance of being late.
- **Suggested response.**
  - **Gap:** doing nothing's peak shortage over 28 days. Alternates and transfers are asked for that quantity.
  - **Expedite:** to 2 days from today. When no cost is known it is assumed at 10% of the line's value, and the option says so.
  - **Ranking:** by total cost when the part has a cost of being short, otherwise by shortage left and then cost.
  - **Combined plan:** made only from responses that don't make another plant short (or short sooner).
- **Incident summary.** Uses the same do-nothing projection and customer impact as the incident page, over 28 days.
- **Corrective-action effectiveness.** DPM = defective ÷ inspected × 10⁶ over receipts from the site (and part, if one is named). "Before" is the 90 days before the issue date; "after" is everything received since implementation. Fewer than 3 inspected receipts since the fix gives "not enough data".

## Verification

- `make test` runs **234 tests**, which pass on PostgreSQL 16. On SQLite 233 pass and the PostgreSQL-only concurrency test is skipped. They cover:
  - acceptance examples 1–5
  - capacity, approval-scope and revision limits
  - in-transit restore rules and count-once
  - shared pool over-allocation
  - re-import without duplicates and with commit-date history
  - row errors and unresolved mappings
  - unknown vs zero
  - demand-change detection
  - API permission enforcement
  - audit entries
  - Batch 2 queue:
    - acknowledge and permissions
    - snooze rules, and wake-up on a new day
    - an item clearing when its condition goes away and coming back as a second occurrence
    - a resolved item reopening when its shortage date moves earlier
    - an assignment surviving a recalculation
    - all-or-nothing bulk actions
    - the digest (JSON and HTML)
    - the summary reading from the queue
    - full demand history
  - Batch 3 planning:
    - order rounding and capacity below the minimum
    - working days skipping shutdowns
    - partial and multi-site outages, including an incident PATCH
    - the combined plan and cost ranking (acceptance example 2 still gives 300 units and $360)
    - unknown shortage cost staying unknown
    - transfer capped by donor stock
    - expedite allowed, and refused for a site that is down
    - a lot release needing a date
    - MOQ and calendar on a real source
    - decisions per response and per plan step
    - an old-format scenario reproducing
    - lots and closures import validation
    - part shortage-cost edits and permissions
  - Batch 4 supplier evaluation:
    - risk bands, weights and the one-5 and two-5 floors
    - seeded scores matching their final risk except the recorded override
    - overrides refused without a reason, and audited with one
    - review dates (policy default, earlier allowed, later refused)
    - overdue, due-soon and never-assessed statuses
    - the seeded automatic actions
    - refresh creating no duplicates
    - a new assessment closing reassessment and first-assessment actions
    - certificate renewal, supersession by a new certificate, and a new expiry opening an action
    - complete, reassign and reschedule rules, permissions and audit
    - a hand-closed system action staying closed
    - actions on the summary and digest
    - the pure OTD rules
    - the tolerance window recalculating OTD, with audit
    - `requested_date` import
  - Batch 1 security: reset lockdown, models matching migrations, append-only triggers, hash-chain tamper detection, and SSO (group→role mapping, role changes at the IdP, bad audience, issuer, expiry or algorithm, demo header refused, concurrent first login). The concurrent-login test runs on PostgreSQL only.
- Batch 5 (`tests/test_batch5.py`): pages with no gaps or overlap, limits clamped, search across words, cases, JSON details and related tables, literal `%`/`_`, filters and status counts, server-side incident sort (unknown columns refused), done actions newest first, supplier and part search, file size and row limits (nothing stored), quoted line breaks counted as one row, the request size cap with and without Content-Length, strict response shapes on every typed endpoint, and an up-to-date OpenAPI export.
- Batch 6 (`tests/test_chain.py`): distances, products and BOM import and validation, usage-share allocation, the largest-not-sum rule, even split when a build rate is unknown, part-page impact using the peak backlog, incident customer impact, tier-2 import and lists, single-point flags (and a flag clearing when a tier-2 link is removed), the map data, region events (hit through tier 2, covered by a source outside, an own plant inside), input checks, and coordinates surviving a re-import without them.
- Batch 7 (`tests/test_quality.py`): FIFO on-hand and used quantities, a lot record winning over the estimate (and not held twice), scope checks and double containment refused, the hold changing projections, days of cover and the exceptions queue, the hold-impact numbers, tracing used parts to customers, disposition rules (sort totals, approver-only deviations, nothing to disposition on a used lot), same-day versus later snapshots, closing rules and the customer decision, list search by lot number, seeded corrective actions, the full 8D lifecycle (rejections extend the due date, actions open and close per stage, not effective goes back to root cause, approver-only cancel and override), an effective fix closing on the data, a SCAR raised from a containment, and receipt lot numbers kept on re-import.
- Batch 8 (`tests/test_signals.py`): overview counts, alert exposure (direct, through tier 2, by country, none, with the nearest site), sort order, triage rules and roles, alert → incident (sites, dates, notes, no double conversion, refused with no exposure), import checks and triage kept on re-import, financial flags and the action that opens and closes itself, country exposure, tariff cost and a sanction action, and commodity trends and per-part cost with pass-through.
- Batch 9 (`tests/test_ahead.py`): suppliers one at a time and together (a covering backup costs nothing; together is worse than the sum), a tier-2 stress test matching the map, country targets, input checks, saved runs compared with the previous one (viewers refused, audited), the safety-stock formula, supplier-risk buffers (backup, shared tier-2, the financial-health uplift) and the gap rules, the dual-sourcing ranking and steps (same-tier-2 candidates crossed out, one-country wording), the seeded tornado replay (late restart, planned versus replayed shortage, response times, timeline order), a replay with the planned date changing nothing, and recording actuals (future, before the start, unknown site and viewer refused) with the close time set and cleared.
- Batch 10 (`tests/test_portal.py`): a link shown once and stored only as a hash, link input checks, revoked, expired and unknown links getting the same answer, the five-link limit, a portal that sees only its own supplier (another supplier's line looks like a missing one), the portal token refused by internal endpoints and vice versa, confirm and new-date rules with commit history, the exceptions queue using the new date, the ERP winning on re-import, acknowledging answers, sending, answering (bad part lines, extra fields and out-of-range values refused), reviewing and cancelling surveys, adding a declared tier-2 once, the seeded escalation, one reminder a day and the 3-day interval, no e-mail and chasing off, writing the outbox, and an answer resetting the count and closing the escalation.
- Batch 11 (`tests/test_leadership.py`): the headline figures, top risks and change against 30 days ago, a product short of two parts counted once, one stored day per refresh date and the weekly trend, each decision outcome (worked, fell short by stock count, fell short by replay, too early, no data) and a new stock count changing it, the live and past monthly reports (future, malformed and unrecorded months refused), a PDF whose cross-reference table is valid, the report's Excel sheets with real dates and money, exporting a table (text that looks like a formula stays text, control characters dropped, audit entry, sign-in required) and the export limits.
- Batch 12 (`tests/test_integrations.py`): Excel uploads (preview and commit, sheet choice, dates, times, formulas, shared and inline text), refused files (not a zip, damaged, DOCTYPE, too large unpacked, too large uploaded), connection settings (unknown variables, absolute and `..` paths, schedule format), only one read-only `SELECT` accepted, a database run with a changed line and its exception, a query that fails, a query that writes refused and rolled back, folder runs (newest file, nothing matching, no change), a symlink out of the import folder refused, stop versus skip on errors, one scheduled run per day (a second scheduler gets nothing, and a missed time shows as waiting), API keys (shown once, hashed, expired, revoked, unknown all 401, sessions refused), each `/api/v1` endpoint and paging, and the rate limit.
- Batch 13 (`tests/test_team.py`):
  - mentions and replies reaching the right people: one notification each, never your own, and someone mentioned following from then on;
  - reading a thread marking it read, and mark-all-read;
  - comment checks (empty, too long, unknown targets, extra fields);
  - viewers refused;
  - edit and delete rules: author-only edits, approver moderation, deletes keeping their place, the audit trail of the old text, and an edit notifying only people it newly mentions;
  - comment counts on decisions, and mentions in the morning summary;
  - the approvals lists for approvers, proposers, owners and viewers, with the scenario's shortage figures;
  - a single decision by id;
  - saved views: personal, drawers and page numbers dropped, one default per page, name clashes, unknown pages, the 20-view limit;
  - preferences per person.
- Batch 14 (`tests/test_assist.py`):
  - "which plants run short next week and why": the right parts, every one short in the week, reasons from the records, and the same date as the Parts page;
  - plants, parts (by name), suppliers and time windows understood; unknown questions answered with examples; empty, long and extra-field questions refused;
  - late-PO chances: an overdue line at 100%, a pushed-out line raised, an in-transit line lowered, a site in an outage at 95% or more with its predicted date, and the back-test better than the plain average;
  - smoothing toward the average, and recent deliveries counting more;
  - the leadership summary before and after a decision, and once closed;
  - the suggested response: ranking, the shortage-moving transfer kept out, saving it as a scenario with the same result, a single-sourced part with nothing to suggest, and bad requests refused.
- Batch 15 (`tests/test_batch15.py`):
  - one date style and real plurals, and queue titles that use them;
  - a shortage only against forecast dropping a severity level, with Leadership and the Assistant saying so;
  - firm orders short too keeping the severity and saying from when;
  - `firm_qty` checked on import, with a blank meaning all firm;
  - a missing stock count making a data gap that leaves the totals until the stock is counted;
  - margin at risk, kept when a re-import leaves it blank, and checked for range;
  - compliance screening states and actions, the screening date required, a blocked supplier no longer counted as a backup and its action closed when cleared, and screening kept when a re-import leaves the columns out;
  - sole vs single source with their advice, and no dual-sourcing suggestion for a sole source;
  - Time-to-Survive and Time-to-Recover against the uncovered days.
- `make e2e` runs **33 Playwright browser tests** (about 30 seconds), including asking which plants run short next week as a viewer and opening a part from the answer, asking from ⌘K search (answered once), an outage's leadership summary copied and its suggested response saved as a scenario, the likely-late PO table with its back-test, a mention picked from the suggestions and opened from the other person's bell, approving and rejecting (reason required) on a 375-pixel-wide phone screen, a saved view becoming the page default, German and dark mode remembered after a reload, an Excel import, an analyst running the SAP connection, an approver creating an API key and calling `/api/v1` with it, a viewer reading the leadership dashboard and downloading this month's report as PDF and last month's as Excel, exporting a table to Excel and finding it in the audit log, a supplier opening a portal link, giving a new date and confirming a line that the buyer then enters, revoking the link, writing reminders to the outbox, the escalation action, reviewing Northline's survey and adding its new tier-2, a supplier and tier-2 stress test with a saved run, the safety-stock and dual-sourcing tabs, replaying the Nashville tornado and changing its restart date, dismissing an alert and turning the Houston hurricane alert into an incident, the financial, country and commodity tabs, opening, holding and dispositioning a containment, raising and advancing a corrective action, and an approver-only close against the data, including a Houston region event on the map, the single-points filters and an incident's customer impact against the isolated API (listed above).
- The demo was also run in a browser on the embedded PostgreSQL: record an outage → impact → scenario → decision → approve → complete → verify closure. The browser showed the same numbers as above.

## Assumptions to confirm with the team

- Day 1 is the scenario start date. The UI uses a 12-day horizon by default for outage scenarios and 28 days for exceptions and backup readiness.
- The alternate quantity requested defaults to the outage's ending backlog, and the planner can change it.
- The premium is the incremental price over the standard price. Freight is a separate, flat cost per response.
- A shared pool's capacity is treated as one amount available for the response window, not a per-week rate over the horizon.
- Inventory older than 3 days is stale.
- Demand with no firm/forecast split is all firm. A shortage that rests on a missing stock count is a data gap, not a risk, until the stock is counted. Trade-compliance screening is repeated yearly.
- Exceptions are ranked by date, then severity, then part criticality, then units.
- A partial outage applies the same share to every open PO line from the site. It doesn't choose which customers or parts the supplier favours.
- Transfers move already-inspected stock, so the receiving plant adds no inspection days. The donor's projection uses the same horizon.
- Cost of being short is linear per unit per day. Penalties that step up after a threshold, or a line stop once backlog passes a level, aren't modelled.
- Held lots are not shown in the Daily Exceptions queue yet.
- Suggested-risk weights, bands and floors, and review intervals (90/180/365/730 days), are starting points for the team to adjust. They are constants in `backend/app/evaluation.py`, not settings in the UI.
- Certificate actions open 60 days before expiry and are due 14 days before it. Reassessment actions open 30 days before the review date. Certificate actions go to the supplier's owner; reassessments go to the last assessor.
- The OTD tolerance window is set per supplier, not per part or per site. The default (any days early, 0 days late) reproduces the old OTD numbers.

- **Wider chain.** The BOM is one level (parts straight into finished products). Shortages are shared by usage, not by customer priority. Tier-2 companies are assumed to have no stock buffer or lead-time lag, so a tier-2 outage stops the tier-1 site at once. In a region event, inbound shipments from a down source are assumed lost. Coordinates are entered by hand; there is no geocoding.

- **Outside signals.** Feeds are files you import, not live connections. Alert circles and country codes come from the provider as they are, with no geocoding. Spend is estimated from receipts, not from invoices. Tariffs are assumed to land fully on you, and commodity pass-through is a fixed share per part, not a contract index formula.

- **Planning ahead.** Stress tests start today with today's stock; they don't model the time of year. Safety stock uses the next 28 days of demand as its spread, so a lumpy forecast gives a bigger buffer. The recovery times (14/7/0 days) and response-time targets (4/24/8 hours) are starting points, kept as constants in `backend/app/planning.py`. A replay keeps the stock, demand and POs frozen when the scenario was run and changes only the restart dates.

- **Quality.** Inventory is treated as first-in-first-out unless a lot record says otherwise. Lots are tracked per receipt, not by serial number, and a used lot is traced to products by usage share, not to actual build records. Customer notification is recorded as a decision, not sent. Supplier corrective-action responses are entered by your team, not through the portal.

- **Leadership.** Revenue at risk is a 28-day view at today's prices and product mix, not a forecast of lost sales. A stock count of zero is taken as a stock-out, though the line may have kept running on other stock. The demo's sample history is generated from today's figures and labelled as such; a real deployment builds its own from the first refresh on. Reports are US Letter, English and US dollars.

- **AI assistance.**
  - The assistant works with fixed rules, not a language model, so it only understands the kinds of question listed above, in English. It answers from the app's data; it does not invent figures. To use a hosted model (for example for free-form questions or more natural summaries), the records would have to leave the server, which this app avoids.
  - The late-PO chance comes from each site's delivery history and a few facts about the line. It does not know about carrier delays, holidays or what the supplier says. On the demo data it beats a plain average only slightly, because most sites deliver late at similar rates; check the back-test on real data before relying on it.
  - The suggested response only uses what is on record: an alternate source, stock at another plant, a PO to pull in or a held lot. It does not suggest new suppliers or spot buys. Expedite costs are assumed when unknown.
  - Summaries are written in English and are not reviewed by a person.

- **Team and usability.**
  - Notifications are in the app and in the morning summary. There is no push, Teams or Slack message for a mention.
  - Viewers can read discussions but not write in them.
  - Saved views are personal, not shared with a team.
  - Translations cover the menu, header and team features. Other page text, the status words that come from the server (e.g. "approved"), the morning summary e-mail and PDF reports stay English.
  - Dates and numbers follow the language. Money stays in US dollars.

- **Data and integration.** The ERP stays the master: an imported row replaces what the app holds. A connection's query or file must return every template column, because a missing optional column is imported as empty and overwrites the stored value. Drivers for other databases (e.g. `oracledb` for Oracle, `pyodbc` for SQL Server) are not installed by default; add the one your ERP needs. Schedules use the server's local time. API keys read everything the read-only endpoints offer; there are no per-key scopes.

- **Working with suppliers.** There is no mail server connection: reminders are written as `.eml` files for a relay to send. The ERP stays the master for PO dates, so a portal answer must also be entered in the ERP. Portal access is by link only (no supplier accounts or passwords): anyone holding a live link can answer for that supplier, so links are short-lived, limited in number and revocable. The 2/3/3-day chasing rules are constants in `backend/app/portal.py`.

## Pending and not built

- **SSO extras.** There are no refresh tokens or silent renew, so users sign in again after the token expires. The app has no screen for managing users, because roles come from IdP groups. It has only been tested against the bundled mock IdP and token-level unit tests, not a real tenant.
- **Uploads.** Imports accept CSV and `.xlsx`. Old `.xls`, several sheets in one upload and Excel files with macros are not supported.
- **Integration gaps.** No direct SAP RFC/BAPI or OData connector: SAP is read through a reporting database or a file export. No SFTP or cloud-storage folders (mount them under the import folder instead). The API is read-only, with no webhooks or push to other systems, and no OpenAPI docs page just for `/api/v1` (it is in the app's full OpenAPI). Connection runs are kept indefinitely.
- **Notifications.** The morning summary is written to files. It is not sent by email or posted to Teams or Slack, and there are no instant alerts yet.
- **Supplier profile.** The material-change history shows audited edits made in the app, not changes that arrived through imports.
- **Supplier evaluation gaps.** Weights, bands and review intervals can't be edited in the UI. Actions have no comments thread or attachments (certificates are still tracked as import records, not files). Tolerance can't be set per part.
- **Planning gaps.** Partial capacity is a single percentage, not a per-part allocation. Transfers don't reserve donor stock across scenarios. A lot release isn't tied to a quality disposition record.
- **Leadership gaps.** No PowerPoint version of the report, and reports aren't scheduled or e-mailed: someone downloads them. Exporting a paged table (Supplier Actions, Audit Log) gives the page on screen, not every page. Old figures are kept indefinitely; there is no clean-up. Decision outcomes rely on stock counts, so a plant that imports stock rarely gets more "no data".
- **Team gaps.** No file attachments or reactions on comments, no threads within a discussion, no e-mail or chat notification per mention, no shared team views, and no comments on suppliers or exceptions yet (exceptions keep their own notes). Other page text is not translated. Comment and notification history is kept indefinitely.
- **AI gaps.** Questions are English only and limited to the kinds listed. There is no conversation memory: each question stands alone. Answers and summaries are not saved or audited (they change nothing). The late-PO prediction is not shown on the Parts page or in Daily Exceptions yet, and it doesn't learn from supplier portal answers.
- **Roadmap items:** every section of the feature list is now started.
- **Next, from a practitioner's review:**
  - freight mode, Incoterms, ports and transit variability (expedites still use an assumed 10% cost);
  - currency on prices, with conversion;
  - stock reserved for other orders, in transit between plants and with shelf life;
  - a multi-level BOM;
  - customer allocation priority and late-delivery penalties;
  - writing decisions and portal answers back to the ERP;
  - quality PPM and cost in the supplier scorecard;
  - a live connection to a screening service;
  - OTIF (on time *and* in full) instead of on-time only.
- **Planning gaps.** Safety-stock recommendations are advice: they don't change order quantities or open actions. Stress tests don't include your own plants as targets. A replay has no record of what actually ran short at the plant, so it compares plans, not production records.
- **Supplier gaps.** No reply parsing: an e-mail answer still has to be entered by hand. The portal can't split a line into partial deliveries or change quantities, and it has no attachments or messages to the buyer. Survey answers don't change the lead times or capacities on file; they are advice for the review. The portal is English only.
- **Signal gaps.** No live feed connectors or scheduled pulls, no alert de-duplication across providers, and no automatic expiry of old alerts. Commodity moves don't feed into the shortage-cost comparison.
- **Quality gaps.** No serial-level traceability or build records, so "may contain" is an estimate. There are no attachments (8D reports, photos), and a containment can't yet be started from an incident or a receiving-inspection failure.
- **Chain gaps.** No multi-level BOM, no tier 3, no customer allocation priorities, and region events can't be saved as incidents yet.
- **Typing coverage.** Generated types cover the list endpoints, users, imports and their request bodies. Detail payloads (supplier profile, part projection, incident scenarios, exceptions, summary) are still typed `any` in the UI. Extending `schemas.py` to them is the next step.
- **Browser tests.** They cover the main paths, not every screen state. Incidents, scenarios and decisions are exercised in the browser only through navigation. They are not wired into CI, because there is no CI here yet.

## Licence

MIT. See [LICENSE](LICENSE). All company, supplier, customer and part names in the demo data are made up; any resemblance to real businesses is unintended.
