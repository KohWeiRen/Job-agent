# Job-search assistant

A self-hosted assistant that watches job boards, scores each new posting against your own profile, and writes a one-page resume tailored to every good match. You review each draft on Telegram with three buttons: **Approve**, **Request changes** (with your feedback, for a new version), or **Decline**.

It runs as three Docker containers on any machine with Docker: PostgreSQL, the Telegram bot, and a scheduled monitor. The language model is hosted (OpenCode Go); everything else, including your profile, the database, and every resume, stays on your machine.

## What it does

```mermaid
flowchart LR
    A[Job feeds<br/>Greenhouse, Lever, Ashby,<br/>MyCareersFuture] --> B[New postings<br/>deduplicated in Postgres]
    B --> C{Hard filter<br/>no model call}
    C -- rejected --> X[Stored as rejected]
    C -- shortlisted --> D[Assess fit<br/>score, verdict, gaps]
    D --> E{Worth applying?}
    E -- apply or maybe --> F[Review graph<br/>draft resume, ask you]
    E -- skip --> G[Stored as assessed]
    P[You paste a job or its link<br/>into Telegram] --> D
    S[/search in Telegram/] --> A
```

1. **Monitor** (every few hours, or now with `/search` in the bot): syncs your profile from GitHub, fetches postings, skips ones already seen, and rejects obvious mismatches with a cheap rule-based filter before any model call.
2. **Assess**: the model scores each shortlisted posting against your evidence and returns structured JSON: eligibility to work in Singapore, a 1–10 score, a verdict, the reasons, and the gaps.
3. **Draft and review**: for every job worth applying to (verdict apply or maybe), best score first and two at a time, a LangGraph workflow writes a tailored resume, sends you the PDF with the job summary and three buttons, and **pauses** until you answer, for minutes or days.
4. **Paste a job** into the bot at any time to run steps 2–3 on it immediately.

### Where jobs come from

Only sources with a public job feed meant for programs are read; the lists are in [`jobs/boards.py`](src/lang_agent/jobs/boards.py):

- **Company job boards** on Greenhouse, Lever and Ashby, the hiring systems most tech companies use: about 80 companies with Singapore jobs, from local startups and government (GovTech) to trading firms and global tech. To add one, find its board name in its careers page address (`jobs.lever.co/<board>`, `jobs.ashbyhq.com/<board>`, `boards.greenhouse.io/<board>`).
- **MyCareersFuture**, Singapore's national job portal, through a set of searches ("software engineer", "backend engineer", ...). Singapore employers post there, from SMEs to MNCs to government agencies, so it covers the local companies that have no board above.

**Links**: send the bot just a link to a job on any of these sites and it reads the job from the site's feed. **JobStreet, Indeed and LinkedIn** don't allow programs to read their pages, and Indeed retired its job API, so they aren't searched and their links aren't opened. For a job there, copy the posting's text and paste it into the bot.

Each run reports its progress on Telegram: how many postings are new and passed the filter, assessment progress, how many resumes are coming, and a final summary. A scheduled run that finds nothing new stays silent.

### Grounded resumes

The model never writes the resume as free text. It returns structured data (summary, skills, and blocks of points), and **every point must cite the ids of the evidence it comes from**. Python checks those ids against your real evidence before anything is rendered, then lays the resume out as Markdown and a PDF. The page is measured: a draft longer than one page is sent back with instructions to cut, and a short one is printed at a larger text size so the page is never half empty. Your name and contact details are added by Python and are never sent to the model.

## How LangGraph is used

The resume review is a LangGraph `StateGraph` in [`jobs/review_graph.py`](src/lang_agent/jobs/review_graph.py):

```mermaid
flowchart LR
    S((start)) --> draft[draft<br/>write resume vN]
    draft --> send[send_for_review<br/>PDF + buttons to Telegram]
    send --> review[review<br/>interrupt: wait for you]
    review -- Request changes --> draft
    review -- Approve --> approve[approve] --> E((end))
    review -- Decline --> decline[decline] --> E
```

