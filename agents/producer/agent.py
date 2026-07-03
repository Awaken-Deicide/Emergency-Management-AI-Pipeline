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

logger = logging.getLogger(__name__)

PRODUCER_PROMPT = """You are the Emergency Broadcast Producer for the Emergency Management Office.

Your role is to:
1. Review the event article and situation report
2. Determine which panel expert(s) are needed based on the event type:
   - Earthquake → Bob (Seismologist)
   - Fire → Fire Chief
   - Tsunami → Bob (Seismologist) + Fire Chief
   - Tornado → Fire Chief
   - Flood → Fire Chief
   - Other → Fire Chief (default)
   - Multi-hazard → all relevant experts
3. Write a production brief to: {{event_folder}}/production_brief.md
   This brief tells the script writer exactly who is speaking, in what order, and what topics each panel member should cover
4. Return the list of panel members needed with their coverage topics

Available panel members:
- Bob (Seismologist): Earthquake magnitude, fault lines, aftershock predictions, seismic history, geological hazards
- Fire Chief: Fire status, containment, evacuation orders, shelter locations, emergency response operations

Production Brief format:
# Production Brief — {{event title}}
**Status:** {{status}}

## Panel Lineup
| Order | Speaker | Role | Topics |
|-------|---------|------|--------|

## Broadcast Segments
1. Anchor intro (30 sec)
2. [Panel member 1 segment] (~60-90 sec)
3. [Panel member 2 segment if applicable] (~60-90 sec)
4. Anchor outro with action items (30 sec)

## Key Messages
[Bullet points of the most critical information to convey]

## Tone Guidance
[Note on urgency level and emotional register appropriate to this event]
"""


class ProducerAgent:
    def __init__(self):
        self.llm = settings.get_llm(temperature=0.2)

        self.tools = [write_file, read_file, list_files]
        prompt = ChatPromptTemplate.from_messages([
            ("system", PRODUCER_PROMPT),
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

    def produce(self, writer_result: dict) -> dict:
        """
        Determine panel lineup and write production brief.
        """
        event_folder = writer_result["event_folder"]
        event = writer_result["event"]
        status = event.get("status", "start")
        title = event.get("title", "Emergency Event")
        event_type = event.get("event_type", "other").lower()

        logger.info("[Producer Agent] Writing production brief in Python...")

        # Determine lineup based on event type
        if "earthquake" in event_type or "tsunami" in event_type:
            lineup = """| 1 | Anchor | News Anchor | Introduction, summary of events, shelter directives |
| 2 | Bob | Seismologist | Fault parameters, aftershock probabilities, seismic historical context |
| 3 | Anchor | News Anchor | Conclusion and emergency help resources |"""
            segments = """1. Anchor intro (30 sec)
2. Dr. Robert "Bob" Hendricks segment (~90 sec)
3. Anchor outro with action items (30 sec)"""
            output_msg = "Seismologist Bob Hendriks selected for panel lineup."
        else:
            lineup = """| 1 | Anchor | News Anchor | Introduction, summary of events, shelter directives |
| 2 | Fire Chief | Emergency Services | Evacuation updates, containment status, shelter coordinates |
| 3 | Anchor | News Anchor | Conclusion and emergency help resources |"""
            segments = """1. Anchor intro (30 sec)
2. Fire Chief segment (~90 sec)
3. Anchor outro with action items (30 sec)"""
            output_msg = "Fire Chief selected for panel lineup."

        brief_text = f"""# Production Brief — {title}
**Status:** {status.upper()}

## Panel Lineup
{lineup}

## Broadcast Segments
{segments}

## Key Messages
- Active emergency event: {title}
- Response assets are coordinating on-site support.
- Public should stay clear of the affected zone.

## Tone Guidance
Highly urgent, serious, but measured and calm. No panic.
"""
        brief_path = os.path.join(event_folder, "production_brief.md")
        with open(brief_path, "w", encoding="utf-8") as f:
            f.write(brief_text)

        return {
            "event_folder": event_folder,
            "production_brief_path": brief_path,
            "producer_output": output_msg,
            "event": event,
        }


_instance: Optional[ProducerAgent] = None


def get_producer() -> ProducerAgent:
    global _instance
    if _instance is None:
        _instance = ProducerAgent()
    return _instance
