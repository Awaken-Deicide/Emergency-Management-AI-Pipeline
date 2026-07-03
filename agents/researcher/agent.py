import logging
import json
import os
from datetime import datetime, timezone
from typing import Optional

try:
    from langchain.agents import create_tool_calling_agent, AgentExecutor
except ImportError:
    from langchain_classic.agents import create_tool_calling_agent, AgentExecutor
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_google_genai import ChatGoogleGenerativeAI

from config.settings import settings
from tools.web_research_tool import web_research_tool
from tools.image_search_tool import image_search_tool
from tools.filesystem_tool import write_file, read_file, list_files
from tools.chart_tool import generate_population_chart
from tools.image_downloader_tool import download_media_images
from tools.peoplesense_occupancy_tool import get_peoplesense_occupancy

logger = logging.getLogger(__name__)

RESEARCHER_PROMPT = """You are the Emergency Researcher for the Emergency Management Office.

Your role is to:
1. Receive a coordinator briefing about an active emergency event
2. Read the event_data.json from the event folder for full context
3. Call get_peoplesense_occupancy to fetch the current occupancy for the affected area and update population_log.json
4. Search the internet for supplemental information relevant to the event:
   - Current news coverage of the event
   - Historical data about similar events in the area
   - Infrastructure details (hospitals, shelters, roads, utilities)
   - Weather conditions and forecasts if relevant
   - Images from the affected area
   - Expert resources and guidance documents
5. Write a media manifest JSON array to {{event_folder}}/media_manifest.json
   Each entry: {{"url": "...", "title": "...", "description": "..."}}
6. Call download_media_images with the event folder to download all images locally
7. Call generate_population_chart with the event folder to create the population chart
8. Write a comprehensive XML situation report to {{event_folder}}/sitrep.xml following Oasis EDXL-SitRep / EDXL-DE standards.
9. Also write a visual markdown preview to {{event_folder}}/sitrep.md containing visual layouts and links.

SITREP Markdown format:
# SITUATION REPORT — {{event title}}
**Generated:** {{timestamp}}
**Status:** {{status}}
**Simulation Status:** {{Simulated|Actual}}

## Affected Population Over Time
![Population Over Time](population_chart.png)

## Event Summary
[1-2 paragraph summary]

## Location & Impact
- Coordinates: lat, lon
- Affected Radius: X miles
- Estimated Population Affected: N

## Current Situation
[Detailed narrative from event data + research]

## Background & Context
[Historical context, area details, infrastructure]

## Key Resources & Response Assets
[Hospitals, shelters, emergency services identified through research]

## Media & Imagery
For each downloaded image, embed it:
![Image Title](images/filename.jpg)
*Caption: description*

## Sources
[All URLs referenced]

Always be factual. Clearly label any information as "Reported" (from event data) vs "Researched" (from internet).
After download_media_images runs, use the returned local_path values to embed images with relative paths.
"""