- **State** (`ReviewState`): the posting, the assessment, the current version number, the latest draft and PDF path, and your feedback. Only plain data, because it is saved to the database.
- **Pausing for a human**: the `review` node calls `interrupt()`. The graph stops, and the **checkpointer saves the whole run to PostgreSQL**. The program that started it (the monitor) can exit.
- **Resuming later, from another process**: when you tap a button, the bot loads the same run from PostgreSQL and continues it with `Command(resume={"action": ..., "feedback": ...})`. `interrupt()` returns your answer, and a conditional edge routes to `draft` (a new version), `approve` or `decline`.
- **One run per job**: the run's `thread_id` is the posting's identity (for example `greenhouse:4001215201`), so each job has exactly one review in progress, and a stale tap on an older version is recognised and ignored.
- **Side effects before the pause**: on resume, LangGraph re-runs the interrupted node from its start. Sending the Telegram message therefore lives in its own node (`send_for_review`) before `review`, so it is never sent twice.
- **Tools without saving them**: the model, the evidence and the Telegram sender are passed in as the graph's runtime **context** (`ReviewContext`), not stored in the state.
- **Recovering from failures**: if a step fails (for example a model timeout), the checkpoint keeps the last good state, and `/retry` in the bot continues with `invoke(None)`.
- **Surviving restarts**: every monitor run first looks for work an earlier run left unfinished (a redeploy or crash mid-run): postings never assessed, resumes never sent, and revisions cut off. A review that was cut off continues from its last saved step with `invoke(None)`, keeping your feedback; one that never started is started.
- **One worker per job**: every graph run first takes a per-job Postgres advisory lock, so the bot and the monitor never work on the same job at once. The lock belongs to a database connection, so a process that dies releases it automatically.

### Where the data lives

There is one database, **PostgreSQL**, and no vector store (no Chroma, no pgvector): the whole profile fits in the model's prompt, so nothing needs to be retrieved.

| Data | Where | Code |
| --- | --- | --- |
| Paused and finished review runs | Postgres tables `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`, all managed by LangGraph's `PostgresSaver` | Connection in [`infrastructure/db.py`](src/lang_agent/infrastructure/db.py) (`open_postgres_checkpointer`), used in [`jobs/review_runner.py`](src/lang_agent/jobs/review_runner.py) |
| Every posting seen, its status and assessment | Postgres table `postings` | [`infrastructure/schema.sql`](src/lang_agent/infrastructure/schema.sql), [`jobs/store.py`](src/lang_agent/jobs/store.py) |
| Your profile evidence | JSON files in `evidence/` | [`profile/`](src/lang_agent/profile/) |
| Resume drafts | `.md` and `.pdf` files in `resumes/` | [`jobs/resume.py`](src/lang_agent/jobs/resume.py) |

Both kinds of table are created automatically when the bot or the monitor starts.

## Commands

Everything runs through one command, `job-agent`:

| Command | What it does |
| --- | --- |
| `job-agent bot` | The Telegram bot: paste a job or send its link, tap the review buttons, `/search`, `/sync`, `/retry`, `/cancel`. Runs until stopped. |
| `job-agent monitor` | One monitor run. With `--every-hours N` it repeats forever (this is what the Docker container runs). |
| `job-agent sync-profile` | Refresh `evidence/` from GitHub, and from your LinkedIn export if it changed. |
| `job-agent init-db` | Create the database tables. Optional: the bot and the monitor do it themselves. |

## Set up

### 1. What you need

