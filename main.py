import logging
import os
import json
import asyncio
from datetime import datetime, timezone
from typing import Literal, Optional

import uvicorn
from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.responses import JSONResponse, HTMLResponse, FileResponse
from pydantic import BaseModel, Field

from config.settings import settings
from agents.registry import (
    get_coordinator,
    get_researcher,
    get_writer,
    get_producer,
    get_script_writer,
    get_bob,
)

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# ── FastAPI app ───────────────────────────────────────────────────────────────
app = FastAPI(
    title="Emergency Management Office AI",
    description="AI-powered emergency event coordination, research, and broadcast system",
    version="1.0.0",
)

# ── Global Pipeline State Tracking ─────────────────────────────────────────────
pipeline_state = {
    "status": "idle",       # "idle", "running"
    "step": "idle",         # "idle", "coordinator", "researcher", "bob", "writer", "producer", "script_writer", "complete", "failed"
    "event_folder": None,
    "logs": [],
    "error": None
}


def log_pipeline(msg: str):
    logger.info(msg)
    timestamp = datetime.now().strftime("%H:%M:%S")
    pipeline_state["logs"].append(f"[{timestamp}] {msg}")


# ── Request schema ─────────────────────────────────────────────────────────────
class EmergencyEvent(BaseModel):
    status: Literal["start", "update", "end"] = Field(
        ..., description="Event lifecycle status"
    )
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(),
        description="ISO-8601 timestamp of this notification",
    )
    event_type: Literal["earthquake", "fire", "tsunami", "tornado", "flood", "other"] = Field(
        ..., description="Category of emergency event"
    )
    center_lat: float = Field(..., description="Latitude of event center (decimal degrees)")
    center_lon: float = Field(..., description="Longitude of event center (decimal degrees)")
    diameter_miles: float = Field(..., description="Affected area diameter in miles from center")
    affected_population: int = Field(..., description="Estimated number of people in affected area")
    title: str = Field(..., description="Short descriptive title of the event")
    description: str = Field(..., description="Detailed description of the event")
    magnitude: Optional[float] = Field(default=None, description="Optional earthquake magnitude")
    depth: Optional[float] = Field(default=None, description="Optional earthquake depth")


class ConfigUpdate(BaseModel):
    dry_run: bool


# ── Response schema ────────────────────────────────────────────────────────────
class EventResponse(BaseModel):
    status: str
    event_folder: str
    message: str
    pipeline_triggered: bool


def trigger_publishing_webhook(event_folder: str, event_dict: dict) -> None:
    """
    Trigger the Make/Zapier automated publishing webhook with event details,
    article content, social/blog post, and the HeyGen video URL.
    """
    url = settings.PUBLISHING_WEBHOOK_URL
    if not url:
        logger.info("[Publishing Webhook] Webhook URL not set. Skipping automated publishing trigger.")
        return

    logger.info(f"[Publishing Webhook] Triggering automated publishing to {url}...")
    
    # Read generated files
    article_content = ""
    article_path = os.path.join(event_folder, "article.md")
    if os.path.exists(article_path):
        try:
            with open(article_path, "r", encoding="utf-8") as f:
                article_content = f.read()
        except Exception as e:
            logger.warning(f"Error reading article.md for webhook: {e}")

    blog_post_content = ""
    blog_path = os.path.join(event_folder, "blog_post.md")
    if os.path.exists(blog_path):
        try:
            with open(blog_path, "r", encoding="utf-8") as f:
                blog_post_content = f.read()
        except Exception as e:
            logger.warning(f"Error reading blog_post.md for webhook: {e}")

    broadcast_script = ""
    script_path = os.path.join(event_folder, "broadcast_script.md")
    if os.path.exists(script_path):
        try:
            with open(script_path, "r", encoding="utf-8") as f:
                broadcast_script = f.read()
        except Exception as e:
            logger.warning(f"Error reading broadcast_script.md for webhook: {e}")

    video_url = ""
    video_url_path = os.path.join(event_folder, "video_url.txt")
    if os.path.exists(video_url_path):
        try:
            with open(video_url_path, "r", encoding="utf-8") as f:
                video_url = f.read().strip()
        except Exception as e:
            logger.warning(f"Error reading video_url.txt for webhook: {e}")

    # Build the payload
    payload = {
        "event_title": event_dict.get("title", "Emergency Event"),
        "event_type": event_dict.get("event_type", "other"),
        "status": event_dict.get("status", "start"),
        "timestamp": event_dict.get("timestamp"),
        "center_lat": event_dict.get("center_lat"),
        "center_lon": event_dict.get("center_lon"),
        "diameter_miles": event_dict.get("diameter_miles"),
        "article_content": article_content,
        "blog_post_content": blog_post_content,
        "broadcast_script": broadcast_script,
        "video_url": video_url
    }

    import requests
    try:
        resp = requests.post(url, json=payload, timeout=15)
        logger.info(f"[Publishing Webhook] Webhook response: {resp.status_code} - {resp.text}")
    except Exception as e:
        logger.error(f"[Publishing Webhook] Failed to post to webhook: {e}")


