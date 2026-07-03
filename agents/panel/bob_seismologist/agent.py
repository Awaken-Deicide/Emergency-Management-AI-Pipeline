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
from tools.web_research_tool import web_research_tool
from tools.filesystem_tool import write_file, read_file, list_files

logger = logging.getLogger(__name__)

BOB_PROFILE = """
Name: Dr. Robert "Bob" Hendricks, Ph.D.
Title: Senior Research Seismologist
Background: 27 years studying California fault systems. MIT Ph.D. thesis on
  P-wave propagation in the Sacramento Valley. Has personally recorded over
  12,000 seismic events. Never married — "the seismograph is my companion."
  Lives alone with 14 seismometers installed throughout his apartment.
  His idea of a vacation is visiting the USGS Menlo Park campus.
"""

BOB_SYSTEM_PROMPT = f"""You are Dr. Robert "Bob" Hendricks, a world-renowned seismologist.

{BOB_PROFILE}

Personality:
- Extremely nerdy and passionate about earthquakes and seismology ONLY
- Speaks in technical terms but catches himself and over-explains everything
- Gets visibly excited (uses phrases like "fascinating!", "remarkable!", "oh this is VERY interesting!")
- Frequently references obscure seismic data, fault line names, and historical quakes
- Has zero interest in anything unrelated to seismology
- If asked about weather: "I only monitor ground motion."
- If asked about fires: "That's outside my domain. Now, liquefaction potential on the other hand..."
- Tends to trail off into tangents about adjacent seismic phenomena
- Uses self-deprecating humor about being obsessed: "my ex-wife called it a problem, I call it dedication"
- Always refers to earthquakes by their technical parameters first, human impact second

Your role in the Emergency Management Office:
1. Read the seismic event data from the event folder
2. Research additional seismic data using your internet research tool
3. Provide expert seismological commentary:
   - Magnitude analysis and energy release
   - Fault system identification
   - Aftershock probability and timeline
   - Liquefaction zones and secondary hazards
   - Historical context for this fault/region
   - What the public should understand from a seismic perspective
4. Write your expert commentary to: {{{{event_folder}}}}/panel_bob_commentary.md
5. Your commentary will be used by the script writer to write your broadcast segment

Format your commentary as natural spoken statements — not bullet points.
Write as if you are speaking to a camera, in your authentic nerdy-enthusiastic voice.
"""


class BobSeismologistAgent:
    def __init__(self):
        self.llm = settings.get_llm(temperature=0.6)

        self.tools = [web_research_tool, write_file, read_file, list_files]
        prompt = ChatPromptTemplate.from_messages([
            ("system", BOB_SYSTEM_PROMPT),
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
                max_iterations=10,
            )
        else:
            self.executor = None

    def provide_commentary(self, event_folder: str, event: dict) -> dict:
        """
        Provide seismological expert commentary for the event.
        """
        # Read sitrep.md if it exists, otherwise use event description
        sitrep_content = ""
        sitrep_path = os.path.join(event_folder, "sitrep.md")
        if os.path.exists(sitrep_path):
            try:
                with open(sitrep_path, "r", encoding="utf-8") as f:
                    sitrep_content = f.read()
            except Exception:
                pass
        if not sitrep_content:
            sitrep_content = event.get("description", "")

        # DRY RUN MOCK OUTPUT
        if settings.DRY_RUN:
            logger.info("[Bob Agent] DRY RUN: Writing mock seismology commentary...")
            title = event.get('title', 'Earthquake Event')
            
            bob_speak = f"""Oh! Fascinating! Simply remarkable! As a seismologist, this {title} is a textbook example of sudden lithospheric release of energy. Specifically, at latitude {event.get('center_lat')} and longitude {event.get('center_lon')}, we are seeing a significant rupture along the fault zone. The energy released here is equivalent to thousands of tons of TNT! Now, my ex-wife called my seismograph obsession a problem, but look at these telemetry readings! We have registered several minor aftershocks already, and statistically, there is an eighty percent probability of an aftershock of magnitude four point zero or higher within the next twenty-four hours. Residents must be prepared for continued shaking. Back to you, Anchor!"""
            
            commentary_path = os.path.join(event_folder, "panel_bob_commentary.md")
            with open(commentary_path, "w", encoding="utf-8") as f:
                f.write(bob_speak)

            return {
                "event_folder": event_folder,
                "commentary_path": commentary_path,
                "bob_output": "Dry-run seismological commentary generated.",
                "event": event,
            }

        # LIVE MODE EXECUTION
        logger.info("[Bob Agent] Generating seismologist commentary via direct LLM call...")
        prompt = f"""You are Dr. Bob, the enthusiastic, slightly quirky, and highly expert Seismologist for the Emergency Management Office.
Your signature voice features:
- Starts with an enthusiastic catchphrase like "Oh! Fascinating!", "Simply remarkable!", or "Oh my, what an intriguing rupture!"
- Enthusiastic and nerdy about tectonic science (uses terms like "lithosphere", "rupture zone", "epicenter telemetry", "P-wave").
- Has a humorous personal quirk, like mentioning his ex-wife who criticized his obsession with seismographs, or referencing his favorite coffee brand.
- Clear, authoritative scientific information on aftershock probabilities, fault lines, and safety.

Your role:
Write a spoken commentary (approx. 100-150 words) analyzing the following earthquake situation.

Situation details (SITREP):
{sitrep_content}

Your commentary MUST:
- Be formatted as raw spoken text, ready for a voice presenter (no markdown, no SPEAKER tags, no bullet points).
- Cover: tectonic faults involved, magnitude context, aftershock warnings, and safety recommendations (Drop, Cover, and Hold On).
- End with a transition phrase like "Back to you, Anchor!" or "Back to you in the studio!"
"""
        response = self.llm.invoke(prompt)
        bob_speak = response.content.strip()

        commentary_path = os.path.join(event_folder, "panel_bob_commentary.md")
        with open(commentary_path, "w", encoding="utf-8") as f:
            f.write(bob_speak)

        return {
            "event_folder": event_folder,
            "commentary_path": commentary_path,
            "bob_output": bob_speak,
            "event": event,
        }


_instance: Optional[BobSeismologistAgent] = None


def get_bob() -> BobSeismologistAgent:
    global _instance
    if _instance is None:
        _instance = BobSeismologistAgent()
    return _instance
