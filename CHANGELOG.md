# Changelog

## 0.9.3 (2026-12-29)

### Fixed after testing every prompt in the test list (0.9.3)
- CV screening has no city filter by default: every CV is screened and its city shown. Name a city in the request ("Python developers in Lahore", "Karachi only") or tick "Only screen candidates from one city" in HR > Settings to filter.
- IT: "How many laptops are in stock?" lists the IT inventory, and "Create a company email account for Sara Khan" creates the account (filled from her HR record) instead of raising a ticket.
- Calendar: a bare hour ("tomorrow at 11", "at 3") is read as office hours; "Is Sheraz free tomorrow at 11?" checks availability; "Schedule a 30-minute meeting with Sheraz" is titled "Meeting with Sheraz"; "Move that meeting" moves the one just booked; "Cancel the meeting with Sheraz" never picks an unrelated event.
- Email: "Email Huzaifa that ..." writes an email (it used to show the inbox); "... and email him the details" takes the person from the meeting step.
- "Fetch the latest 10 candidate emails" widens its search like screening does; "Find Uzair's CV" also looks through recent attachments by their text.
- Check-in and leave say which sign-in email has no employee record and how to add it.

### Fixed
- "find 5 best python dev from email" (and "any C# developer available", "Select 1 Python Developer for a interview screening") now go to HR CV screening. "dev" is understood as developer, and the role is no longer taken from "for a interview screening".
- CV search in Gmail widens by itself when nothing matches (365 days, then the role words, then any PDF or Word attachment that reads like a CV), and "find in 180 days", "try again" or "yes" after "No CVs found" repeats the search with that window. If nothing is found where you asked, the other CV places are searched too.
- "Find any C# Developer" no longer loops on "Whose CV should I look for?"; the answer to that question is used.
- Auto-reply sorts each email into one case (job application or CV, office question, irrelevant, other) and writes only the reply for that case. A reply that restates the rules ("if your email is ...") is rewritten. Replies are signed with the new "Sign replies as" setting, or the company name, never the login's name.

### Changed: data separation
- Each role sees only its own department tab (plus Hub, Assistant, Approvals, Settings). The IT page is for IT staff; others raise tickets from the Assistant.
- New role "documents": only the Documents team (and admin) can browse the company Drive and open the Documents page. HR keeps employee documents (filing, missing documents, vault, policy acknowledgements), now as tabs of the HR page, and reads CV files for screening.
- The Communications page (company inbox and calendar) is for administrators only.
- A request into another department from the Assistant (HR raising an IT ticket, an employee asking Finance) is approved by an administrator, not the requester. New column approvals.approver_role (migration 0007); the Approvals page shows who requested and who approves.
- Demo seed adds a Documents user.

## 0.9.2: Fixes from the logs (2026-12-29)