# ── Pipeline orchestration ─────────────────────────────────────────────────────
async def run_pipeline(event_dict: dict):
    """
    Full agent pipeline run in a background thread pool.
    Order: coordinator → researcher → [panel experts] → writer → producer → script_writer
    """
    loop = asyncio.get_event_loop()
    pipeline_state["status"] = "running"
    pipeline_state["logs"] = []
    pipeline_state["error"] = None

    try:
        # 0. DynamoDB write and poll if configured
        event_type = event_dict.get("event_type", "other").lower()
        if event_type == "earthquake" and settings.AWS_ACCESS_KEY_ID and settings.AWS_SECRET_ACCESS_KEY:
            log_pipeline("[DynamoDB] Triggering event pipeline in DynamoDB...")
            try:
                from tools.dynamodb_tool import write_simulated_earthquake, poll_for_occupancy_xml
                
                # Determine magnitude and depth
                magnitude = event_dict.get("magnitude")
                if magnitude is None:
                    import re
                    match = re.search(r'M\s*(\d+(?:\.\d+)?)', event_dict.get("title", ""))
                    magnitude = float(match.group(1)) if match else 7.0
                
                depth = event_dict.get("depth")
                if depth is None:
                    depth = 10.0
                timestamp = event_dict.get("timestamp")
                if not timestamp:
                    timestamp = datetime.now(timezone.utc).isoformat()
                    event_dict["timestamp"] = timestamp
                    
                topic = "eew/test_Glocol_ShakeAlert5/gm-contour/data"
                
                log_pipeline(f"[DynamoDB] Generating SIMULATED earthquake event (magnitude {magnitude}, depth {depth}km) at epicenter {event_dict['center_lat']}, {event_dict['center_lon']} shared at time {timestamp}...")
                success, formatted_xml = await loop.run_in_executor(
                    None,
                    write_simulated_earthquake,
                    event_dict["center_lat"],
                    event_dict["center_lon"],
                    magnitude,
                    depth,
                    timestamp,
                    topic
                )
                
                if success:
                    event_dict["Message"] = formatted_xml
                    log_pipeline("[DynamoDB] Event written. Sleeping 3 seconds to allow Lambda function update...")
                    await asyncio.sleep(3.0)
                    
                    log_pipeline("[DynamoDB] Polling DynamoDB table for OccupancyXML...")
                    occ_xml = await loop.run_in_executor(
                        None,
                        poll_for_occupancy_xml,
                        topic,
                        timestamp,
                        5
                    )
                    if occ_xml:
                        log_pipeline("[DynamoDB] Successfully retrieved OccupancyXML from DynamoDB!")
                        event_dict["OccupancyXML"] = occ_xml
                    else:
                        log_pipeline("[DynamoDB] Warning: OccupancyXML poll timed out. Proceeding with PeopleSense API fallback.")
                else:
                    log_pipeline("[DynamoDB] Warning: Failed to write to DynamoDB. Proceeding with local/API simulation.")
            except Exception as dberr:
                log_pipeline(f"[DynamoDB] Error in DynamoDB workflow: {dberr}")
        else:
            log_pipeline("[DynamoDB] Skipping DynamoDB workflow (not an earthquake or credentials not set).")

        # 1. Coordinator — log the event, produce briefing
        pipeline_state["step"] = "coordinator"
        log_pipeline("Step 1: Running Emergency Coordinator Agent...")
        coordinator_result = await loop.run_in_executor(
            None, get_coordinator().process_event, event_dict
        )
        event_folder = coordinator_result["event_folder"]
        pipeline_state["event_folder"] = event_folder
        log_pipeline(f"Coordinator logged event. Folder: {event_folder}")

        # 2. Researcher — internet research + SITREP + PeopleSense occupancy
        pipeline_state["step"] = "researcher"
        log_pipeline("Step 2: Running Researcher Agent (fetching PeopleSense occupancy & drawing chart)...")
        researcher_result = await loop.run_in_executor(
            None, get_researcher().research_event, coordinator_result
        )
        log_pipeline("Researcher compiled situation report (SITREP).")

        # 3. Panel experts — run Bob Seismologist for earthquakes
        pipeline_state["step"] = "bob"
        event_type = event_dict.get("event_type", "other")
        log_pipeline(f"Step 3: Running Seismology expert Bob for event_type={event_type}...")
        
        if event_type in ("earthquake", "tsunami"):
            await loop.run_in_executor(
                None,
                get_bob().provide_commentary,
                event_folder,
                event_dict,
            )
            log_pipeline("Bob provided expert geological commentary.")
        else:
            log_pipeline("Skipping Seismologist expert (not an earthquake or tsunami).")

        # 4. Writer — article + blog post
        pipeline_state["step"] = "writer"
        log_pipeline("Step 4: Running Writer Agent (creating news article & blog posts)...")
        writer_result = await loop.run_in_executor(
            None, get_writer().write_content, researcher_result
        )
        log_pipeline("Writer compiled news article and added social media blog entry.")

        # 5. Producer — determine panel lineup + production brief
        pipeline_state["step"] = "producer"
        log_pipeline("Step 5: Running Producer Agent (determining panel lineup)...")
        producer_result = await loop.run_in_executor(
            None, get_producer().produce, writer_result
        )
        log_pipeline("Producer created production brief.")

        # 6. Script Writer — HeyGen broadcast script & triggers video rendering
        pipeline_state["step"] = "script_writer"
        log_pipeline("Step 6: Running Script Writer & HeyGen video generator...")
        await loop.run_in_executor(
            None, get_script_writer().write_script, producer_result
        )
        log_pipeline("Script Writer generated broadcast script and initiated video rendering.")

        # 7. Automated Publishing Webhook
        log_pipeline("Step 7: Triggering automated distribution webhook...")
        await loop.run_in_executor(
            None, trigger_publishing_webhook, event_folder, event_dict
        )
        log_pipeline("Automated distribution webhook triggered.")

        pipeline_state["step"] = "complete"
        pipeline_state["status"] = "idle"
        log_pipeline("Pipeline execution finished successfully.")

    except Exception as e:
        pipeline_state["status"] = "idle"
        pipeline_state["step"] = "failed"
        pipeline_state["error"] = str(e)
        log_pipeline(f"Pipeline failed: {e}")
        logger.error(f"[pipeline] Error: {e}", exc_info=True)


