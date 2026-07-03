import logging
import os
from typing import Optional

try:
    from langchain.agents import create_tool_calling_agent, AgentExecutor
except ImportError:
    from langchain_classic.agents import create_tool_calling_agent, AgentExecutor
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_google_genai import ChatGoogleGenerativeAI

from config.settings import settings
from tools.filesystem_tool import write_file, read_file, list_files
from tools.heygen_video_tool import generate_heygen_video

logger = logging.getLogger(__name__)

SCRIPT_WRITER_PROMPT = """You are the Emergency Broadcast Script Writer for the Emergency Management Office.

Your role is to write a concise broadcast script suitable for a 30-second to 1-minute HeyGen avatar video (approx. 75–150 words total).

Key requirements:
1. Introduction:
   - Begin the broadcast with a professional AI News Anchor introduction. Introduce yourself using one of these names:
     * "Maya" (Female, warm and professional): "Hi, I'm Maya, your AI News Anchor."
     * "Orion" (Male, strong and confident): "I'm Orion, your AI News Anchor."
     * "Nova" (Female, modern AI feel): "Hi, I'm Nova, your AI News Anchor."
   - DO NOT include "powered by AI4PSEM.org" or "AI for PSEM" in the spoken text.
2. Simulation Status:
   - Check if the event is a simulated event (indicated in the event title, description, or coordinator briefing).
   - If it is simulated, you MUST clearly state in the opening sentence that this is a SIMULATED emergency update and state the exact time the event was shared/generated.
3. Content:
   - Spoken by a single presenter (e.g., Anchor or Emergency Management Officer) so that it can be pasted into the HeyGen free tier browser app as a single scene.
   - Focus on PeopleSense occupancy data — mention the capacity/derived count numbers simply and give actionable advice to mitigate crowding (e.g. directing evacuees away from overcrowded locations to less populated ones).
   - Keep the tone helpful, simple, and direct. Do not sound overly dramatic or sensationalized like a sensational news channel.
4. HeyGen script styling:
   - Plain prose, no markdown formatting (bold, italics, headers) in the spoken text.
   - Natural spoken language — short sentences, clear phrasing.
   - Pauses indicated with [PAUSE] markers (sparingly).
   - Numbers spelled out: "seven point zero" instead of "7.0", "ninety percent" instead of "90%".
   - Avoid symbols: use "degrees" instead of "°", "percent" instead of "%".

Files to write:
- {{event_folder}}/broadcast_script.md: Write the full script formatted with a speaker tag, e.g., "** SPEAKER: Anchor **" at the top and standard header details.
- {{event_folder}}/heygen_copy_paste.txt: Write ONLY the raw spoken prose (no SPEAKER tags, no headers, no metadata) so the user can copy-paste it directly into the HeyGen web browser app.

After writing both files, call the generate_heygen_video tool to complete the workflow.
"""