Fixed
- Reading files from Google Drive: Excel (.xlsx), Word (.docx) and PowerPoint (.pptx) files are now read (each sheet
  as rows, each slide's text); before, only Google Docs, PDF and text worked and these failed. Reading a folder lists
  what is in it instead of failing. Other types (images, zip files) get a clear message naming the type.
- An email address read from a typed request ("... email sara@mail.com.") kept the sentence's full stop, so the
  onboarding email and payroll enrolment failed. Employee emails are now tidied and checked; an invalid one is asked
  for instead of failing at the email step.

## 0.9.1: Sign-up page (2026-12-25)

Added
- "Create an account" on the sign-in page opens a sign-up form (name, work email, password, the access needed and an
  optional reason). The new account cannot sign in until an administrator approves it in Admin > Users and chooses
  its roles (or rejects it); the person gets an email when approved. Signing in before that says the account is
  waiting for approval. Nobody can ask for admin access.
- Protections: the same answer whether or not the email is already registered (the form does not reveal who has an
  account), the normal password rules, at most 5 sign-up requests an hour from one network, and optional
  `SIGNUP_ALLOWED_DOMAINS` (for example `company.pk`) to accept work emails only. `SIGNUP_ENABLED=false` turns the
  page off.
- Database migration 0006 (two columns on users).
- Finance and Documents pages: tabs for purchase requests (approve, reject, record order, budgets), advances, tax
  invoices, salary certificates, filed documents, missing documents and policy acknowledgements (remind).

## 0.9.0: Document and finance operations (2026-12-18)

Added (Documents agent)
- Auto-filing: attach files and say "File these in Drive". Each file is recognised (invoice, receipt, CV, contract,
  offer letter, policy, CNIC copy, degree, experience letter, photo, bank details) with a confidence and the reason,
  and goes to its folder (Finance/Invoices, HR/CVs, Policies, HR/Employee Documents/<name> ...) after approval. A
  wrong guess is corrected with "File it as a contract". Documents about an employee go on their record.
- Missing documents check: "Which employees haven't submitted their CNIC copy?" (or any required document, or all
  of them). Filed documents and ticked HR checklist items both count.
- Employee document vault: "Show everything we have for Sara Khan": required documents (on file or missing), CV,
  HR letters, policy acknowledgements and Drive files with the person's name, with links.
- Policy acknowledgement: "Send the new leave policy to everyone and track who has read it" emails each employee the
  policy PDF and a personal one-click acknowledgement link (a public page, no sign-in). "Who has read the leave
  policy?" shows who has confirmed; "Remind the rest" sends reminders with fresh links.

Added (Finance agent)
- Purchase requests: "IT needs 3 monitors, about 45,000 each" checks the department's yearly budget (July to June)
  and raises PR-2026-0001. Finance approves (never the person who asked); above the admin limit, over budget or with
  no budget set an administrator approves as well; then "Record the order for PR-2026-0001 from Galaxy Computers".
  Any member of staff can raise and follow their own requests.
- Salary advances and loans: "Bilal wants a 60,000 advance over 6 months" shows the repayment schedule; once
  approved, payroll deducts each instalment automatically and closes the advance after the last one.
- Sales tax invoices: "Make an invoice for Client X, 200,000 plus 18% sales tax" issues INV-2026-0001 as a PDF with
  the value, sales tax and total shown separately, the company NTN and STRN, and the amount in words.
- Salary certificates: "Make salary certificates for all employees for tax year 2027" makes one PDF per employee
  (salary paid and tax deducted, month by month, from approved payroll runs or projected and marked as such) and
  emails each after approval.
- HR > Settings: Finance (NTN, STRN, sales tax rate, budgets, approval limit, advance limits) and Documents panels.

Changed
- Database migration 0005 adds the tables for the above (runs on the next start).
- The fallback reply offers non-finance staff "Purchase requests" instead of nothing from Finance.

## 0.8.0: Hire and onboard in one request (2026-12-17)

Added
- One request can now choose candidates and onboard them end to end, for example "Select 2 Python developers from the
  candidate pool and complete their onboarding end to end ...". Before, the request was split into eight unrelated
  steps that failed. The HR agent now owns the whole job: it shortlists the top candidates from the recruitment
  records (screening the CVs first if there are none; anyone flagged for review is left out), asks you to confirm or
  pick others, asks for each person's salary and joining date, then shows one approval card per person. Approving runs
  the employee record, checklists, company account and email ID, laptop from IT inventory, offer letter and contract
  filled from the Drive templates, policy documents from Drive, the onboarding email with everything attached, an IT
  ticket for the mailbox, payroll and the induction meetings. "Show the onboarding summary" lists the people, pay,
  laptops, documents sent and everything still pending.
- Pay worked out from the offer: gross split into basic, house rent (45% of basic) and utilities (10%), income tax
  from the FBR salaried slabs for tax year 2027 (Finance Act 2026), and net pay. HR > Settings > Payroll has a new
  tax rule (FBR slabs, flat percent or not withheld) and the allowance percentages. A flat percent saved earlier
  still applies.
- IT Helpdesk: laptop inventory and a company directory (page "Inventory and accounts"), with four new it-mcp tools
  (`it_list_assets`, `it_assign_laptop`, `it_list_accounts`, `it_create_account`), all idempotent.
- Sample Drive files: offer letter and employment contract templates (HR/Templates), Code of Conduct and IT
  Acceptable Use Policy (Policies).

Changed
- Payroll tax now uses the FBR slabs by default instead of 0 when no flat percent is set.
- The onboarding email can carry up to 8 attachments (was 5).

Added (language model)
- OpenRouter as the language model provider: set `OPENROUTER_API_KEY` (and `OPENROUTER_MODEL`, default
  `openai/gpt-4o-mini`) instead of `OPENAI_API_KEY`. The same client is used at OpenRouter's address. Models that do
  not support JSON mode are asked for JSON in the prompt instead (answers are validated as always). Errors name the
  provider and the key to check. Settings > Connections shows which provider and model are in use. With both keys
  set, `LLM_PROVIDER` chooses.

## 0.7.1: Test and security maintenance (2026-12-11)

Fixed
- `test_parallel_reads_against_real_servers` failed on slower or 2-core machines: it timed the parallel path through
  the full gateway (checks, database logging, first MCP connection) against bare, already-connected MCP calls. Both
  paths now go through the gateway after a warm-up, best of three runs. Against local servers each call is mostly
  client-side CPU (opening the MCP session), which threads cannot overlap, so the test now checks results, order and
  that parallel costs no more than one by one; the speed-up itself is proven with I/O-bound calls in
  `test_perf_units.test_run_parallel_keeps_order_and_runs_concurrently`.
- Assistant page: the message box now stays at the bottom of the window and only the messages scroll. The panel
  could grow taller than a short or zoomed window (fixed 32rem minimum), and each reply scrolled the whole page
  (`scrollIntoView`). It now fits the window (`100dvh`) and scrolls only the message list; covered by a new
  browser test on a 1280 x 620 window.
- Assistant answers written in Markdown (**bold**, bullet and numbered lists, headings, `code`, links) now show
  as formatted text instead of raw `**` marks. New `components/ui/RichText.tsx` builds React elements and never
  uses innerHTML, so text from a CV, email or document cannot inject HTML; only http(s) and mailto links become
  links. Approval cards still show the exact text that will be sent. Covered by a new browser test.
- Assistant: answering a follow-up question no longer repeats words ("payroll entry for Ahmed" + "Ahmed Raza, ..."
  gave "Ahmed Ahmed Raza"); `orchestrator.join_answer` drops the overlap.
- Assistant: when a step fails, a following email step that would send its result ("find X's CV ... and email
  it to Y") is skipped with a note instead of asking for a recipient with nothing to send.
- Chat formatting also shows Markdown tables (used by the Documents agent for figures).
- Checked end to end in demo mode: all 25 standard prompts (CV/HR, Documents, Documents + Email, Finance file
  analysis, IT, Onboarding) answer without errors; approved actions ran (emails, IT tickets, onboarding with
  payroll, IT ticket, welcome email and 6 induction meetings; WhatsApp reported "not connected" as expected).
- HR screening browser test no longer breaks when a candidate already has a card from an earlier screening.
- Email to a name ("email it to Huzaifa"): the Email agent looks the name up in AgentsMind's records (users,
  employees, candidates) and in the From headers of the mailbox. One match goes on the approval card as
  "Recipient found: Name <address>, found in ..." with a warning to check it; several matches become a question
  with one button per person; no match asks for the address and says where it looked. Nothing is sent without
  approval, and text inside emails is never used as an address. `find_contacts` returns every match with its source.
- bandit B310 on the external-systems health check (a fixed `http://127.0.0.1` URL) is marked as reviewed.

Security
- pypdf 6.21.2 -> 6.21.4 (CVE-2026-119203 to 119209).
- orjson PYSEC-2026-4403 to 4406: no fixed release exists; not reachable from AgentsMind (see docs/SECURITY.md).
  Accepted in `scripts/quality.py` with the reason, to be dropped when a fix ships.

Not changed
- Each MCP call still opens a new MCP session (about 40 ms of client CPU). Reusing sessions would make every tool call
  faster and let parallel reads gain on local servers too; left for a later version.

## 0.7.0: Performance and testing; Google sign-in recovery (2026-11-14)

Added
- **Profiling** (`backend/agentsmind/perf.py`): latency and token usage per LLM model, gateway tool, MCP call,
  agent and turn (count, errors, avg/p50/p95/max, prompt/completion tokens, cache hits). Every assistant reply
  stores its own profile in `Message.meta["perf"]` and returns it as `perf`. Admin API: `GET /api/admin/perf`,
  `GET /api/admin/perf/turns`, `POST /api/admin/perf/reset`. `scripts/profile_turns.py` prints a per-prompt table.
- **Caching:** read-only MCP results (`MCP_CACHE_SECONDS`, per-tool lifetimes, cleared per server on any write,
  keyed on URL + token hash); temperature-0 LLM answers (`LLM_CACHE_SECONDS`; invalid JSON is never cached);
  compiled LangGraph agent graphs (compiled once instead of every turn); one reused OpenAI client (warm HTTP pool).
- **Parallel tool calls:** `gateway.call_tools_parallel` / `ctx.read_many` run independent reads at once (network
  on worker threads, all database work on the request thread). CV screening reads Gmail attachments, CV-folder and
  Drive CVs in parallel and scores CV rubrics in parallel (`PARALLEL_WORKERS`), order and ranking unchanged.
- **Prompt trimming:** prompts over `LLM_MAX_INPUT_TOKENS` lose the middle of their longest message (system rules
  trimmed last); JSON schemas are sent without titles; optional `LLM_MAX_OUTPUT_TOKENS`.
- **Admin > Performance tab** in the web app: turns, LLM calls, tokens and tool calls; MCP and LLM cache hit rates;
  every operation with avg / p50 / p95 / max and tokens (filter by kind); the last 25 turns with their own profile;
  auto refresh and Reset. The Assistant header shows the last reply's time, LLM calls, tokens, tools and cache hits.
- **Tests:** 67 new unit and integration tests (perf utilities, LLM cache/usage/trimming, MCP cache and
  invalidation, parallel gateway checks and logging, admin perf API, graph reuse, parallel screening, live
  finance-mcp/it-mcp cache and parallel reads, revoked Google sign-in).

Fixed
- **Google Calendar and Drive "not connected":** an expired or revoked Google sign-in (`invalid_grant`) raised
  `RefreshError`, which crashed calendar-mcp at startup and failed every Drive call. It is now caught: the token is
  moved aside, the servers keep running, `status()` reports `needs_reauth` with the reason and a fix, the launcher
  re-runs the sign-in, and a temporary network error no longer counts as revoked. Token writes are atomic.
- **Clarifying answers were glued onto the request** (e.g. "Operations" ended up in the ticket description, and
  an email body question was asked twice): the agent `State` did not declare `ask`, so LangGraph dropped it.
- **"Export it as PDF" on an attached file failed** with `KeyError: 'path'`: `attachments.save()` now returns the
  same shape as `load()` (the upload API still does not show server paths).
- **Leave requests went to the calendar agent** when they mentioned an event ("casual leave ... for a family
  event"): explicit leave phrases now score for HR.
- **New-joiner sheet rows had no Employee ID:** the code is assigned when the workflow runs, so the row now uses
  the `{{employee.code}}` placeholder.
- Stale test expectations (finance-mcp now has payroll tools; workspace-mcp tool list; the fourth sample CV), which
  had kept the whole MCP integration suite from running.

## 0.6.0: HR ecosystem, real connections, launchers (2026-10-30)

Added
- **Launchers:** `main.py` / `Start-AgentsMind.bat` set up and run everything in one window (venv, packages,
  .env, migrations, web build, Google sign-in once, supervision, Ctrl+C stops all); `external_systems/main.py` /
  `Start-External-Systems.bat` run the Finance Portal and IT Helpdesk separately; `Stop-AgentsMind.bat`.
- **Gmail by app password** (IMAP/SMTP) with attachments, CV attachment search and text extraction (PDF, Word).
- **Google Sheets** (Sheets API v4) and **Excel** (openpyxl) read/append/update tools; **Drive upload**
  (drive.file); **WhatsApp** through Twilio; local **CV folders**; `connections_status`.
- **Finance Portal payroll tools** for HR: `payroll_enroll_employee`, `payroll_end_employment`, `payroll_record_payment`.
- **HR system of record** (migration 0004): employees, onboarding/induction/compliance/separation checklists,
  letters, attendance, leave, separations with final settlement, payroll runs, job openings, HR settings, sheet registry.
- **Letters** in Word and PDF: offer, contract, welcome, conduct, resignation acceptance, final settlement,
  experience; custom Word templates with placeholders.
- **HR workflows:** one approval card runs a whole bundle of steps through the gateway, each idempotent and
  logged; failed steps can be retried from the checklist.
- **HR agent** rewritten: recruitment (Gmail/folders/Drive, Karachi filter), offers, onboarding, induction,
  separation, settlement, attendance (incl. self check-in), leave (self-service), payroll, compliance,
  reports with Excel export, the HR's own sheets; HR-only actions checked in code.
- **Orchestrator:** the model plans multi-part or ambiguous requests (validated), rules keep clear-cut ones.
- **Web app:** HR workspace with nine tabs, Settings > Connections with Google sign-in, My attendance and leave.

Changed
- `DEMO_MODE=false` by default: no sample users, inbox, Drive or calendar; existing sample records are removed
  once (`scripts/demo_data.py`, `external_systems/demo_cleanup.py`). Without Google the calendar is a local
  calendar (no invitations) instead of the sandbox.
- `scripts/seed.py` adds demo users only with `--demo`.

Not verified in this session
- The Twilio, Google Sheets and Gmail IMAP/SMTP endpoints could not be re-read from their documentation pages
  here; they follow the stable published APIs (see docs/API_VERIFICATION.md) and are exercised live on the laptop.


All notable changes, by phase. Each phase lives on its own `phase/<n>-<name>` branch
and is merged into `main` by the project owner after the phase gate.

## Phase 5: Quality and documentation, branch `phase/5-quality`

### Added
- `scripts/quality.py` runs four checks:
  - coverage report: at least 60% combined over every suite. The bar was set after the first Windows run measured 55.6% for the backend suite alone;
  - bandit, medium and high severity;
  - `scripts/secrets_scan.py`, over the working tree and the full git history;
  - pip-audit on the installed packages.

  The tools are pinned in `requirements/quality.txt`: bandit 1.9.4, pip-audit 2.10.1, coverage 7.16.2, pytest-cov 7.1.0.
- The gate runs every Python suite with coverage, then the quality checks.
- Documentation:
  - `README.md` (rewritten): quick start, checks, layout, status.
  - New docs: `ARCHITECTURE.md` (diagrams), `SECURITY.md` (threat model, controls, honest limits), `USER_MANUAL.md` (by role), `DEPLOYMENT.md` (install, configure, Google and OpenAI, backups, upgrade), `DEMO_SCRIPT.md` (the 10 acceptance scenarios, each with its test) and `HISTORY_PURGE.md`.
- The AgentsMind logo (`assets/brand/logo.png`, converted from the supplied artwork) appears in the app shell, on the sign-in pages and as the favicon.
  - `scripts/brand/make_brand_assets.py` turns the background into transparency.
  - It writes the mark and the full lock-up, inked for each theme, to `frontend/public/brand/`.

### Security updates (from the first pip-audit run on Windows)
- pip-audit reported 74 known vulnerabilities in 6 packages. Pins were raised to the fixed versions:
  - fastapi 0.143.1 and starlette 1.7.0;
  - PyJWT 2.15.0;
  - python-multipart 0.0.32;
  - langgraph 1.2.12 with langgraph-sdk 0.4.6 (CVE-2026-118667);
  - pypdf 6.21.2 (released 8 days ago, accepted because it is a security fix).
- `setup.ps1` replaces the venv's old setuptools with 84.1.0.
- The same starlette, PyJWT, python-multipart and mcp 2.3.0 combination already passes the MCP server tests in the cloud workspace.

### Changed
- `setup.ps1` installs the full runtime set (`requirements/servers.txt`) and builds the web app when Node.js is present.
- `FYP_FINAL/logs/orchestrator.log` is no longer tracked. Its old copies, and `fyp_data.db`, stay in history until the owner runs the purge.
- `pyproject.toml`: version 0.5.0; pytest testpaths cover every suite; coverage and bandit configuration added.

## Phase 4: Web app, branch `phase/4-ui`

### Added
- **AgentsMind web app** (`frontend/`, see `docs/FRONTEND.md`): React 19, TypeScript, Vite 8, Tailwind 4 tokens, Radix UI, TanStack Query, Lucide icons and self-hosted IBM Plex Sans.
  - Screens: sign-in with forgot and reset password, Hub, Assistant, Approvals, HR, IT, Finance, Documents, Communications, Admin, Settings, plus 403 and 404 pages.
  - Assistant streams progress over Server-Sent Events and renders every card kind. Approval cards show exact details, warnings and conflicts; destructive ones need the typed name; results show read-back and links.
  - Light and dark themes from one token set; WCAG AA contrast for every pair (`frontend/scripts/contrast.mjs`).
  - Every data-changing form sends an `Idempotency-Key` and blocks double submits.
  - Documents: compare two files through the queued Documents agent. Finance: CSV download with spreadsheet-formula neutralising.
- **Workspace APIs** for the new screens, all through the tool gateway and MCP:
  - `/api/documents/*`: list, search, read, summarise.
  - `/api/communications/inbox` (with suspicious-message flags) and `/api/communications/send` (direct approval, idempotent).
  - `/api/calendar/events`: list, create with read-back, cancel with confirmation; plus `/api/calendar/availability`.
  - `/api/admin/audit`.
- The core API serves the built app from `frontend/dist`, so the whole product runs on one port. Responses carry `Content-Security-Policy` (except Swagger UI) and `X-Frame-Options: DENY`.
- **Playwright end-to-end suites** (`frontend/e2e`): sign-in and RBAC, calendar by prompt, clarification, hostile email, fallback, IT complaint to the confirmation page, Finance add and typed-name delete, HR screening, Documents summary, suspicious inbox mail, and design rules (no emoji, gradients or blur; labelled inputs; named buttons) on every page in both themes.
- `tests/backend/test_ui_workspace_apis.py`.
- The gate builds the frontend (npm install, tsc, vite build, contrast), then runs Playwright against the live sandbox system.

### Changed
- Agent-run actions (summarise, extract, compare, interview questions, policy answers) now delimit document and CV text as untrusted before it enters a prompt. The text is cut to the prompt's limit first, so the closing marker always survives.

### Removed
- **The Streamlit UI**: `FYP_FINAL/ui/`, `FYP_FINAL/main.py`, `run.bat`, `run.ps1`, `.streamlit/`, the Streamlit devcontainer, `runtime.txt`, and `streamlit` from the requirements.
  - The root `requirements.txt` now points at the pinned sets in `requirements/`.
  - Self-registration is intentionally not carried over; admins create accounts.

## Phase 3: Agents, calendar, Gmail and Drive, branch `phase/3-agents-calendar`

### Added
- **calendar-mcp** (`mcp_servers/calendar_mcp`, port 8103): `calendar_list_events`, `calendar_check_availability`, `calendar_create_event`, `calendar_update_event`, `calendar_cancel_event`, with typed inputs and outputs, annotations, idempotency keys and pagination.
  - Google backend: Calendar API v3, primary calendar. Free/busy uses freebusy.query. Created events are read back (`verified`). An optional Meet link uses `conferenceDataVersion=1`. The event id comes from the idempotency key, so a replay never creates a duplicate.
  - Sandbox backend: a local SQLite calendar, labeled Simulated, with a synthetic seed (`python -m mcp_servers.calendar_mcp.seed`).
- **workspace-mcp** (`mcp_servers/workspace_mcp`, port 8104): the hardened replacement for the legacy tool server.
  - Tools: `gmail_read_inbox`, `gmail_send_email`, `drive_list_files`, `drive_search`, `drive_read_file`, `queue_stats`, `agent_status`.
  - Gmail API v1 and Drive API v3 with one shared OAuth consent. Results with email and file text are marked untrusted.
  - `gmail_send_email` refuses multi-line headers and is idempotent through a send ledger.
  - Sandbox: a synthetic inbox (with one hostile email) and a synthetic Drive (policies, a job description and three CVs, one of them hostile) in `sandbox_data/`. Sending writes to a local outbox and is never delivered.
- **Google OAuth** (`mcp_servers/google_common.py`, `scripts/google_oauth.py`):
  - Narrowest scopes: `calendar.events.owned`, `calendar.freebusy`, `gmail.readonly`, `gmail.send`, `drive.readonly`.
  - The token is stored only encrypted (Fernet) in `data/google_token.enc`.
  - `CALENDAR_MODE` and `WORKSPACE_MODE` are `auto`, `sandbox` or `google`.
- **Assistant** (`backend/agentsmind/assistant/`, see `docs/ASSISTANT.md`):
  - Orchestrator: deterministic multi-step planning, clarifying questions carried across messages, optional LLM routing limited to a fixed agent list, a fallback card, and role checks in code before each step.
  - Six agents (Calendar, IT, Finance, Email, Documents, HR), each an explicit LangGraph graph: understand, gather (read tools only), propose (approval node), respond, clarify, and an error edge to `fail`.
  - Calendar by prompt: time zone-aware parsing in code, free/busy check, conflict warnings, free-slot suggestions, Meet links, and move and cancel by description.
  - Cards (`text`, `result`, `clarify`, `approval`, `error`, `denied`, `fallback`) with `simulated` and `untrusted` flags. Approval responses include a plain-language result and links.
  - API: `POST /api/assistant/messages` (JSON), `POST /api/assistant/messages/stream` (Server-Sent Events), conversations. Every step is stored in `agent_runs` and linked to its approvals.
- **CV screening** (`assistant/screening.py`):
  - A rubric score (model, or a labeled deterministic stand-in) and an independent keyword check, weighted in code.
  - "Needs human review" on disagreement (25 points or more), suspected injection, invented evidence, or a model failure.
  - Protected attributes are removed before the rubric step.
  - HR candidates board API: `/api/hr/candidates`. Moving a candidate between stages is a human action and is audited.
- **Untrusted input handling** (`agents/untrusted.py`): random-id delimiting, marker neutralisation, and injection detection.
- **OpenAI client** (`agents/llm.py`): used when `OPENAI_API_KEY` is set. JSON mode with Pydantic validation and one repair retry; clear `LLMError` messages. Models never do arithmetic: totals, scores and dates are computed in code.
- `GET /api/internal/status`: queue and agent counts for workspace-mcp, protected by `WORKSPACE_MCP_TOKEN`.
- Migration `0003_cv_details` (`cv_records.details`, `candidates.source_ref`).
- Tests:
  - `tests/mcp_servers_tests` (both new servers as real processes; Google backends with a fake client).
  - `tests/assistant` (agents, orchestrator, screening; 50 tests).
  - `tests/backend/test_assistant_api.py` (prompt to approval to read-back, hostile email, screening to board, SSE, RBAC denial audit, LLM failure).
- Docs: `docs/ASSISTANT.md`, plus updated `docs/MCP_TOOLS.md` and `docs/API_VERIFICATION.md`.

### Changed
- Pins: `langgraph==1.1.0` and `openai==2.35.1` (backend); `google-api-python-client==2.196.0`, `google-auth==2.53.0`, `google-auth-oauthlib==1.3.1`, `cryptography==50.0.1` and `pypdf==6.17.0` (`requirements/servers.txt`).
- `run_all.ps1`, `.env.example`, `env_setup.py` and the MCP smoke script now cover the four MCP servers.
- The phase gate runs the new test suites and live assistant checks. It always forces sandbox calendar and mail.

### Legacy fixes, each flipping a pinned test (see ledger)
- The legacy orchestrator no longer sends email by itself. It returns a draft and points to the approval flow.
- The legacy auto-reply no longer tells every "MERN" applicant they are shortlisted, and no longer mails provider errors to senders.
- Legacy SMTP falls back to the second port only when the first never connected, so a message is never sent twice.
- Legacy CV screening: CV text is delimited, model JSON is validated, and errors or injection give "Needs human review" instead of a silent 0 or 100.

## Phase 2: External systems and MCP, branch `phase/2-portals-mcp`

### Added
- **AgentsMind Finance Portal** (`external_systems/finance_portal`): its own FastAPI app, SQLite database, staff sign-in (Argon2id, lockout after 5 failures), and REST API.
  - People CRUD with search, filters, sorting, pagination and CSV export (spreadsheet formulas are neutralised in the export).
  - Payment records per person, one per month.
  - Money is stored as integer minor units, so SQL totals are exact.
  - `GET /api/v1/summary` computes headcount and payroll in SQL.
  - Duplicate emails return 409. An `Idempotency-Key` makes a repeated create return the original record.
  - Data changes are audited in `audit_events`.
  - Web screens: sign-in, people list with stats, add, edit, detail with payments, delete confirmation (type the full name), and payments list. Forms validate inline, carry a CSRF token, and are protected against double submit (form key plus a disabled button).
  - The API needs `X-API-Key`.
- **AgentsMind IT Helpdesk** (`external_systems/it_portal`): its own app, database and API.
  - Public complaint form, with an optional attachment: 5 MB limit, type checked by magic bytes (PDF, PNG, JPEG, text), sanitised name, stored under a random filename.
  - Dedicated "Complaint submitted" screen showing the ticket number (ITK-000123), summary, expected response time and a "Track this ticket" link. The confirmation and tracking pages need the private tracking token.
  - Staff screens: ticket list with filters and sorting, ticket detail with the status workflow (open, in progress, resolved, closed; resolved can be reopened; closed is final), assignee, comments and internal notes, and SLA due time (urgent 4 h, high 8 h, medium 24 h, low 72 h).
  - Tickets created through the API carry `source=agentsmind` and return confirmation and tracking links.
- Both portals share one visual language (`external_systems/portal_common`): light and dark design tokens, a theme toggle that is remembered, no emoji, and 403, 404 and 500 pages that say what to do next.
- **MCP servers** on `mcp==2.3.0`: `mcp_servers/finance_mcp` (8 tools) and `mcp_servers/it_mcp` (5 tools), with typed Pydantic inputs and outputs, read/write/destructive annotations, descriptions written for an LLM, and idempotency keys on create, update and delete. Security and timeouts are described in `docs/MCP_TOOLS.md`.
- **Core MCP client** (`backend/agentsmind/mcp/client.py`): routes the 13 tools through the gateway. Reads retry with backoff, writes pass the approval's idempotency key, and a wrong token is reported as `unauthorized`.
- **Workspace APIs** (`/api/finance/*`, `/api/it/*`) for the UI. They go through the gateway too; the user's own form submissions are recorded as direct approvals, and deletes need `confirm` plus the exact name.
- **Row-level scoping in the gateway**: users outside IT only list, open and comment on their own tickets.
- `GET /api/admin/mcp`: for each MCP server, shows whether it is configured and reachable, its tools, and latency.
- `scripts/env_setup.py`: creates or completes `.env` with random secrets and never overwrites existing values. `scripts/win/run_all.ps1` and `stop_all.ps1` start and stop the whole system, and `scripts/smoke/mcp_smoke.py` checks the MCP servers. Both portals have seed scripts.
- Tests:
  - `tests/portals` (Finance and IT portals: API, web, uploads, workflow, idempotency, SQL total).
  - `tests/backend/test_mcp_integration.py` (real portal and MCP processes: token required, schemas and annotations, approval flow, no duplicates on retry, payroll equals SQL, HR denied, IT confirmation screen, ticket scoping).

### Changed
- Dependency pins: `fastapi==0.118.2`, `starlette==0.48.0`, `pydantic==2.12.0` (mcp 2.3.0 needs pydantic 2.12 or later; FastAPI 0.118.1 added Pydantic 2.12 support), plus `mcp==2.3.0` and `httpx2==2.13.1`. `requirements/portals.txt` adds Jinja2 and itsdangerous.
- The catalog now opens `it_list_tickets` and `it_get_ticket` to all staff, scoped by the gateway.

### Legacy fixes, each flipping a pinned test
- `FYP_FINAL/mcp_server/server.py`:
  - Every request needs `Authorization: Bearer $FYP_MCP_TOKEN`.
  - The server does not start without a token of 24 or more characters.
  - No CORS headers are sent, and OPTIONS returns 405.
  - `gmail_send_email` reports failures.
  - `gmail_read_inbox` passes `max_emails` and `unread_only` through.
  - The Streamlit UI now shows the server's real running state.
- `FYP_FINAL/tools/gmail_read.py`: supports `unseen_only`.

## Phase 1b: Queue, RBAC, tool gateway, wrapped legacy agents, branch `phase/1b-queue-rbac-agents`

### Added
- Persistent work queue `agentsmind.queue` (`QUEUE_BACKEND=db|memory`):
  - Each task is leased by one worker, with an owner token. Only that owner can acknowledge or fail it, so a late answer from a presumed-dead worker is ignored.
  - Failed tasks retry with exponential backoff (2, 4, 8 seconds and so on, up to 5 minutes).
  - After `QUEUE_MAX_ATTEMPTS`, a task moves to a dead-letter state. An admin can send it back to the queue.
  - Idempotency keys stop the same request from being queued twice.
  - Each handler gets a stable `effect_key`, so retries cannot repeat side effects.
  - Migration `0002_queue_tasks` adds the table, plus `agent_runs.action`, `meta` and `task_id`.
- Worker process: `python -m agentsmind.queue.worker` (Windows: `scripts/win/run_worker.ps1`). It extends its lease while a task runs and stops cleanly on Ctrl+C.
- Departments and RBAC (`agentsmind.rbac`): HR, IT, Finance, Documents and Communications, each with the roles that may open it. `GET /api/departments` lists all five, with access and a reason when denied. `GET /api/departments/{slug}` returns 403 when forbidden and writes the denial to the audit log.
- Tool catalog and per-agent allow-lists (`agents/catalog.py`): every tool from the spec is listed with its server, risk level (read, write or destructive) and the roles that may use it.
- Tool gateway (`agents/gateway.py`), the only path from an agent to a tool. It refuses a tool that is unknown, not on the agent's allow-list, or not allowed for the user's role, and records the refusal in `tool_calls` and `audit_logs`. Write and destructive tools first create an approval and do not run until it is approved. On approval, the gateway runs exactly the stored arguments once, with the approval's idempotency key. Tool inputs are redacted in the log.
- Approvals API: `GET /api/approvals` (own requests; admins see all), plus `POST /api/approvals/{id}/approve` and `POST /api/approvals/{id}/reject`. Destructive actions also need `confirm=true`, and the 400 response states exactly what will be changed.
- Agent runs API: `GET /api/agents` lists the agents the user may use. `POST /api/agents/{agent}/runs` (with an optional `Idempotency-Key` header) validates the inputs and queues the run; `GET /api/agents/runs/{id}` returns it, and only to its owner.
- Legacy agents wrapped (`agents/ported.py` and `agents/registry.py`): the HR (interview questions, onboarding checklist, policy answer, job description), IT (troubleshoot) and Documents (summarize, extract, compare) prompts are ported unchanged, with no database, ChromaDB or environment side effects and no emoji. `tests/characterization/test_ported_prompts.py` checks that the legacy and ported prompts are identical.
- Sandbox LLM: until Phase 3, every model answer is labeled `[Simulated]` and the run has `simulated=true`.
- Admin endpoints: `GET /api/admin/queue` (stats), `GET /api/admin/queue/tasks`, `POST /api/admin/queue/tasks/{id}/retry`, and `GET /api/admin/tool-calls`.

### Legacy fixes (FYP_FINAL), each flipping a pinned test
- `config.py`: no default passwords; an unknown role now gets the Assistant tab and the general agent only; the `Assistant` role is limited to general, email and inbox agents.
- `database/sqlite_db.py`: empty passwords are refused, and accounts without a configured password are never created or accepted.
- `ui/auth_pages.py`: removed the "Demo accounts" hint from the login page.
- `auth/otp_service.py`: codes now use `secrets`, and the on-screen code fallback is off by default.
- `message_queue/queue.py`: `consume()` marks messages in flight. Use `ack()` to confirm; anything not acknowledged is delivered again after the visibility timeout.
- `Orchestrator/orchestrator_brain.py`: the shared singleton is removed. `new_orchestrator()` gives each caller its own instance, and the Streamlit UI keeps one per session.

### Fixed
- The worker task-handler registry moved to `queue/registry.py`. With the registry inside `worker.py`, running the worker as `python -m ...worker` would have created a second, empty copy of it.

## Phase 1a: Foundation (layout, settings, database, migrations, auth), branch `phase/1a-foundation`

### Added
- `backend/agentsmind/`: new FastAPI core, separate from the legacy `FYP_FINAL/` app (which is unchanged in 1a).
  - `settings.py`: typed settings (pydantic-settings). `JWT_SECRET` is required (32+ characters). Timezone is validated (default `Asia/Karachi`).
  - `log_config.py`: JSON logs with a request id, plus automatic redaction of password, token, secret and key fields.
  - `GET /health`: checks the database and returns 503 when it is down.
  - Auth API under `/api/auth`: login, refresh (rotating opaque tokens with reuse detection), logout, me, password change, forgot and reset.
  - Admin API under `/api/admin`: list and create users, unlock a user, and the sandbox mail outbox.
  - `require_roles()` dependency that enforces roles on the server. Denials return 403 and are written to `audit_logs`.
- Security behaviour:
  - Argon2id password hashing.
  - Password policy: 12+ characters, not a common password, not repetitive, and must not contain the email name.
  - Lockout: 5 failed sign-ins lock the account for 15 minutes (both configurable). An admin can unlock.
  - Login errors are generic, and unknown emails take the same time as known ones (no account enumeration).
  - Password change and reset sign out all other sessions, and access tokens issued before the change stop working.
  - Reset codes are random, stored as SHA-256 hashes, single-use, and expire after 30 minutes. They are delivered through the sandbox outbox (`simulated=true`) until the Gmail API mailer lands in Phase 3.
  - No default passwords. The first admin comes only from `AGENTSMIND_ADMIN_EMAIL` and `AGENTSMIND_ADMIN_PASSWORD`, and the policy also applies to it.
- Database: SQLAlchemy 2 models for users, roles, user_roles, refresh_tokens, password_reset_tokens, outbound_emails, audit_logs, conversations, messages, agent_runs, approvals, tool_calls, documents, candidates and cv_records. Datetimes are always timezone-aware UTC, including on SQLite.
- Alembic (`alembic.ini`, `db/migrations`) with migration `0001_initial`. A test checks that the migrations match the models (no drift) and that downgrade and upgrade both work.
- `scripts/seed.py`: synthetic demo users (one per department role) and candidates. Passwords are random, printed once, and saved to the gitignored `data/seed_credentials.txt`. Safe to re-run.
- Windows, no-Docker path: `scripts/win/setup.ps1`, `scripts/win/run_backend.ps1`, and the phase-gate runner `scripts/win/agentsmind-gate.ps1`.
- Exact dependency pins in `requirements/backend.txt`, `requirements/dev.txt` and `requirements/postgres.txt` (optional PostgreSQL driver).
- Root `.gitignore` covering secrets, `data/`, `*.db`, logs, `FYP_FINAL/database/fyp_data.db` and `FYP_FINAL/logs/`.
- `tests/backend/`: auth, RBAC, health, settings, migrations, seed and unit tests.

### Fixed (from gate run 2026-10-28 22:41)
- Windows: `zoneinfo` had no time zone data (`TIMEZONE 'Asia/Karachi' is not a valid IANA time zone`), which failed setup, 27 backend tests and the API start. Added `tzdata==2024.2`.

### Changed
- `tests/characterization/conftest.py` now points the legacy database at a temp file, so tests never write to `FYP_FINAL/database/fyp_data.db`.

### Not in 1a (planned)
- Persistent DB queue, per-department RBAC routes, and wrapping the legacy agents: Phase 1b.
- docker-compose: Phase 1b (optional; the Windows no-Docker path is the primary run path).

### legacy_bug ledger
Every `legacy_bug` characterization test is flipped on purpose in the phase that replaces the behaviour, and recorded here.

| Test | Legacy behaviour pinned | Replaced by | Flip planned in | Status |
|---|---|---|---|---|
| test_default_demo_passwords_exist_when_env_not_set | default `admin123`-style passwords | new auth: no defaults, env-only first admin (`test_no_users_and_no_admin_env_fails_clearly`) | 1b, when legacy login is routed to the new auth | flipped in 1b -> test_no_default_passwords_when_env_not_set, test_legacy_login_refuses_empty_and_unset_passwords |
| test_unknown_role_has_unrestricted_agents | fail-open role allow-list | `require_roles` (server-side) | 1b | flipped in 1b -> test_unknown_role_gets_general_agent_only (also test_unknown_role_sees_everything -> test_unknown_role_sees_only_assistant) |
| test_assistant_role_can_reach_finance_and_hr_agents | over-broad role | per-agent allow-lists | 1b | flipped in 1b -> test_assistant_role_limited_to_email_and_inbox |
| test_consume_is_destructive_no_ack_no_redelivery | lossy in-memory queue | DB queue with ack and retry | 1b | flipped in 1b -> test_unacked_message_is_redelivered_and_ack_is_final |
| test_orchestrator_is_a_process_wide_singleton_with_per_request_state | shared request state | per-request orchestrator | 1b | flipped in 1b -> test_each_caller_gets_its_own_orchestrator |
| test_otp_uses_non_crypto_random_and_dev_fallback_on_by_default | weak OTP, code shown on screen | hashed single-use reset codes plus sandbox outbox (`test_forgot_password_no_enumeration_and_sandbox_outbox`) | 1b | flipped in 1b -> test_otp_uses_secrets_and_dev_fallback_is_off_by_default |
| test_no_auth_and_wildcard_cors | open tool server | authenticated MCP servers | 2 | flipped in 2 -> test_token_required_and_no_cors, test_server_refuses_to_start_without_token |
| test_gmail_send_reports_success_even_when_send_failed | false success | typed MCP results | 2 | flipped in 2 -> test_gmail_send_reports_failure_when_send_failed |
| test_gmail_read_inbox_ignores_its_parameters | ignored params | typed MCP inputs | 2 | flipped in 2 -> test_gmail_read_inbox_passes_its_parameters |
| test_email_is_sent_without_approval_when_address_in_prompt | no approval gate | approval gate | 3 | flipped in 3 -> test_email_is_not_sent_without_approval_even_with_address (new path: tests/backend/test_assistant_api.py::test_send_email_after_approval_is_idempotent) |
| test_auto_reply_hardcodes_shortlist_for_any_mern_email | hard-coded auto reply | "Suggest reply" with approval | 3 | flipped in 3 -> test_auto_reply_never_claims_shortlisting (new path: Email agent "draft replies", one approval card each) |
| test_smtp_fallback_can_send_twice | duplicate send | Gmail API plus idempotency | 3 | flipped in 3 -> test_smtp_does_not_retry_after_possible_delivery, test_smtp_falls_back_only_when_never_connected (new path: workspace-mcp send ledger, test_send_is_idempotent_and_never_delivered) |
| test_hostile_cv_text_is_inlined_undelimited | prompt injection | delimited input plus schema validation | 3 | flipped in 3 -> test_hostile_cv_is_delimited_and_flagged, test_malformed_model_json_needs_review (new path: tests/assistant/test_screening.py) |
| test_llm_error_silently_rejects_candidate | silent rejection | "needs human review" | 3 | flipped in 3 -> test_llm_error_needs_human_review (new path: test_llm_failure_falls_back_and_flags) |
| test_payroll_question_routes_to_hr_not_finance | misrouting | new orchestrator | 3 | retired in 3: the legacy keyword router is replaced, not patched; pinned instead by tests/assistant/test_orchestrator_and_agents.py::test_routing (payroll -> finance). The legacy router is deleted with Streamlit in Phase 4 |
| test_no_calendar_agent_exists | no calendar | Calendar agent | 3 | retired in 3: replaced by the Calendar agent; pinned by test_routing (scheduling -> calendar) and tests/assistant/test_calendar_agent.py |

## Phase 0: Audit, branch `phase/0-audit`
- `docs/AUDIT_REPORT.md` and 51 characterization tests in `tests/characterization/`. No application code changed.
