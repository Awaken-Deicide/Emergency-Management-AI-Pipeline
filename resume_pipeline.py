import argparse
import asyncio
import json
import os
import sys
import logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("ResumePipeline")

sys.path.append(os.path.abspath(os.path.dirname(__file__)))

from config.settings import settings
from agents.emergency_coordinator.agent import get_coordinator
from agents.researcher.agent import get_researcher
from agents.panel.bob_seismologist.agent import get_bob
from agents.writer.agent import get_writer
from agents.producer.agent import get_producer
from agents.script_writer.agent import get_script_writer

def load_event(event_folder):
    event_path = os.path.join(event_folder, "event_data.json")
    if not os.path.exists(event_path):
        raise FileNotFoundError(f"event_data.json not found in {event_folder}")
    with open(event_path, "r", encoding="utf-8") as f:
        return json.load(f)

async def main():
    parser = argparse.ArgumentParser(description="Resume EMO AI Pipeline from a specific step")
    parser.add_argument("--folder", required=True, help="Path to the event folder (e.g. output/...)")
    parser.add_argument("--start-step", required=True, choices=["coordinator", "researcher", "bob", "writer", "producer", "script_writer"], help="Step to start execution from")
    args = parser.parse_args()

    event_folder = args.folder
    start_step = args.start_step

    if not os.path.exists(event_folder):
        logger.error(f"Event folder {event_folder} does not exist.")
        sys.exit(1)

    logger.info(f"Loading event details from {event_folder}...")
    try:
        event = load_event(event_folder)
    except Exception as e:
        logger.error(f"Failed to load event: {e}")
        sys.exit(1)

    logger.info(f"Resuming pipeline from step: {start_step}")

    # Build results dictionary to feed down the chain
    coordinator_result = {
        "event_folder": event_folder,
        "briefing": f"Resumed Coordinator briefing for folder {event_folder}",
        "event": event
    }

    # Load researcher results if already compiled or run researcher
    research_summary = ""
    sitrep_path = os.path.join(event_folder, "sitrep.md")
    if os.path.exists(sitrep_path):
        try:
            with open(sitrep_path, "r", encoding="utf-8") as f:
                research_summary = f.read()
        except Exception:
            pass

    researcher_result = {
        "event_folder": event_folder,
        "research_summary": research_summary,
        "event": event
    }

    writer_result = {
        "event_folder": event_folder,
        "article_path": os.path.join(event_folder, "article.md"),
        "blog_posts_path": os.path.join(event_folder, "blog_posts.json"),
        "writer_summary": "Resumed writer summary",
        "event": event
    }

    producer_result = {
        "event_folder": event_folder,
        "production_brief_path": os.path.join(event_folder, "production_brief.md"),
        "producer_output": "Resumed producer output",
        "event": event
    }

    # Sequence of execution
    steps = ["coordinator", "researcher", "bob", "writer", "producer", "script_writer"]
    start_index = steps.index(start_step)

    # Step 1: Coordinator
    if start_index <= steps.index("coordinator"):
        logger.info("Executing Step 1: Coordinator...")
        coordinator_result = get_coordinator().process_event(event)

    # Step 2: Researcher
    if start_index <= steps.index("researcher"):
        logger.info("Executing Step 2: Researcher...")
        researcher_result = get_researcher().research_event(coordinator_result)
    else:
        logger.info("Skipping/Reusing Step 2: Researcher")

    # Step 3: Bob Seismologist
    if start_index <= steps.index("bob"):
        event_type = event.get("event_type", "other").lower()
        if event_type in ("earthquake", "tsunami"):
            logger.info("Executing Step 3: Seismology expert Bob...")
            get_bob().provide_commentary(event_folder, event)
        else:
            logger.info("Skipping Step 3: Bob Seismologist (not earthquake/tsunami)")
    else:
        logger.info("Skipping/Reusing Step 3: Bob Seismologist")

    # Step 4: Writer
    if start_index <= steps.index("writer"):
        logger.info("Executing Step 4: Writer...")
        writer_result = get_writer().write_content(researcher_result)
    else:
        logger.info("Skipping/Reusing Step 4: Writer")

    # Step 5: Producer
    if start_index <= steps.index("producer"):
        logger.info("Executing Step 5: Producer...")
        producer_result = get_producer().produce(writer_result)
    else:
        logger.info("Skipping/Reusing Step 5: Producer")

    # Step 6: Script Writer
    if start_index <= steps.index("script_writer"):
        logger.info("Executing Step 6: Script Writer...")
        get_script_writer().write_script(producer_result)
    else:
        logger.info("Skipping Step 6: Script Writer")

    # Step 7: Automated Webhook Publishing
    logger.info("Executing Step 7: Triggering automated distribution webhook...")
    try:
        from main import trigger_publishing_webhook
        trigger_publishing_webhook(event_folder, event)
    except Exception as wh_ex:
        logger.error(f"Failed to trigger publishing webhook: {wh_ex}")

    logger.info("Pipeline execution finished successfully.")

if __name__ == "__main__":
    asyncio.run(main())