class ScriptWriterAgent:
    def __init__(self):
        self.llm = settings.get_llm(temperature=0.3)

        self.tools = [write_file, read_file, list_files, generate_heygen_video]
        prompt = ChatPromptTemplate.from_messages([
            ("system", SCRIPT_WRITER_PROMPT),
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
                max_iterations=8,
            )
        else:
            self.executor = None

    def write_script(self, producer_result: dict) -> dict:
        """
        Write the HeyGen broadcast script based on the article and production brief.
        """
        import json
        from datetime import datetime, timezone
        event_folder = producer_result["event_folder"]
        event = producer_result["event"]
        status = event.get('status', 'start')
        title = event.get('title', 'Emergency Event')
        
        timestamp_str = event.get("timestamp") or datetime.now(timezone.utc).isoformat()
        is_sim = "simulated" in title.lower() or "simulated" in event.get("description", "").lower() or "showcase" in title.lower()
        is_simulated = True if (settings.DRY_RUN or is_sim) else False

        # Try to read occupancy data if available, to make the script realistic
        locs = []
        try:
            affected_path = os.path.join(event_folder, "peoplesense_affected_locations.json")
            if os.path.exists(affected_path):
                with open(affected_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    locs = data.get("locations", [])
        except Exception as e:
            logger.error(f"Error reading occupancy data for script: {e}")

        # Check if it is a FCUSD event
        is_fcusd_event = "FCUSD" in title or "fcusd" in title.lower() or any(
            "FCUSD" in str(l.get("LocationID")) or 
            "VDLHS" in str(l.get("LocationID")) or 
            "CHS" in str(l.get("LocationID")) or 
            "FHS" in str(l.get("LocationID"))
            for l in locs
        )

        # DRY RUN MOCK OUTPUT
        if settings.DRY_RUN:
            logger.info("[Script Writer Agent] DRY RUN: Writing mock broadcast script and triggering video...")

            # Parse magnitude for spoken spelling
            import re
            mag_str = "seven point zero"
            match = re.search(r'M\s*(\d+(?:\.\d+)?)', title)
            if match:
                val = float(match.group(1))
                if val == 7.3:
                    mag_str = "seven point three"
                elif val == 7.0:
                    mag_str = "seven point zero"
                else:
                    mag_str = f"{int(val)} point {int((val - int(val))*10)}"

            # Format 3-scene dry-run script
            scene1_text = (
                f"Hi, I'm Maya, your AI News Anchor. We are broadcasting a simulated emergency update regarding a simulated earthquake, "
                f"shared at {timestamp_str}. This broadcast is powered by PeopleSense dot A-I, and created by F-C-U-S-D students. "
                f"Here is seismologist Doctor Bob Hendricks with our first update."
            )
            
            # School occupancy text
            school_texts = []
            if locs:
                mmi_schools = []
                for l in locs:
                    name = l.get("GroupID") or l.get("LocationID", "")
                    name = name.replace("_", " ").replace("-", " ")
                    occ = l.get("ParsedOccupancy", 0)
                    mmi = l.get("MMI", "Unknown")
                    try:
                        mmi_val = float(mmi) if mmi != "Unknown" and mmi != "null" else 0.0
                    except ValueError:
                        mmi_val = 0.0
                    mmi_schools.append((name, occ, mmi_val))
                mmi_schools.sort(key=lambda x: x[2], reverse=True)
                for name, occ, mmi in mmi_schools[:2]:
                    mmi_word = "five" if mmi >= 5.0 else "four"
                    school_texts.append(f"the {name} is experiencing intensity level {mmi_word} with {occ} people present")
            
            school_info = ""
            if school_texts:
                school_info = " Currently, " + " and ".join(school_texts) + "."
            else:
                school_info = " Local school properties are currently being assessed for safety."

            scene2_text = (
                f"Thank you Maya. Live telemetry confirms a major magnitude {mag_str} earthquake has occurred near the F-C-U-S-D region.{school_info} "
                f"Historically, this area has experienced similar activity, such as the regional earthquake recorded near Davis."
            )
            
            scene3_text = (
                "Thank you Bob. All residents and school personnel in the area are advised to Drop, Cover, and Hold On. "
                "Please stay clear of potentially unstable structures and prepare for aftershocks. We will share more details as they arrive."
            )

            script_text = f"""UPDATE #1 — {timestamp_str}
 
** SPEAKER: Anchor **
{scene1_text}

** SPEAKER: Bob **
{scene2_text}

** SPEAKER: Anchor **
{scene3_text}
"""
            script_path = os.path.join(event_folder, "broadcast_script.md")
            with open(script_path, "w", encoding="utf-8") as f:
                f.write(script_text)

            copy_paste_text = f"""[Scene 1 - Anchor Maya]
{scene1_text}

[Scene 2 - Seismologist Bob]
{scene2_text}

[Scene 3 - Anchor Maya]
{scene3_text}"""
            copy_paste_path = os.path.join(event_folder, "heygen_copy_paste.txt")
            with open(copy_paste_path, "w", encoding="utf-8") as f:
                f.write(copy_paste_text)

            # Directly call HeyGen video tool (mock)
            video_status = generate_heygen_video.func(event_folder)

            return {
                "event_folder": event_folder,
                "script_path": script_path,
                "script_writer_output": f"Dry-run broadcast script generated. Video status: {video_status}",
                "event": event,
            }

        # LIVE MODE EXECUTION
        logger.info("[Script Writer Agent] Writing broadcast script via direct LLM call...")
        
        # Read article
        article_content = ""
        article_path = os.path.join(event_folder, "article.md")
        if os.path.exists(article_path):
            try:
                with open(article_path, "r", encoding="utf-8") as f:
                    article_content = f.read()
            except Exception:
                pass

        # Read Bob's commentary
        bob_commentary = ""
        bob_path = os.path.join(event_folder, "panel_bob_commentary.md")
        if os.path.exists(bob_path):
            try:
                with open(bob_path, "r", encoding="utf-8") as f:
                    bob_commentary = f.read()
            except Exception:
                pass

        prompt = f"""You are the Emergency Broadcast Script Writer for the Emergency Management Office.
Your role is to write a structured, professional, and clear 3-scene broadcast script for our AI news anchors: Anchor (Maya) and Seismologist (Bob).
The entire script should take approximately 1 minute to read (about 120-180 words total).

Introduction details:
- Begin the broadcast with a professional AI News Anchor introduction. Introduce yourself using one of these names:
  * "Maya" (Female, warm and professional): "Hi, I'm Maya, your AI News Anchor."
  * "Orion" (Male, strong and confident): "I'm Orion, your AI News Anchor."
  * "Nova" (Female, modern AI feel): "Hi, I'm Nova, your AI News Anchor."
- If the event is a simulated event (Is Simulated: {is_simulated}), you MUST clearly state in the opening sentence that this is a SIMULATED emergency update and state the exact time the event was shared/generated ({timestamp_str}).
- In the introduction, explicitly mention: "This broadcast is powered by PeopleSense dot A-I and created by F-C-U-S-D students."

Structure & Content (exactly 3 scenes):
Scene 1: ** SPEAKER: Anchor ** (Maya/Orion/Nova)
- Introduce yourself and state the emergency event details.
- Mention the simulation status and generation timestamp if simulated.
- State that the broadcast is powered by PeopleSense dot A-I, and created by F-C-U-S-D students.
- Introduce Seismologist Bob Hendricks for the expert update.

Scene 2: ** SPEAKER: Bob **
- Live telemetry update on the earthquake magnitude and epicenter.
- Present the specific PeopleSense occupancy numbers (e.g. number of people currently present) at the top affected school/building locations. Explicitly name the schools/locations and state their actual occupancy numbers (e.g., "Folsom High School has three hundred people present").
- Recommend directing evacuees away from those crowded buildings to less crowded areas, explicitly naming a less occupied school/location as a safer alternative (e.g., "evacuate to Cordova Villa Elementary which has only fifty people present").
- Mention the historical Sacramento Valley seismic activity in the area (referencing the historical Davis earthquake of magnitude five point seven from July 2026, or general Sacramento/Davis faults).
- Transition back to the Anchor.

Scene 3: ** SPEAKER: Anchor **
- Directives to the public: Drop, Cover, and Hold On.
- Advise staying clear of unstable structures and preparing for potential aftershocks.
- Close the broadcast.

Context:
Event Title: {title}
Event Status: {status}
Event Timestamp: {timestamp_str}
Article Content:
{article_content}
Seismology Commentary (Dr. Bob):
{bob_commentary}
PeopleSense Affected Locations:
{json.dumps(locs, indent=2)}

Formatting Rules for HeyGen:
- Plain prose, no markdown formatting (bold, italics, headers) in the spoken text of the scene.
- Natural spoken language — short sentences, clear phrasing.
- Pauses indicated with [PAUSE] markers (sparingly).
- Numbers spelled out: "seven point zero" instead of "7.0", "ninety percent" instead of "90%".
- Avoid symbols: use "degrees" instead of "°", "percent" instead of "%".

Your response MUST use the exact delimiters '=== BROADCAST_SCRIPT ===' and '=== HEYGEN_TEXT ==='.

Format:
=== BROADCAST_SCRIPT ===
UPDATE #1 — {timestamp_str}
 
** SPEAKER: Anchor **
[Scene 1 text]

** SPEAKER: Bob **
[Scene 2 text]

** SPEAKER: Anchor **
[Scene 3 text]

=== HEYGEN_TEXT ===
[Copy of the complete BROADCAST_SCRIPT without the headers or delimiters, preserving the ** SPEAKER: name ** tags so it can be parsed into scenes.]
"""
        response = self.llm.invoke(prompt)
        full_content = response.content.strip()

        broadcast_script = ""
        heygen_text = ""

        if "=== BROADCAST_SCRIPT ===" in full_content and "=== HEYGEN_TEXT ===" in full_content:
            parts = full_content.split("=== HEYGEN_TEXT ===")
            heygen_text = parts[1].strip()
            broadcast_script = parts[0].replace("=== BROADCAST_SCRIPT ===", "").strip()
        elif "=== BROADCAST_SCRIPT ===" in full_content:
            broadcast_script = full_content.replace("=== BROADCAST_SCRIPT ===", "").strip()
            heygen_text = broadcast_script.split("** SPEAKER: Anchor **")[-1].strip()
        else:
            broadcast_script = f"UPDATE #1 — {timestamp_str}\n\n** SPEAKER: Anchor **\n{full_content}"
            heygen_text = full_content

        script_path = os.path.join(event_folder, "broadcast_script.md")
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(broadcast_script)

        copy_paste_path = os.path.join(event_folder, "heygen_copy_paste.txt")
        with open(copy_paste_path, "w", encoding="utf-8") as f:
            f.write(heygen_text)

        # Call HeyGen video generation tool
        video_outcome = ""
        try:
            video_outcome = generate_heygen_video.func(event_folder)
        except Exception as ve:
            logger.warning(f"[Script Writer] HeyGen video generation failed: {ve}")
            video_outcome = f"Error: {ve}"

        return {
            "event_folder": event_folder,
            "script_path": script_path,
            "script_writer_output": f"Broadcast script written. HeyGen outcome: {video_outcome}",
            "event": event,
        }


_instance: Optional[ScriptWriterAgent] = None


def get_script_writer() -> ScriptWriterAgent:
    global _instance
    if _instance is None:
        _instance = ScriptWriterAgent()
    return _instance