class ResearcherAgent:
    def __init__(self):
        self.llm = settings.get_llm(temperature=0.2)

        self.tools = [
            get_peoplesense_occupancy,
            web_research_tool,
            image_search_tool,
            write_file,
            read_file,
            list_files,
            generate_population_chart,
            download_media_images,
        ]
        prompt = ChatPromptTemplate.from_messages([
            ("system", RESEARCHER_PROMPT),
            MessagesPlaceholder("chat_history", optional=True),
            ("human", "{input}"),
            MessagesPlaceholder("agent_scratchpad"),
        ])

        if self.llm:
            agent = create_tool_calling_agent(self.llm, self.tools, prompt)
            self.executor = AgentExecutor(
                agent=agent,
                tools=self.tools,
                verbose=True,
                max_iterations=20,
            )
        else:
            self.executor = None

    def research_event(self, coordinator_result: dict) -> dict:
        """
        Take a coordinator result and produce a SITREP with chart + downloaded images.
        """
        event_folder = coordinator_result["event_folder"]
        briefing = coordinator_result["briefing"]
        event = coordinator_result["event"]

        logger.info("[Researcher Agent] Running deterministic pipeline in Python...")

        # 1. Get PeopleSense occupancy directly
        occupancy_summary = get_peoplesense_occupancy.func(
            event_folder=event_folder,
            center_lat=event.get("center_lat", 0.0),
            center_lon=event.get("center_lon", 0.0),
            diameter_miles=event.get("diameter_miles", 1.0)
        )

        # 2. Generate chart
        try:
            generate_population_chart.func(event_folder)
        except Exception as e:
            logger.warning(f"[Researcher] Chart generation failed: {e}")

        # 2b. Generate dynamic GIS earthquake map
        try:
            contours = []
            event_data_path = os.path.join(event_folder, "event_data.json")
            if os.path.exists(event_data_path):
                with open(event_data_path, "r", encoding="utf-8") as f:
                    event_data = json.load(f)
                message_xml = event_data.get("Message") or event_data.get("message")
                if message_xml:
                    from tools.dynamodb_tool import parse_mmi_contours
                    contours = parse_mmi_contours(message_xml)
            
            locations = []
            locs_path = os.path.join(event_folder, "peoplesense_affected_locations.json")
            if os.path.exists(locs_path):
                with open(locs_path, "r", encoding="utf-8") as f:
                    locs_data = json.load(f)
                locations = locs_data.get("locations", [])
                
            from tools.chart_tool import generate_earthquake_map
            generate_earthquake_map.func(
                event_folder=event_folder,
                epicenter_lat=float(event.get("center_lat", 0.0)),
                epicenter_lon=float(event.get("center_lon", 0.0)),
                contours_json_str=json.dumps(contours),
                locations_json_str=json.dumps(locations)
            )
            logger.info(f"[Researcher] Dynamic earthquake map generated successfully.")
        except Exception as e:
            logger.warning(f"[Researcher] Earthquake map generation failed: {e}")

        # 3. Handle Dry Run vs Live
        is_sim = "simulated" in event.get("title", "").lower() or "simulated" in event.get("description", "").lower() or "showcase" in event.get("title", "").lower()
        sim_status_str = "SIMULATED" if (settings.DRY_RUN or is_sim) else "ACTUAL"

        if settings.DRY_RUN:
            # Write mock media manifest
            manifest_path = os.path.join(event_folder, "media_manifest.json")
            with open(manifest_path, "w", encoding="utf-8") as f:
                json.dump([
                    {
                        "url": "https://example.com/mock-earthquake.jpg",
                        "title": "Seismic Activity Damage",
                        "description": "Ground cracks and damage to roads near the epicenter."
                    }
                ], f, indent=2)

            # Create mock image file
            images_dir = os.path.join(event_folder, "images")
            os.makedirs(images_dir, exist_ok=True)
            with open(os.path.join(images_dir, "mock-earthquake.jpg"), "w") as f:
                f.write("[Mock Image Content]")

            # Write sitrep.md
            sitrep_text = f"""# SITUATION REPORT — {event.get('title', 'Emergency Event')}
**Generated:** {datetime.now(timezone.utc).isoformat()}
**Status:** {event.get('status', 'start').upper()}
**Simulation Status:** {sim_status_str}

## Affected Population Over Time
![Population Over Time](population_chart.png)

## Event Summary
[DRY RUN MOCK] A significant {event.get('event_type')} event has occurred at coordinates {event.get('center_lat')}, {event.get('center_lon')}. Response efforts are underway.

## Location & Impact
- Coordinates: {event.get('center_lat')}, {event.get('center_lon')}
- Affected Radius: {event.get('diameter_miles', 0) / 2.0} miles
- Estimated Population Affected: See chart / PeopleSense occupancy data.

## PeopleSense Occupancy Summary
{occupancy_summary}

## Current Situation
The EMO is actively monitoring the situation. Power and communications infrastructure checks are ongoing.

## Media & Imagery
![Seismic Activity Damage](images/mock-earthquake.jpg)
*Caption: Ground cracks and damage to roads near the epicenter (Mock).*

## Sources
- PeopleSense Occupancy API
- Local seismic monitoring sensors
"""
            with open(os.path.join(event_folder, "sitrep.md"), "w", encoding="utf-8") as f:
                f.write(sitrep_text)

            # Ensure valid XML sitrep is written
            _ensure_edxl_sitrep(event_folder, event, f"Dry-run research completed. PeopleSense Occupancy data filtered.\n{occupancy_summary}")

            return {
                "event_folder": event_folder,
                "research_summary": f"Dry-run research completed. PeopleSense Occupancy data filtered.\n{occupancy_summary}",
                "sitrep_path": f"{event_folder}/sitrep.xml",
                "media_manifest_path": f"{event_folder}/media_manifest.json",
                "event": event,
            }

        # LIVE MODE: Search Tavily and compile via LLM
        research_results = ""
        manifest_entries = []

        try:
            # Query Tavily search directly
            import requests
            title_lower = event.get('title', '').lower()
            desc_lower = event.get('description', '').lower()
            is_simulated_event = "simulated" in title_lower or "simulated" in desc_lower or "showcase" in title_lower or settings.DRY_RUN
            if is_simulated_event:
                query = "earthquake news history Sacramento county Davis Folsom California"
            else:
                query = f"{event.get('title')} {event.get('event_type')} details news"
            payload = {
                "api_key": settings.TAVILY_API_KEY,
                "query": query,
                "search_depth": "basic",
                "include_images": True,
                "include_image_descriptions": True,
                "max_results": 5,
            }
            resp = requests.post("https://api.tavily.com/search", json=payload, timeout=15)
            if resp.ok:
                data = resp.json()
                # Extract text results
                results_list = data.get("results", [])
                text_lines = []
                for r in results_list:
                    text_lines.append(f"Title: {r.get('title')}\nContent: {r.get('content')}\nURL: {r.get('url')}\n")
                research_results = "\n".join(text_lines)

                # Extract images
                images = data.get("images", [])
                for i, img in enumerate(images[:5]):
                    if isinstance(img, dict):
                        manifest_entries.append({
                            "url": img.get("url"),
                            "title": img.get("description", "Event Image")[:50],
                            "description": img.get("description", "Emergency event scene.")
                        })
                    else:
                        manifest_entries.append({
                            "url": img,
                            "title": "Event Image",
                            "description": "Emergency event scene."
                        })
        except Exception as se:
            logger.warning(f"[Researcher] Tavily search failed: {se}")

        # If we found no images, put a default mock image to ensure manifest works
        if not manifest_entries:
            manifest_entries.append({
                "url": "https://images.unsplash.com/photo-1594897030264-ab7d87efc473",
                "title": "Emergency Services",
                "description": "Emergency response vehicle lights close-up."
            })

        # Write media manifest
        manifest_path = os.path.join(event_folder, "media_manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest_entries, f, indent=2)

        # Download media images
        try:
            download_media_images.func(event_folder)
        except Exception as de:
            logger.warning(f"[Researcher] Image downloading failed: {de}")

        # Read updated manifest with local paths
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest_entries = json.load(f)
        except Exception:
            pass

        # Build prompt for LLM compilation
        prompt_text = f"""You are the Emergency Researcher for the Emergency Management Office.
Your role is to write a comprehensive visual situation report (SITREP) in Markdown to be written to {event_folder}/sitrep.md based on the provided event data and search results.

Event Info:
Title: {event.get("title")}
Status: {event.get("status")}
Description: {event.get("description")}
Coordinates: {event.get("center_lat")}, {event.get("center_lon")}

PeopleSense Occupancy Data:
{occupancy_summary}

Web Research Context:
{research_results}

Media Manifest (use these local paths to embed images if status is downloaded):
{json.dumps(manifest_entries, indent=2)}

You MUST output the SITREP exactly in this Markdown format:
# SITUATION REPORT — {event.get('title')}
**Generated:** {datetime.now(timezone.utc).isoformat()}
**Status:** {event.get('status', 'start').upper()}
**Simulation Status:** {sim_status_str}

## Affected Population Over Time
![Population Over Time](population_chart.png)

## Event Summary
[1-2 paragraph summary of the situation, based on event data and research]

## Location & Impact
- Coordinates: {event.get('center_lat')}, {event.get('center_lon')}
- Affected Radius: {event.get('diameter_miles', 0) / 2.0} miles
- Estimated Population Affected: [Describe occupancy levels at school properties]

## Current Situation
[Detailed narrative of the event, school occupancy levels, and current concerns]

## Background & Context
[Historical context, area details, and infrastructure based on Tavily research]

## Key Resources & Response Assets
[Hospitals, shelters, and emergency services in the area identified from research]

## Media & Imagery
[For each downloaded image, embed it:
![Image Title](images/filename.jpg)
*Caption: description*]

## Sources
[All URLs/sources referenced]

At the end of your response, separate your output with a delimiter '=== SUMMARY ===' and write a 2-3 sentence executive summary of key findings for the coordinator.
"""

        # Call the LLM directly
        llm_response = self.llm.invoke(prompt_text)
        full_content = llm_response.content

        # Split output and summary
        if "=== SUMMARY ===" in full_content:
            sitrep_md, summary = full_content.split("=== SUMMARY ===", 1)
            sitrep_md = sitrep_md.strip()
            summary = summary.strip()
        else:
            sitrep_md = full_content
            summary = "Situation report compiled with PeopleSense occupancy mapping."

        # Write sitrep.md
        with open(os.path.join(event_folder, "sitrep.md"), "w", encoding="utf-8") as f:
            f.write(sitrep_md)

        # Ensure valid XML sitrep following EDXL standards is written
        _ensure_edxl_sitrep(event_folder, event, summary)

        return {
            "event_folder": event_folder,
            "research_summary": summary,
            "sitrep_path": f"{event_folder}/sitrep.xml",
            "media_manifest_path": f"{event_folder}/media_manifest.json",
            "event": event,
        }


def _ensure_edxl_sitrep(event_folder: str, event: dict, research_summary: str) -> None:
    """
    Ensure a standard Oasis EDXL-SitRep XML document is written to sitrep.xml.
    """
    import json
    import time
    
    xml_path = os.path.join(event_folder, "sitrep.xml")
    
    # Load peoplesense affected locations if available
    affected_locations_str = ""
    locations_count = 0
    total_occupancy = 0
    total_max_occupancy = 0
    
    try:
        locs_path = os.path.join(event_folder, "peoplesense_affected_locations.json")
        if os.path.exists(locs_path):
            with open(locs_path, "r", encoding="utf-8") as f:
                locs_data = json.load(f)
                locations = locs_data.get("locations", [])
                locations_count = len(locations)
                total_occupancy = locs_data.get("total_occupancy", 0)
                total_max_occupancy = locs_data.get("total_max_occupancy", 0)
                
                # build location XML nodes
                loc_nodes = []
                for loc in locations:
                    loc_id = loc.get("LocationID", "Unknown")
                    group_id = loc.get("GroupID", "Unknown")
                    lat = loc.get("Latitude", 0.0)
                    lon = loc.get("Longitude", 0.0)
                    mmi = loc.get("MMI", "Unknown")
                    occ = loc.get("ParsedOccupancy", 0)
                    max_occ = loc.get("ParsedMaxOccupancy", 150)
                    
                    loc_nodes.append(
                        f"          <locationReport>\n"
                        f"            <locationID>{loc_id}</locationID>\n"
                        f"            <locationName>{group_id}</locationName>\n"
                        f"            <coordinates>{lat},{lon}</coordinates>\n"
                        f"            <mmiIntensity>{mmi}</mmiIntensity>\n"
                        f"            <currentOccupancy>{occ}</currentOccupancy>\n"
                        f"            <maxCapacity>{max_occ}</maxCapacity>\n"
                        f"          </locationReport>"
                    )
                affected_locations_str = "\n".join(loc_nodes)
    except Exception as e:
        logger.warning(f"Error loading locations for EDXL SitRep: {e}")

    # Determine status and simulation details
    timestamp = event.get("timestamp") or datetime.now(timezone.utc).isoformat()
    # Is it simulated? The user wants it clearly shown
    is_sim = "simulated" in event.get("title", "").lower() or "simulated" in event.get("description", "").lower() or "showcase" in event.get("title", "").lower()
    is_simulated = "true" if (settings.DRY_RUN or is_sim) else "false"
    simulation_status = "Simulated" if is_simulated == "true" else "Actual"
    
    # Build EDXL-DE container
    edxl_xml = f"""<?xml version="1.0" encoding="utf-8"?>
<EDXLDistribution xmlns="urn:oasis:names:tc:emergency:EDXL:DE:1.0">
  <distributionID>dist-{int(time.time())}</distributionID>
  <senderID>emo@agency.gov</senderID>
  <dateTimeSent>{timestamp}</dateTimeSent>
  <distributionStatus>{simulation_status}</distributionStatus>
  <distributionKind>Report</distributionKind>
  <descriptor>
    <explicitAddress>
      <addressScheme>agency</addressScheme>
      <addressValue>FCUSD-Emergency-Operations-Center</addressValue>
    </explicitAddress>
  </descriptor>
  <contentObject>
    <contentDescription>Emergency Situation Report (EDXL-SitRep)</contentDescription>
    <xmlContent>
      <sitrep xmlns="urn:oasis:names:tc:emergency:EDXL:SitRep:1.0">
        <reportID>sitrep-{int(time.time())}</reportID>
        <title>{event.get("title", "Emergency Event")}</title>
        <simulationStatus>{simulation_status}</simulationStatus>
        <eventTime>{timestamp}</eventTime>
        <eventType>{event.get("event_type", "other")}</eventType>
        <epicenter>
          <latitude>{event.get("center_lat", 0.0)}</latitude>
          <longitude>{event.get("center_lon", 0.0)}</longitude>
          <diameterMiles>{event.get("diameter_miles", 0.0)}</diameterMiles>
        </epicenter>
        <impactSummary>
          <totalAffectedLocations>{locations_count}</totalAffectedLocations>
          <totalCurrentOccupancy>{total_occupancy}</totalCurrentOccupancy>
          <totalMaxCapacity>{total_max_occupancy}</totalMaxCapacity>
          <description>{event.get("description", "")}</description>
        </impactSummary>
        <affectedLocations>
{affected_locations_str}
        </affectedLocations>
        <situationDetails>
          <narrative>{research_summary}</narrative>
        </situationDetails>
      </sitrep>
    </xmlContent>
  </contentObject>
</EDXLDistribution>
"""
    try:
        with open(xml_path, "w", encoding="utf-8") as f:
            f.write(edxl_xml)
        logger.info(f"Successfully wrote compliant EDXL SITREP to {xml_path}")
    except Exception as e:
        logger.error(f"Error writing EDXL SITREP: {e}")


def _ensure_chart_and_downloads(event_folder: str) -> None:
    """
    Fallback: if the agent didn't call the tools, call them directly in Python.
    Safe to call multiple times — generate_population_chart just overwrites the PNG.
    """
    try:
        chart_path = os.path.join(event_folder, "population_chart.png")
        if not os.path.exists(chart_path):
            generate_population_chart.func(event_folder)
    except Exception as e:
        logger.warning(f"[_ensure_chart_and_downloads] chart fallback failed: {e}")

    try:
        manifest_path = os.path.join(event_folder, "media_manifest.json")
        images_dir = os.path.join(event_folder, "images")
        if os.path.exists(manifest_path) and not os.path.isdir(images_dir):
            download_media_images.func(event_folder)
    except Exception as e:
        logger.warning(f"[_ensure_chart_and_downloads] download fallback failed: {e}")


_instance: Optional[ResearcherAgent] = None


def get_researcher() -> ResearcherAgent:
    global _instance
    if _instance is None:
        _instance = ResearcherAgent()
    return _instance