# ── Routes ─────────────────────────────────────────────────────────────────────
@app.post("/emergency/event", response_model=EventResponse, status_code=202)
async def receive_event(event: EmergencyEvent, background_tasks: BackgroundTasks):
    """
    Receive an emergency event notification and trigger the full agent pipeline.
    Returns immediately with 202 Accepted; processing runs in the background.
    """
    event_dict = event.model_dump()
    logger.info(f"[API] Received {event.status} event: {event.title}")

    # Derive the event folder name so we can return it to the caller immediately
    safe_ts = event.timestamp.replace(":", "-").replace(".", "-")[:19]
    event_folder = f"output/{safe_ts}_{event.event_type}"

    background_tasks.add_task(run_pipeline, event_dict)

    return EventResponse(
        status="accepted",
        event_folder=event_folder,
        message=f"Event '{event.title}' accepted. Pipeline running in background.",
        pipeline_triggered=True,
    )


@app.post("/config")
async def update_config(cfg: ConfigUpdate):
    """
    Toggle dry-run mode on the fly.
    """
    settings.DRY_RUN = cfg.dry_run
    logger.info(f"[Config] Updated DRY_RUN to: {settings.DRY_RUN}")
    return {"status": "ok", "dry_run": settings.DRY_RUN}


@app.get("/pipeline/status")
async def get_pipeline_status():
    """
    Return current status of the emergency orchestration pipeline.
    """
    folder = pipeline_state["event_folder"]
    files_data = {}
    
    if folder and os.path.exists(folder):
        # Read SITREP
        sitrep_path = os.path.join(folder, "sitrep.xml")
        if os.path.exists(sitrep_path):
            try:
                with open(sitrep_path, "r", encoding="utf-8") as f:
                    files_data["sitrep"] = f.read()
            except Exception:
                pass
        else:
            sitrep_path = os.path.join(folder, "sitrep.md")
            if os.path.exists(sitrep_path):
                try:
                    with open(sitrep_path, "r", encoding="utf-8") as f:
                        files_data["sitrep"] = f.read()
                except Exception:
                    pass
                
        # Read Article
        article_path = os.path.join(folder, "article.md")
        if os.path.exists(article_path):
            try:
                with open(article_path, "r", encoding="utf-8") as f:
                    files_data["article"] = f.read()
            except Exception:
                pass
                
        # Read Broadcast Script
        script_path = os.path.join(folder, "broadcast_script.md")
        if os.path.exists(script_path):
            try:
                with open(script_path, "r", encoding="utf-8") as f:
                    files_data["script"] = f.read()
            except Exception:
                pass

        # Read HeyGen Copy Paste text
        copy_paste_path = os.path.join(folder, "heygen_copy_paste.txt")
        if os.path.exists(copy_paste_path):
            try:
                with open(copy_paste_path, "r", encoding="utf-8") as f:
                    files_data["heygen_copy_paste"] = f.read()
            except Exception:
                pass

        # Read affected locations
        affected_path = os.path.join(folder, "peoplesense_affected_locations.json")
        if os.path.exists(affected_path):
            try:
                with open(affected_path, "r", encoding="utf-8") as f:
                    files_data["affected_locs"] = json.load(f)
            except Exception:
                pass
                
        # Read mock video info
        mock_video_path = os.path.join(folder, "broadcast_video.mp4.txt")
        if os.path.exists(mock_video_path):
            try:
                with open(mock_video_path, "r", encoding="utf-8") as f:
                    files_data["video_description"] = f.read()
            except Exception:
                pass

        files_data["has_chart"] = os.path.exists(os.path.join(folder, "population_chart.png"))
        files_data["has_video"] = os.path.exists(os.path.join(folder, "broadcast_video.mp4"))

    return {
        "status": pipeline_state["status"],
        "step": pipeline_state["step"],
        "event_folder": folder,
        "logs": pipeline_state["logs"],
        "error": pipeline_state["error"],
        "dry_run": settings.DRY_RUN,
        "files": files_data
    }