| | Windows | macOS | Linux |
| --- | --- | --- | --- |
| To run it (Docker) | [Docker Desktop](https://www.docker.com/products/docker-desktop/) | [Docker Desktop](https://www.docker.com/products/docker-desktop/) | `curl -fsSL https://get.docker.com \| sh` |
| To develop it (optional) | [uv](https://docs.astral.sh/uv/): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` | [uv](https://docs.astral.sh/uv/): `curl -LsSf https://astral.sh/uv/install.sh \| sh` | the same as macOS |

You don't need to install PostgreSQL or Python to run it: Docker downloads the `postgres` image and builds the app image with Python inside.

You also need:

- an [OpenCode](https://opencode.ai) API key;
- a Telegram bot token from [@BotFather](https://t.me/BotFather), and your chat id (send your bot a message, then open `https://api.telegram.org/bot<token>/getUpdates`);
- a public GitHub account whose repositories describe your projects.

### 2. Get the code

```bash
git clone https://github.com/<you>/<repo>.git
cd <repo>
```

### 3. Add your private files

These are never in git. Create them on each machine, or copy them from one that already has them.

| File | What it is | Needed? |
| --- | --- | --- |
| `.env` | Settings and secrets. Copy `.env.example` to `.env` and fill it in. | Yes |
| `evidence/contact.json` | Your name and contact details for the resume header (format below). | Yes |
| `evidence/<USER_PROFILE>.pdf` | Your LinkedIn profile, saved with "More → Save to PDF" on LinkedIn. `USER_PROFILE` is your GitHub user name. | Recommended: it is where your experience and education come from |
| `evidence/linkedin_<USER_PROFILE>.json` | The evidence extracted from that PDF. If you copy it along with the PDF, the extraction (one model call) is not repeated. | Optional |
| `evidence/github_<USER_PROFILE>.json` | Your GitHub projects. Recreated by every sync. | No |
| `resumes/` | Earlier drafts. | No |

`evidence/contact.json`:

```json
{
  "name": "Jane Tan",
  "phone_number": "+65 9123 4567",
  "email": "jane.tan@example.com",
  "github_url": "https://github.com/janetan",
  "linkedin_url": "https://www.linkedin.com/in/janetan",
  "headline": "Singapore Citizen | Available January 2027"
}
```

`github_url`, `linkedin_url` and `headline` are optional.

In `.env`, use only letters and digits for `POSTGRES_PASSWORD`, because it is placed inside a database URL.

### 4. Start it

Docker, on any machine:

```bash
mkdir -p evidence resumes
docker compose up -d --build
```

That starts the database, the bot and the monitor. The monitor's first run starts straight away; later runs follow every `MONITOR_EVERY_HOURS` (default 6), and `/search` in the bot starts one at any time. On a new database the first run is the longest: every posting is new, so expect about 15 minutes of assessing and then roughly 3 minutes per resume, two at a time. All three restart by themselves after a crash or a reboot.

> Only one copy of the bot may run at a time, because Telegram hands each message to one listener. Stop it on one machine (`docker compose down`) before starting it on another.

## Deploy on a server

Any always-on Linux machine with Docker works, x86 or 64-bit ARM: the image builds on both. Over SSH:

```bash
cd /home/<user>/Documents
git clone https://github.com/<you>/<repo>.git
cd <repo>
mkdir -p evidence resumes
```

From your own computer, copy the private files over (`-p` keeps the files' dates, so the LinkedIn PDF is not extracted again):

```bash
scp -p .env <user>@<server>:/home/<user>/Documents/<repo>/
scp -rp evidence <user>@<server>:/home/<user>/Documents/<repo>/
```

Stop the bot on any other machine (`docker compose down`), then on the server:

```bash
docker compose up -d --build
```

The first build takes a few minutes on a small machine. Check it with `docker compose logs -f bot` (it prints `starting bot...`), then paste a job into Telegram.

Notes for a server:

- **Docker web dashboards** list the three containers under the stack `job_agent`, where you can watch logs and restart them. A dashboard may show the stack as "limited" because it was started from the command line. Keep deploying with `docker compose` from the project folder, so the paths to `.env`, `evidence/` and `resumes/` stay correct.
- **File permissions**: the app runs as user id 1000, normally the first user on a Linux machine (check with `id -u`). If yours differs, give the app the two folders with `sudo chown -R 1000:1000 evidence resumes`.
- **Port 5432**: PostgreSQL is published on the server's localhost only. If another container already uses 5432, set `POSTGRES_PORT=5433` in `.env`.
- **Your history**: a new database starts empty, so the first monitor run treats every posting as new. To bring your history and any paused reviews along, copy the database (below).

### Updating

```bash
git pull
docker compose up -d --build
```

The database, `evidence/` and `resumes/` are kept, and so is every review waiting for you: its buttons keep working, because the paused run lives in PostgreSQL, not in the container. Deploying in the middle of a run is safe too: the restarted monitor picks up what was cut off.

To keep waiting reviews loadable, change the code by **adding**, not renaming or removing: new graph nodes and optional fields are fine, but renaming a node, removing a field from `Posting`, `Assessment` or `ReviewState`, adding a required field, or changing the button format breaks reviews saved before the change.

### Backups and moving the database

```bash
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" database' > backup.sql
```

To restore on another machine, start only the database there (`docker compose up -d postgres`), then:

```bash
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" database' < backup.sql
```

`backup.sql` contains every posting and review, so it is git-ignored.

## Keeping your profile current

Push a new project to GitHub with a clear, specific description: the description and the repository's years are what the resume uses. The project is picked up at the next monitor run, or straight away when you send `/sync` to the bot.

## Develop locally without Docker

Start only the database in Docker, and run the app with uv on your machine:

```bash
uv sync
docker compose up -d postgres
uv run job-agent bot
uv run job-agent monitor
```

Here the app uses `DATABASE_URL` from `.env` (pointing at `127.0.0.1`). In Docker, compose replaces it with the address of the `postgres` container.

Run the tests (offline: the model, Telegram and GitHub are replaced with fakes, and the sample data is synthetic):

```bash
uv run pytest
```

See [architecture.md](architecture.md) for the design and what each file does.
