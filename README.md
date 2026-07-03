# Emergency Management Office AI

An AI-powered emergency **coordination → research → broadcast** pipeline built with
**LangChain**, **FastAPI**, and a pluggable LLM backend (NaraRouter / OpenRouter /
Google Gemini). When an emergency alert arrives, a chain of specialized agents logs
the event, enriches it with live building-occupancy data, researches it on the web,
draws situational maps and charts, writes news content, assembles a broadcast panel,
and produces a **HeyGen-ready avatar broadcast script** — all in the background.

The reference showcase is an **earthquake affecting the Folsom Cordova Unified School
District (FCUSD)**, wired to the **PeopleSense occupancy API** and an **AWS DynamoDB
ShakeAlert / MQTT capture stream**.

---

## Table of Contents

- [How Alerts Enter the System](#how-alerts-enter-the-system)
- [Pipeline Architecture](#pipeline-architecture)
- [Dry Run vs. Live Pipeline](#dry-run-vs-live-pipeline)
- [Data Sources](#data-sources)
- [Agents](#agents)
- [HeyGen Video Generation](#heygen-video-generation)
- [Output Structure](#output-structure)
- [API](#api)
- [Setup & Running](#setup--running)
- [Configuration Reference](#configuration-reference)
- [Project Structure](#project-structure)
- [Future Roadmap](#future-roadmap)

---

## How Alerts Enter the System

The pipeline is triggered by a single REST endpoint, `POST /emergency/event`, which
accepts a normalized JSON payload. There are three ways that endpoint gets called:

```
                         ┌───────────────────────────────────────────────┐
                         │        POST /emergency/event  (JSON)          │
                         │        FastAPI — main.py                      │
                         └───────────────────────────────────────────────┘
                            ▲                ▲                    ▲
             ┌──────────────┘                │                    └───────────────┐
             │                               │                                    │
   ┌───────────────────┐        ┌──────────────────────────┐       ┌────────────────────────┐
   │  Manual / Postman │        │  Simulated sample alert  │       │  Live alert daemon     │
   │  a single JSON    │        │  scripts/simulate_       │       │  scripts/live_alert_   │
   │  event body       │        │  trigger.py (FCUSD M7.0) │       │  trigger.py            │
   └───────────────────┘        └──────────────────────────┘       │  • Sachet NDMA CAP RSS │
                                                                    │  • USGS GeoJSON feed   │
                                                                    │  • FEMA IPAWS (ref.)   │
                                                                    └────────────────────────┘
```

Today the canonical input is the **normalized JSON event** (see [API](#api)), and the
live daemon translates upstream **CAP XML** alerts (OASIS Common Alerting Protocol,
as published by NDMA Sachet / FEMA IPAWS) into that JSON shape before posting them.
CAP is the expected wild format and it varies slightly between publishers, so parsing
is kept deliberately tolerant. Accepting raw CAP XML **directly** at the coordinator
is on the [roadmap](#future-roadmap).

---

## Pipeline Architecture

`run_pipeline()` in `main.py` executes the stages below in order. Everything runs in a
FastAPI background task, so `POST /emergency/event` returns `202 Accepted` immediately.

```
POST /emergency/event
         │
         ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  STAGE 0 · DynamoDB / ShakeAlert  (earthquakes, when AWS creds are set)     │
│  • write_simulated_earthquake() → publishes a CAP-style ShakeAlert message  │
│  • poll_for_occupancy_xml()      → reads back OccupancyXML from the stream   │
│    (falls back to the PeopleSense API if the poll times out)                 │
└────────────────────────────────────┬───────────────────────────────────────┘
                                      ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  STAGE 1 · Emergency Coordinator                                            │
│  • Creates output/{timestamp}_{type}/                                        │
│  • Writes event_data.json + event_log.txt                                    │
│  • Deterministically appends to population_log.json (always, no LLM)         │
└────────────────────────────────────┬───────────────────────────────────────┘
                                      ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  STAGE 2 · Researcher                                                       │
│  • get_peoplesense_occupancy() → filters buildings inside the affected      │
│    radius (haversine), merges MMI intensity + occupancy, writes             │
│    peoplesense_affected_locations.json                                       │
│  • generate_population_chart()  → population_chart.png                       │
│  • generate_earthquake_map()    → earthquake_map.png (epicenter, MMI         │
│    contours, per-school occupancy pins)                                      │
│  • Tavily web + image search (live mode) → media_manifest.json + images/     │
│  • Writes sitrep.md (visual) and sitrep.xml (OASIS EDXL-SitRep)              │
└────────────────────────────────────┬───────────────────────────────────────┘
                                      ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  STAGE 3 · Panel Expert — Bob the Seismologist  (earthquake / tsunami)      │
│  • Writes panel_bob_commentary.md in Dr. Hendricks' voice                    │
└────────────────────────────────────┬───────────────────────────────────────┘
                                      ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  STAGE 4 · Writer          → article.md (overwritten) + blog_posts.json     │
├────────────────────────────────────┼───────────────────────────────────────┤
│  STAGE 5 · Producer        → production_brief.md (panel lineup + segments)   │
├────────────────────────────────────┼───────────────────────────────────────┤
│  STAGE 6 · Script Writer   → broadcast_script.md (3 scenes) +               │
│                              heygen_copy_paste.txt  →  generate_heygen_video │
├────────────────────────────────────┼───────────────────────────────────────┤
│  STAGE 7 · Publishing webhook (optional Make/Zapier) → distributes article, │
│                              blog post, script, and video URL               │
└────────────────────────────────────────────────────────────────────────────┘
```

> **Panel note:** the currently wired expert is **Bob (Seismologist)** for
> `earthquake`/`tsunami` events. A **Fire Chief** agent (`agents/panel/fire_chief/`)
> is scaffolded for non-seismic hazards and is selected in the Producer's lineup, but
> is not yet invoked in `run_pipeline()` — see [Future Roadmap](#future-roadmap).

---

## Dry Run vs. Live Pipeline

The single most important switch is **`DRY_RUN`** (env var / `POST /config`). Every
agent branches on it, so the exact same pipeline runs end-to-end in either mode.

| Aspect | `DRY_RUN=True` (default) | `DRY_RUN=False` (live) |
|--------|-------------------------|------------------------|
| **LLM calls** | None. `settings.get_llm()` returns `None`; each agent emits deterministic mock text | Real calls via NaraRouter → OpenRouter → Gemini (first key found wins) |
| **Tavily research** | Skipped; a mock media manifest + placeholder image are written | Live web + image search |
| **PeopleSense occupancy** | Live HTTP call is still attempted, with graceful fallback to `api-response.txt` and then synthetic buildings around the epicenter | Same, but feeds real numbers into the LLM narrative |
| **DynamoDB / ShakeAlert** | Skipped unless AWS creds are set | Publishes + polls the ShakeAlert stream |
| **HeyGen video** | Writes a mock `broadcast_video.mp4.txt` + `video_url.txt` | Submits the job to the HeyGen v2 API, polls, and downloads `broadcast_video.mp4` |
| **Purpose** | Fast, free, offline-friendly demos & CI — proves the wiring and file artifacts | Full production run with real content and media |
| **Keys required** | None | LLM key **and** `TAVILY_API_KEY` (enforced by `Settings.validate()`); `HEYGEN_API_KEY` for video; AWS keys for the stream |

Toggle at runtime without restarting:

```bash
curl -X POST http://localhost:8092/config -H 'Content-Type: application/json' -d '{"dry_run": false}'
```

A run is also flagged **SIMULATED** (independent of `DRY_RUN`) whenever the event
title/description contains `simulated`/`showcase` — this surfaces in the SITREP, the
EDXL XML, and the spoken broadcast intro so a demo can never be mistaken for a real
emergency.

---

## Data Sources

### PeopleSense Occupancy API
`tools/peoplesense_occupancy_tool.py` fetches live building occupancy, filters to the
circular affected area with the haversine formula, and merges in MMI shaking intensity.
The feed is scoped by the `PEOPLESENSE_API_URL` query string:

- `...?filter=PlaceID:FCUSD` — the FCUSD school-district showcase (default)
- `...?filter=ALL` — **global**, every reporting place (flip this one env var to go
  district-wide → citywide → nationwide)

Responses are cached for 60 seconds; if the API is unreachable it falls back to a local
`api-response.txt` sample, and finally to synthetic buildings so a run never dies for
lack of data.

### AWS DynamoDB — ShakeAlert / MQTT capture
`tools/dynamodb_tool.py` publishes a **ShakeAlert-format earthquake message** (CAP-like
XML with MMI `gmcontour` polygons) to the `ShakeAlert_MQTT_Capture` table, then polls
the same stream for the derived `OccupancyXML`. It also parses MMI contours
(`parse_mmi_contours`) and assigns an intensity to every building
(`determine_mmi_for_point`) for the map.

### Tavily
Web + image search for news, historical seismicity, infrastructure, and shelters
(live mode only).

---

## Agents

| Stage | Agent | Output | Notes |
|-------|-------|--------|-------|
| 1 | **Emergency Coordinator** (`agents/emergency_coordinator/`) | `event_data.json`, `event_log.txt`, `population_log.json` | Population log written deterministically in Python — never depends on the LLM |
| 2 | **Researcher** (`agents/researcher/`) | `peoplesense_affected_locations.json`, `population_chart.png`, `earthquake_map.png`, `sitrep.md`, `sitrep.xml`, `media_manifest.json`, `images/` | SITREP also emitted as OASIS **EDXL-SitRep / EDXL-DE** XML |
| 3 | **Bob the Seismologist** (`agents/panel/bob_seismologist/`) | `panel_bob_commentary.md` | Dr. Robert "Bob" Hendricks — nerdy fault-obsessed seismologist persona |
| 4 | **Writer** (`agents/writer/`) | `article.md`, `blog_posts.json` | Article overwritten per update; one new blog entry appended each notification |
| 5 | **Producer** (`agents/producer/`) | `production_brief.md` | Panel lineup + segment plan by `event_type` |
| 6 | **Script Writer** (`agents/script_writer/`) | `broadcast_script.md`, `heygen_copy_paste.txt` | 3-scene Anchor→Bob→Anchor script; then calls the HeyGen tool |
| — | **Fire Chief** (`agents/panel/fire_chief/`) | `panel_fire_chief_commentary.md` | Scaffolded for non-seismic hazards; not yet wired into `run_pipeline()` |

---

## HeyGen Video Generation

The Script Writer produces two artifacts and then invokes `generate_heygen_video`:

1. **`broadcast_script.md`** — the full 3-scene script with `** SPEAKER: name **` tags.
2. **`heygen_copy_paste.txt`** — the raw spoken prose only, ready to paste into HeyGen.

**Current default flow (manual, reliable):**
1. Run the pipeline and wait for the *Script Writer* step.
2. Open `output/<event_folder>/heygen_copy_paste.txt` (or the dashboard's **HeyGen
   CopyPaste** tab).
3. Paste it into the HeyGen browser app to render the avatar video.

**Live API flow (implemented, opt-in):** in live mode `tools/heygen_video_tool.py`
maps each speaker to an avatar/voice, uploads `earthquake_map.png` as a scene
background, submits all scenes to the HeyGen **v2** `/video/generate` endpoint, polls
for completion, and downloads `broadcast_video.mp4`. This path is validated against the
API (see `postman_collection.json` for the request shape) but requires a funded
`HEYGEN_API_KEY` and valid avatar/voice IDs, so the copy-paste flow remains the default
for demos. Full hands-off automation (per-scene generation + auto-download + ffmpeg
concatenation) is the top [roadmap](#future-roadmap) item.

### Script format conventions

| Convention | Example |
|-----------|---------|
| Speaker change | `** SPEAKER: Bob **` |
| Pause marker | `[PAUSE]` |
| Numbers spoken out | `"seven point zero"` not `"7.0"` |
| Units / symbols spoken out | `"degrees"` not `"°"`, `"percent"` not `"%"` |
| Spoken text | plain prose, no markdown |
| Structure | Scene 1 Anchor intro → Scene 2 Bob analysis → Scene 3 Anchor outro |

---

## Output Structure

Each event creates a timestamped folder under `output/` (git-ignored):

```
output/2026-06-18T14-32-00_earthquake/
├── event_data.json                    ← Coordinator: full payload (+ Message / OccupancyXML)
├── event_log.txt                      ← Coordinator: start/update/end timeline
├── population_log.json                ← Coordinator: [{timestamp, affected_population, status}]
├── peoplesense_affected_locations.json← Researcher: filtered buildings + MMI + occupancy
├── population_chart.png               ← Researcher: affected-population graphic
├── earthquake_map.png                 ← Researcher: epicenter + MMI contours + school pins
├── sitrep.md                          ← Researcher: visual situation report
├── sitrep.xml                         ← Researcher: OASIS EDXL-SitRep
├── media_manifest.json                ← Researcher: [{url, title, description, local_path}]
├── images/                            ← Researcher: downloaded media
├── panel_bob_commentary.md            ← Bob: seismological analysis
├── article.md                         ← Writer: news article (overwritten per update)
├── blog_posts.json                    ← Writer: one entry appended per notification
├── production_brief.md                ← Producer: panel lineup + segments
├── broadcast_script.md                ← Script Writer: 3-scene HeyGen script
├── heygen_copy_paste.txt              ← Script Writer: spoken prose for HeyGen paste
├── broadcast_video.mp4[.txt]          ← HeyGen: real MP4 (live) or mock descriptor (dry run)
└── video_url.txt                      ← HeyGen: hosted video URL
```

---

## API

**Base URL:** `http://localhost:8092`

### `POST /emergency/event`
Submit an alert; returns `202 Accepted` and runs the pipeline in the background.

```json
{
  "status": "start",
  "timestamp": "2026-06-18T14:32:00Z",
  "event_type": "earthquake",
  "center_lat": 38.5616,
  "center_lon": -121.4246,
  "diameter_miles": 10.0,
  "affected_population": 85000,
  "title": "M6.5 Earthquake — Sacramento State University",
  "description": "A magnitude 6.5 earthquake struck ...",
  "magnitude": 6.5,
  "depth": 8.0
}
```

| Field | Type | Values | Notes |
|-------|------|--------|-------|
| `status` | string | `start` · `update` · `end` | Lifecycle stage |
| `timestamp` | string | ISO-8601 | Defaults to now if omitted |
| `event_type` | string | `earthquake` · `fire` · `tsunami` · `tornado` · `flood` · `other` | |
| `center_lat` / `center_lon` | float | decimal degrees | Epicenter |
| `diameter_miles` | float | miles | Affected diameter |
| `affected_population` | integer | count | Seed estimate (refined by PeopleSense) |
| `title` / `description` | string | — | Free text |
| `magnitude` / `depth` | float | optional | Earthquake magnitude / km depth |

### Other endpoints
| Method · Path | Purpose |
|---------------|---------|
| `GET /health` | Liveness: `{ "status": "ok", "agency": "..." }` |
| `GET /pipeline/status` | Current stage, logs, `dry_run` flag, and generated file previews |
| `POST /config` | Toggle `{ "dry_run": true|false }` at runtime |
| `GET /event-chart/{folder}` | Serve `population_chart.png` |
| `GET /event-video/{folder}` | Serve `broadcast_video.mp4` |
| `GET /` | EMO control dashboard (`static/index.html`) |
| `GET /docs` | Swagger UI |

### Postman
Import `postman_collection.json` for the full **START → UPDATE → END** lifecycle of the
M6.5 Sacramento State University scenario, plus a health check.

---

## Setup & Running

### 1. Clone
```bash
git clone https://github.com/Awaken-Deicide/Emergency-Management-AI-Pipeline.git
cd Emergency-Management-AI-Pipeline
```

### 2. Install
```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
```
Key deps: `langchain` + `langchain-openai` + `langchain-google-genai` (LLM backends),
`fastapi`/`uvicorn` (API), `boto3` (DynamoDB), `matplotlib` (charts/maps),
`requests`, `python-dotenv`, `pydantic`.

### 3. Configure
```bash
cp .env.example .env
# edit .env
```
For a zero-cost run leave `DRY_RUN=True` and no keys are needed. For a live run set
`DRY_RUN=False` plus one LLM key (`NARAROUTER_API_KEY` / `OPENROUTER_API_KEY` /
`GEMINI_API_KEY`) and `TAVILY_API_KEY`; add `HEYGEN_API_KEY` for video and the AWS keys
for the ShakeAlert stream.

### 4. Start the server
```bash
python main.py
```
Dashboard → `http://localhost:8092` · Swagger → `http://localhost:8092/docs`

### 5. Fire a simulated alert
```bash
python scripts/simulate_trigger.py fcusd                 # FCUSD M7.0 earthquake (start)
python scripts/simulate_trigger.py fcusd --status update # send an update
python scripts/simulate_trigger.py fcusd --status end    # close the event
```

### 6. (Optional) Run the live alert daemon
```bash
python scripts/live_alert_trigger.py            # poll Sachet + USGS every 60s
python scripts/live_alert_trigger.py --once     # single pass
python scripts/live_alert_trigger.py --dry-run  # parse feeds without posting
python scripts/live_alert_trigger.py --min-mag 5.0
```
Processed alerts are tracked in `processed_alerts.json` to avoid duplicates.

### 7. (Optional) Resume a partial run
```bash
python resume_pipeline.py --help
```

---

## Configuration Reference

| Variable | Default | Required | Description |
|----------|---------|----------|-------------|
| `DRY_RUN` | `True` | No | `True` = mock everything; `False` = live |
| `NARAROUTER_API_KEY` | — | Live¹ | OpenAI-compatible router (checked first) |
| `OPENROUTER_API_KEY` | — | Live¹ | OpenAI-compatible router (checked second) |
| `GEMINI_API_KEY` | — | Live¹ | Google Gemini (fallback provider) |
| `LLM_MODEL` | `mimo-v2.5-pro-free` | No | Model for the router providers |
| `TAVILY_API_KEY` | — | Live | Web/image research |
| `PEOPLESENSE_API_KEY` | — | No | Occupancy API key |
| `PEOPLESENSE_API_URL` | FCUSD endpoint | No | Use `filter=ALL` to go global |
| `HEYGEN_API_KEY` | — | Video | HeyGen v2 API key |
| `PUBLISHING_WEBHOOK_URL` | — | No | Make/Zapier distribution webhook |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | — | Stream | DynamoDB / ShakeAlert access |
| `AWS_DEFAULT_REGION` | `us-west-2` | No | AWS region |
| `DYNAMODB_TABLE_NAME` | `ShakeAlert_MQTT_Capture` | No | Capture table |
| `AGENCY_NAME` | `Emergency Management Office AI` | No | Display name |
| `HOST` / `PORT` | `0.0.0.0` / `8092` | No | Server bind |
| `DEBUG` / `LOG_LEVEL` | `True` / `INFO` | No | Hot-reload / verbosity |
| `OUTPUT_DIR` | `./output` | No | Output root |

¹ Exactly one LLM provider key is required when `DRY_RUN=False`.

> **Secrets:** `.env` is git-ignored and must never be committed. Copy `.env.example`
> and fill in your own keys.

---

## Project Structure

```
Emergency-Management-AI-Pipeline/
├── main.py                     ← FastAPI app + run_pipeline() orchestration
├── resume_pipeline.py          ← Re-run downstream stages on an existing event folder
├── requirements.txt
├── .env.example
├── postman_collection.json
├── config/
│   └── settings.py             ← Env-driven config + get_llm() provider selection
├── agents/
│   ├── registry.py             ← Lazy singleton getters
│   ├── emergency_coordinator/  ← Event logging + population_log
│   ├── researcher/             ← Occupancy, chart, map, SITREP (md + EDXL xml)
│   ├── writer/                 ← Article + blog posts
│   ├── producer/               ← Panel lineup + production brief
│   ├── script_writer/          ← HeyGen 3-scene broadcast script
│   └── panel/
│       ├── bob_seismologist/   ← Dr. Bob Hendricks (wired)
│       └── fire_chief/         ← Chief Vasquez (scaffolded)
├── tools/
│   ├── peoplesense_occupancy_tool.py  ← Occupancy fetch + haversine filter + MMI merge
│   ├── dynamodb_tool.py               ← ShakeAlert publish/poll + CAP MMI contour parsing
│   ├── heygen_video_tool.py           ← HeyGen v2 generate/poll/download
│   ├── chart_tool.py                  ← Population chart + earthquake map
│   ├── web_research_tool.py           ← Tavily web search
│   ├── image_search_tool.py           ← Tavily image search
│   ├── image_downloader_tool.py       ← Media downloader
│   └── filesystem_tool.py             ← write/read/append/list helpers
├── scripts/
│   ├── simulate_trigger.py            ← Fire a preset FCUSD scenario
│   └── live_alert_trigger.py          ← Poll Sachet NDMA CAP + USGS feeds
├── static/                     ← Dashboard (index.html) + incident graphic
└── output/                     ← Per-event artifacts (git-ignored)
```

---

## Future Roadmap

Planned work, roughly in priority order:

1. **End-to-end HeyGen automation.** The script stage currently ends at
   `broadcast_script.md` + `heygen_copy_paste.txt` for manual paste. Next: fully
   automate the HeyGen API trigger per scene (the request format is verified — see
   `postman_collection.json`), **auto-download** each of the 3 rendered scenes, and
   **concatenate them with `ffmpeg`** into a single continuous broadcast video, then
   publish it via the distribution webhook.
2. **Direct CAP XML ingest.** Accept raw OASIS CAP XML (the general wild format, with
   tolerant parsing for per-publisher variations) straight at `POST /emergency/event`,
   instead of only the normalized JSON produced by the live-alert daemon.
3. **Global occupancy.** Promote `filter=PlaceID:FCUSD` → `filter=ALL` as the default so
   the pipeline scales from the FCUSD district showcase to any/every incoming alert.
4. **Wire the Fire Chief** (and additional hazard experts) into `run_pipeline()` so
   `fire` / `flood` / `tornado` events get first-class panel commentary alongside Bob.
5. **Broader live feeds.** Graduate the FEMA IPAWS CAP handler from reference to
   production and add more national/regional alerting sources.

---

*Reference showcase: an earthquake affecting the Folsom Cordova Unified School District,
powered by PeopleSense occupancy data.*