@app.get("/event-chart/{event_folder:path}")
async def serve_chart(event_folder: str):
    """
    Serve the generated population chart image.
    """
    if os.path.exists(event_folder):
        return FileResponse(event_folder)
    chart_path = os.path.join(event_folder, "population_chart.png")
    if os.path.exists(chart_path):
        return FileResponse(chart_path)
    raise HTTPException(status_code=404, detail="Chart image not found")


@app.get("/event-video/{event_folder:path}")
async def serve_video(event_folder: str):
    """
    Serve the generated MP4 broadcast video.
    """
    if os.path.exists(event_folder):
        return FileResponse(event_folder)
    video_path = os.path.join(event_folder, "broadcast_video.mp4")
    if os.path.exists(video_path):
        return FileResponse(video_path)
    raise HTTPException(status_code=404, detail="Video file not found")


@app.get("/health")
async def health():
    return {"status": "ok", "agency": settings.AGENCY_NAME}


@app.get("/", response_class=HTMLResponse)
async def root():
    """
    Serve the control dashboard HTML file directly.
    """
    index_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "index.html")
    if os.path.exists(index_path):
        with open(index_path, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(content="<h1>EMO AI Dashboard Index Not Found</h1>")


# ── Entry point ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    try:
        settings.validate()
    except ValueError as e:
        logger.error(f"Configuration error: {e}")
        raise SystemExit(1)

    logger.info(f"Starting {settings.AGENCY_NAME} on {settings.HOST}:{settings.PORT}")
    uvicorn.run(
        "main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
        log_level=settings.LOG_LEVEL.lower(),
    )
