# Architecture

## Scope

Build a self-hosted job-search and application tracker. It refreshes profile evidence as your projects and qualifications change, monitors configured job sources, and alerts you on Telegram when a new posting fits your preferences. Pasted postings enter the same assessment workflow. You decide whether to draft a resume, review each version, and approve the final version before the app records an application.

- Run open-source LangGraph `StateGraph`, PostgreSQL, evals, logs, and traces on infrastructure we control. Model inference is hosted on OpenCode Go because a small home server cannot serve a model, so prompts, including profile evidence and postings, leave the machine.
- A local CLI works with cached postings and profile evidence. Telegram accepts pasted postings, preference updates, decisions, and revision feedback. It sends job alerts, assessments, and history. Telegram long polling, GitHub refreshes, and live job feeds need outbound HTTPS. [Telegram Bot API](https://core.telegram.org/bots/api#getupdates)
- The application date is the generation date of the **approved** resume version. Save approval time separately. Employer submission happens separately.

## Profile updates and grounding

Use **structured facts plus retrieval**. Degrees, certifications, employment dates, and project summaries belong in typed records. Use PostgreSQL full-text search for narrative evidence such as READMEs and portfolio write-ups. Supplying the relevant excerpts to the model is RAG. Add a local vector index if retrieval evals show that keyword search regularly misses relevant evidence. [PostgreSQL full-text search](https://www.postgresql.org/docs/current/textsearch-intro.html)

| Source | How changes reach the app |
| --- | --- |
| Local profile repository | Configure a private profile directory. Discover new or edited project notes, certifications, and education records under known paths. A new project entry is picked up on the next scan without a code change. |
| Public GitHub projects | Discover public projects for configured accounts or organizations within the configured scope. Check their revisions and refresh changed READMEs or project metadata. Save the source commit with the evidence. Use webhooks where available, or scheduled conditional requests for an outbound-only host. [GitHub REST API guidance](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api) |
| LinkedIn profile | Import selected records from your own data export when you add it to the profile repository. The app detects the new file. [LinkedIn data export](https://www.linkedin.com/help/linkedin/answer/a1339364) |
| Transcripts and other documents | Detect files added to configured private directories. Index relevant excerpts locally. Flag ambiguous extracted facts for review before using them as resume claims. |

- Use the same refresh operation for a manual CLI run, startup, and the recurring worker. Track stable source IDs and content hashes. A changed item creates a revision, an unchanged item is skipped, and a verified deletion withdraws the item from future retrieval. Keep the last good data when a source fetch fails. Log the last successful refresh.
- Automatically publish valid, explicitly authored profile entries and index source excerpts with their provenance. Mark inferred or uncertain claims for review. A repository README can show what the project does. A personal contribution requires a source that supports your role.
- Each assessment records the posting revision and evidence revisions used. New assessments use the latest completed refresh. Keep a review tied to the evidence it displayed. If a material change affects a draft in progress, refresh the assessment before using the new evidence. Preserve prior decisions and approved artifacts.
- Keep sensitive source files and excerpts local. Send concise assessments to the authorized Telegram chat. Make draft review available in the CLI and allow sending a draft to that chat on request.

## Continuous job monitoring and preferences

- Run an always-on worker that polls configured job feeds on a schedule, or consumes source events where supported. Advance per-source progress after discovered postings are saved. Honor rate limits and retry with backoff. Notify as matching jobs are discovered. Detection time depends on the source and scan interval.
- Accept preferences as natural language in the CLI or Telegram, for example, "Show me junior software and AI engineering roles. I prefer Singapore or remote." Store the original text and a versioned, structured interpretation such as role families, seniority, locations, and explicit exclusions. Show the interpretation so you can correct it. Keep strict requirements and softer preferences distinct.
- Evaluate new postings against the current preferences. Apply explicit exclusions in Python and use the model for softer relevance judgments. Send each new matching posting with a source link and a fit-and-gap assessment. Update the preferences to change future alerts. Keep the preference revision with each alert for debugging.
- Use a stable posting identity and a durable notification key so repeated scans and worker restarts produce one alert for the same new match. Pasted postings always reach the tracker lookup and can be assessed even when outside the alert preferences.

## Posting intake and application history

Normalize both sources into a `JobPosting` record before invoking the graph. Prefer a source-specific requisition ID or canonical posting URL. For pasted text without a stable identifier, use a normalized-content fingerprint for exact repeats. Preserve new revisions under a known posting ID. Require manual confirmation for possible matches based only on similar titles or employers.

| Posting lookup | Behavior |
| --- | --- |
| Application already recorded | Return the application date and the exact saved resume. Skip the model call. |
| An initial assessment decision is pending | Show the current assessment and reopen its controls. Reuse the pending run for that assessment. |
| Drafting, review, or revisions are pending | Show the current status and latest draft. Resume the existing run when a decision or feedback arrives. |
| New posting or previously declined posting pasted again | Assess it against current approved evidence and show the recommendation, fit, and gaps. Preserve earlier assessments and decisions. |

Deduplicate incoming Telegram updates by update ID. A deliberate second paste still performs the posting lookup. Scans skip unchanged postings they have already surfaced. Explicit resubmission can reassess a previously declined posting.

History is a database query. List recorded applications by date and show employer, role, source link, and application date. A job detail view returns the assessment, decision, and archived resume. The CLI and Telegram use the same queries. Store timestamps in UTC and display dates in the configured time zone.

## LangGraph workflow

```mermaid
flowchart TD
    Intake[Paste or discover a matching posting] --> Lookup[Normalize and check tracker]
    Lookup -->|Applied| History[Return application date and approved resume]
    Lookup -->|Open run| Existing[Return current assessment or draft status]
    Lookup -->|New or revisited| Evidence[Retrieve current profile evidence]
    Evidence --> Assess[Assess fit and gaps]
    Assess --> FirstPause[Checkpoint and show assessment]
    FirstPause --> DraftDecision{Generate a draft}
    DraftDecision -->|Skip| Decline[Record decision]
    DraftDecision -->|Generate| Draft[Generate and validate a resume draft]
    Draft --> SecondPause[Checkpoint and show draft for review]
    SecondPause --> DraftReview{Review this version}
    DraftReview -->|Request changes| Feedback[Ask what should improve]
    Feedback --> Draft
    DraftReview -->|Abandon| Decline
    DraftReview -->|Approve version| Save[Archive approved resume and record application]
```

1. **Assess.** Produce a typed `JobAssessment` with a recommendation, matched requirements, evidence IDs, known gaps, and missing evidence. For monitored postings, send the listing and assessment together.
2. **Decide whether to draft.** Pause with `interrupt()`. Skipping records the decision. Generating lets the model tailor experience supported by the evidence snapshot. Save each rendered version with a draft ID, generation timestamp, and source revisions.
3. **Review the exact draft.** Pause again. Approval is bound to the draft ID. If you request changes, ask what to improve, save the feedback, and use it to create a new version. Every regenerated draft comes back for review. Abandoning records the decision and ends the run.
4. **Record application.** After final approval, use a transaction to link the exact approved file to the posting, set `applied_at` to that version's `generated_at`, record `approved_at`, and queue confirmation. Rejected drafts and failed generation attempts create no application entry.

Use a PostgreSQL-backed checkpointer and one thread ID per assessment run. Record the run in PostgreSQL from intake. Publish each review prompt after its pause is checkpointed so a restart can recover an unpublished review. Keep delivery outside interrupt nodes because they replay on resume. Validate and store the decision and resume via `Command(resume=...)` on the same thread. Bind callbacks to their assessment or draft version. Ignore stale or duplicate decisions. [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) · [LangGraph checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers)

Keep graph state small and serializable. Pass repositories and model clients through LangGraph runtime context. Use `SKILL.md` for assessment and resume-writing guidance. Put approval and the tracker state transitions in Python and SQL. Job feeds and profile sync run outside the graph and invoke it for individual postings. [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api) · [Agent Skills specification](https://agentskills.io/specification)

## PostgreSQL and recovery

| Records | What they preserve |
| --- | --- |
| Postings and revisions | Source identity, normalized posting, and the version assessed |
| Evidence and revisions | Current and historical facts and excerpts, visibility, provenance, and refresh status |
| Assessments and decisions | Evidence used, outcome, decision timestamp, and associated graph thread |
| Preferences and source progress | Versioned natural-language preferences, structured filters, and scan progress |
| Drafts and applications | Exact artifact bytes per draft version, revision feedback, approval timestamp, application date, and linked posting and assessment |
| Notification outbox | Pending and completed sends, delivery attempts, and Telegram message IDs |

- PostgreSQL application tables are the source of truth for history. LangGraph checkpoints are for resuming execution. Give decision, resume, and application writes stable keys. Use database constraints and transactional status checks so duplicate approvals and restarts reuse committed records.
- Queue Telegram notifications in the transaction that records the status they announce, such as a review becoming ready or an application being recorded. A delivery command or worker claims each pending notification before sending it. A delivery timeout with an unknown outcome is recorded for review before another send. Retrying notifications leaves assessment and resume generation complete.
- Run PostgreSQL with a named volume and readiness check. Apply versioned migrations during deployment. Practice restoring a backup that contains both the application history and the archived resumes. [Docker Compose readiness checks](https://docs.docker.com/compose/how-tos/startup-order/)

## Repository layout

```text
architecture.md
README.md
pyproject.toml
uv.lock
.python-version
.gitignore
.env.example
.dockerignore
compose.yml
Dockerfile
.github/
    workflows/
        .gitkeep
tests/
    fixtures/
        profile/
            certificate.json
            project.json
    test_*.py
src/
    lang_agent/
        __init__.py
        cli.py
        jobs/
            __init__.py
            assessment.py
            boards.py
            intake.py
            job_feeds.py
            links.py
            monitor.py
            postings.py
            preferences.py
            resume.py
            review_graph.py
            review_runner.py
            store.py
        profile/
            __init__.py
            evidence.py
            evidenceSchema.py
            sync.py
            sources/
                __init__.py
                github.py
                linkedin.py
        infrastructure/
            __init__.py
            chat_models.py
            config.py
            db.py
            environment.py
            schema.sql
        delivery/
            __init__.py
            bot.py
            telegram.py
        skills/
            assess-job/
                SKILL.md
            tailor-resume/
                SKILL.md
                assets/
                    resume.css
                    template.md
```

There is one entry point, `job-agent` (`lang_agent.cli:main`), with four commands:

| Command | What it does | How it runs in deployment |
| --- | --- | --- |
| `job-agent bot` | The Telegram bot: assesses pasted jobs, handles Approve / Request changes / Decline, `/search` (a monitor run in the background), `/sync`, `/retry`, `/cancel`. | Always running. |
| `job-agent monitor` | One run: sync the profile, fetch new postings, filter, assess, then draft a resume for every apply or maybe job, `DRAFT_WORKERS` at a time, with progress messages on Telegram. `--every-hours N` repeats it. | The `monitor` container runs `--every-hours`, so no cron is needed. |
| `job-agent sync-profile` | Refresh `evidence/` from GitHub, and from the LinkedIn export when it changed. | By hand; the monitor and `/sync` also do it. |
| `job-agent init-db` | Create the database tables. | Not needed: the bot and monitor create missing tables on every start. |

### Python package responsibilities

Paths in this table are relative to `src/lang_agent/`.

| File or directory | What belongs there |
| --- | --- |
| `cli.py` | The `job-agent` command: picks the bot, a monitor run, a profile sync, or database setup. |
| `jobs/postings.py` | The `Posting` record and its identity (`source:id`) used for duplicates and history. |
| `jobs/intake.py` | Turn pasted job text into a `Posting` (one model call). |
| `jobs/links.py` | Turn a job link into a `Posting` through the site's job feed (Greenhouse, Lever, Ashby, MyCareersFuture). Other sites are not opened. |
| `jobs/boards.py` | The companies and MyCareersFuture searches the monitor reads. |
| `jobs/job_feeds.py` | Read the job feeds (Greenhouse, Lever, Ashby, MyCareersFuture) and translate their records into postings. |
| `jobs/preferences.py` | The cheap hard filter that rejects postings before any model call. |
| `jobs/store.py` | Read and write the `postings` table (insert new ones, update status and assessment, find postings by status). |
| `jobs/monitor.py` | One monitor run: pick up unfinished work from earlier runs, then profile sync, fetch, filter, assess, and a resume for every job worth applying to, with progress on Telegram. |
| `jobs/assessment.py` | Score a posting against the evidence: eligibility, verdict, reasons and gaps. |
| `jobs/resume.py` | Draft a resume as structured data, check its evidence ids, render it to Markdown and a one-page PDF at the largest text size that fits. |
| `jobs/review_graph.py` | The LangGraph review loop: draft, send for review, pause until you answer, then redraft, approve or decline. |
| `jobs/review_runner.py` | Start, answer, retry and finish review runs, with the Postgres checkpointer. Every run first claims a per-job advisory lock, so two processes never work on one job. `finish_review` continues runs that a redeploy or crash cut off. |
| `profile/evidenceSchema.py` | The evidence records: projects, experience, education and certifications. |
| `profile/evidence.py` | Load and save the evidence files in `evidence/`. |
| `profile/sync.py` | Refresh evidence from every configured source. |
| `profile/sources/github.py` | Fetch public GitHub repositories, with their years, as project evidence. |
| `profile/sources/linkedin.py` | Extract experience and education from the local LinkedIn export. |
| `infrastructure/config.py` and `infrastructure/environment.py` | Default folders and environment-variable reading. |
| `infrastructure/chat_models.py` | Build every chat model through `create_chat_model()` (OpenCode Go). |
| `infrastructure/db.py` | Open PostgreSQL connections and the checkpointer, and `setup_database()`, which creates missing tables. |
| `infrastructure/schema.sql` | The app's own tables (`postings`). Every statement is `IF NOT EXISTS`, so it is safe to run on every start. |
| `delivery/telegram.py` | Send Telegram messages and resume PDFs with buttons through the Bot API. |
| `delivery/bot.py` | The listening Telegram bot and its handlers. |
| `skills/assess-job/SKILL.md` | How to assess fit, cite evidence, and tell a known gap from missing evidence. |
| `skills/tailor-resume/SKILL.md` | How to choose and write the resume content, and apply your feedback. |
| `skills/tailor-resume/assets/` | The resume stylesheet (its smallest size) and the layout template. |

For a pasted job, start in `delivery/bot.py` and follow `handle_posting` into `jobs/assessment.py` and `jobs/review_runner.py`. For a scheduled run, start at `run_monitor` in `jobs/monitor.py`. For a changed source, start in `profile/sync.py` and follow the import through `profile/sources/`.

### Project and deployment files

| File or directory | What belongs there |
| --- | --- |
| `architecture.md` | Project design, file responsibilities, and implementation order. |
| `README.md` | How to install, run, test, and operate the app. |
| `pyproject.toml` | Package metadata, dependency declarations, and the `job-agent` command. |
| `uv.lock` | The dependency versions resolved by uv and used for reproducible installs. |
| `.python-version` | The Python version selected for local development. |
| `.gitignore` | Git exclusions for generated files, local secrets and private data (`evidence/`, `resumes/`). |
| `.env.example` | Runtime settings with safe example values and placeholders. |
| `.dockerignore` | Exclusions for the Docker build context, including local secrets, virtual environments, and private data. |
| `compose.yml` | The deployment: `postgres`, `bot` (always on) and `monitor` (every `MONITOR_EVERY_HOURS`), with `.env`, the mounted `evidence/` and `resumes/` folders, and restart after crashes or reboots. |
| `Dockerfile` | The one app image for bot and monitor: the locked dependencies (cached layer), then the package, run as a non-root user. Builds on x86 and 64-bit ARM. |
| `.github/workflows/` | (Next step) GitHub Actions CI that runs the tests. |
| `tests/` | Offline tests with fakes for the model, Telegram and GitHub. |
| `tests/fixtures/profile/` | A synthetic sample profile used by the evidence tests. |

## What to implement first

Start in `profile/evidence.py` with the offline loader that reads a supplied directory and returns evidence records. Use synthetic JSON records that match the corresponding types in `profile/evidenceSchema.py`. Add or edit a record and confirm the next call picks up the change. This exercise is the starting point for the scheduled ingester.

## Implementation and release milestones

| Milestone | Build and verify |
| --- | --- |
| 1. Load profile evidence | Complete the local file exercise. Then add stable source IDs and content hashes. Test new, changed, and unchanged inputs. |
| 2. Assess one pasted posting | Wire a small `StateGraph` that takes one posting and a few evidence records. Test the difference between a documented gap and missing evidence. Add the model call and evaluate grounding with synthetic fixtures. |
| 3. Persist approval and revisions | Run PostgreSQL in Compose. Add both approval pauses and test restart/resume. Reject a draft, give feedback, and approve the next version. Verify history returns the approved artifact and its generation date. Test that a repeated or stale callback has no effect. |
| 4. Automate monitoring and refresh | Add Telegram, one job source, and a scheduled local profile sync. Test that a preference update changes future alerts, a new profile record is reflected in later assessments, and a repeated scan sends a single alert. Add GitHub discovery and refresh once the local path works. |
| 5. CI/CD and operations | Run `uv sync --locked` and automated tests with synthetic fixtures and an isolated PostgreSQL integration database. Run model evals separately for job relevance, evidence retrieval, and unsupported claims. Build a versioned image, smoke-test and deploy the same build, then practice rollback and restore. |

Use Compose for PostgreSQL as soon as the app needs persistence. Build the app image once the CLI flow runs, then verify installation and package resources inside the image. Keep the model provider configurable through `MODEL_PROVIDER`. Build for the deployment host first and add `linux/amd64` and `linux/arm64` builds when both are targets. [Docker multi-platform builds](https://docs.docker.com/build/building/multi-platform/) · [uv in CI](https://docs.astral.sh/uv/guides/integration/github/)

Keep the private profile checkout, raw imports, and resumes outside the app repository and Docker build context. Mount only the required profile paths at runtime. Keep real personal data and tokens out of CI artifacts. Mount or inject runtime configuration, keep PostgreSQL private and the model API key out of the image, and authorize Telegram user and chat IDs before exposing assessment or history data. Emit structured local logs and traces with run IDs, timings, and error categories. Exclude tokens and personal source text. Before deploying a graph change, test resuming a paused run created by the previous version.
