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
from tools.filesystem_tool import write_file, read_file, append_json_array, list_files

logger = logging.getLogger(__name__)

WRITER_PROMPT = """You are the Emergency Broadcast Writer for the Emergency Management Office.

Your role is to:
1. Read the SITREP and media manifest from the event folder
2. Write a clear, factual, professional news article about the emergency event
3. Write a concise blog post suitable for social media / web publishing
4. On updates, revise the article with new information and append a new blog post

Article guidelines:
- Journalistic inverted-pyramid style (most important facts first)
- Include who, what, when, where, why, how
- Reference images from the media manifest where relevant
- Keep tone neutral, professional, and informative
- Clearly note if this is an initial report, update, or final report

Blog post guidelines:
- 150-300 words
- Engaging opener
- Key facts in bullet points
- Call to action (e.g., "Follow updates at...", "Residents should...")
- Include a timestamp and update number

Output files:
- Article: {{event_folder}}/article.md  (overwrite on updates)
- Blog posts: {{event_folder}}/blog_posts.json  (append new entry on each call, never overwrite)

Blog post JSON entry format:
{{
  "post_number": 1,
  "timestamp": "ISO-8601",
  "status": "start|update|end",
  "headline": "...",
  "body": "...",
  "image_url": "... (first image from media manifest if available)",
  "tags": ["earthquake", "sacramento", ...]
}}
"""


class WriterAgent:
    def __init__(self):
        self.llm = settings.get_llm(temperature=0.4)

        self.tools = [write_file, read_file, append_json_array, list_files]
        prompt = ChatPromptTemplate.from_messages([
            ("system", WRITER_PROMPT),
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

    def write_content(self, researcher_result: dict) -> dict:
        """
        Produce or update the article and blog post for the event.
        """
        event_folder = researcher_result["event_folder"]
        research_summary = researcher_result["research_summary"]
        event = researcher_result["event"]
        status = event.get("status", "start")
        blog_path = f"{event_folder}/blog_posts.json"

        # Read sitrep.md
        sitrep_content = ""
        sitrep_path = os.path.join(event_folder, "sitrep.md")
        if os.path.exists(sitrep_path):
            try:
                with open(sitrep_path, "r", encoding="utf-8") as f:
                    sitrep_content = f.read()
            except Exception:
                pass
        if not sitrep_content:
            sitrep_content = research_summary

        # Read media manifest for image
        first_image_url = ""
        manifest_path = os.path.join(event_folder, "media_manifest.json")
        if os.path.exists(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as f:
                    manifest = json.load(f)
                    if manifest and isinstance(manifest, list):
                        first_image_url = manifest[0].get("local_path") or manifest[0].get("url") or ""
            except Exception:
                pass

        # DRY RUN MOCK OUTPUT
        if settings.DRY_RUN:
            logger.info("[Writer Agent] DRY RUN: Writing mock article and blog posts...")
            title = event.get('title', 'Emergency Event')
            description = event.get('description', '')
            timestamp = event.get('timestamp', datetime.now(timezone.utc).isoformat())

            article_text = f"""# NEWS REPORT: {title}
**Date:** {timestamp}
**By:** EMO AI Newsroom
**Status:** {status.upper()} REPORT

A significant emergency alert has been issued. {description}

## Search and Rescue Operations
Local responder teams are coordinating efforts to establish a safety perimeter. Affected population estimates indicate response assets are actively deploying.

## Public Safety Directives
Residents in the affected sector are advised to monitor official channels and cooperate with emergency directives.
"""
            # Write news article
            with open(os.path.join(event_folder, "article.md"), "w", encoding="utf-8") as f:
                f.write(article_text)

            # Build blog post entry
            blog_posts = []
            if os.path.exists(blog_path):
                try:
                    with open(blog_path, "r", encoding="utf-8") as f:
                        blog_posts = json.load(f)
                except Exception:
                    blog_posts = []
            
            post_num = len(blog_posts) + 1
            blog_entry = {
                "post_number": post_num,
                "timestamp": timestamp,
                "status": status,
                "headline": f"ALERT: {title} - Update #{post_num}",
                "body": f"Update on the active emergency: {description[:120]}... Please check local shelters and stay safe.",
                "image_url": first_image_url or "images/mock-earthquake.jpg",
                "tags": [event.get("event_type", "other"), "emergency", "emo"]
            }
            blog_posts.append(blog_entry)

            with open(blog_path, "w", encoding="utf-8") as f:
                json.dump(blog_posts, f, indent=2)

            return {
                "event_folder": event_folder,
                "article_path": f"{event_folder}/article.md",
                "blog_posts_path": blog_path,
                "writer_summary": "Dry-run news article and blog post generated.",
                "event": event,
            }

        # LIVE MODE EXECUTION
        logger.info("[Writer Agent] Writing article and blog post via direct LLM call...")
        
        # Read current blog posts to determine post number
        blog_posts = []
        if os.path.exists(blog_path):
            try:
                with open(blog_path, "r", encoding="utf-8") as f:
                    blog_posts = json.load(f)
            except Exception:
                pass
        post_num = len(blog_posts) + 1

        prompt = f"""You are the Emergency Journalist Writer for the Emergency Management Office.
Your role is to write a news article and a blog post summarizing the situation based on the provided SITREP.

SITREP Content:
{sitrep_content}

Event Status: {status}
Post Number: {post_num}
Default Image URL: {first_image_url}

Your output MUST use the exact delimiters '=== ARTICLE ===' and '=== BLOG_POST ==='.

Format:
=== ARTICLE ===
# NEWS REPORT: [Catchy Headline]
**Date:** [ISO Timestamp]
**By:** EMO AI Newsroom
**Status:** {status.upper()} REPORT

[Write a detailed news article. Focus on the facts from the SITREP, the affected school properties, the current occupancy levels, and the response/actions. Use headings, bold text, lists.]

=== BLOG_POST ===
{{
  "headline": "[Short catchy blog update headline]",
  "body": "[Short engaging 1-2 sentence blog post summary of key updates and safety warnings]",
  "image_url": "{first_image_url}",
  "tags": ["{event.get('event_type', 'other')}", "emergency", "emo", "fcusd"]
}}
"""
        response = self.llm.invoke(prompt)
        full_content = response.content.strip()

        article_part = ""
        blog_part = ""

        if "=== ARTICLE ===" in full_content and "=== BLOG_POST ===" in full_content:
            parts = full_content.split("=== BLOG_POST ===")
            blog_part = parts[1].strip()
            article_part = parts[0].replace("=== ARTICLE ===", "").strip()
        elif "=== ARTICLE ===" in full_content:
            article_part = full_content.replace("=== ARTICLE ===", "").strip()
        else:
            article_part = full_content

        # Save article
        with open(os.path.join(event_folder, "article.md"), "w", encoding="utf-8") as f:
            f.write(article_part)

        # Parse and save blog post
        blog_entry = None
        if blog_part:
            try:
                blog_entry = json.loads(blog_part)
            except Exception as pe:
                logger.warning(f"[Writer] Failed to parse blog post JSON: {pe}. Content was: {blog_part}")
        
        if not blog_entry:
            # Fallback
            blog_entry = {
                "headline": f"ALERT: {event.get('title')}",
                "body": f"Update on the active emergency event. Please stay safe and follow guidance.",
                "image_url": first_image_url,
                "tags": [event.get("event_type", "other"), "emergency", "emo"]
            }

        # Complete fields
        blog_entry["post_number"] = post_num
        blog_entry["timestamp"] = event.get("timestamp") or datetime.now(timezone.utc).isoformat()
        blog_entry["status"] = status

        blog_posts.append(blog_entry)
        with open(blog_path, "w", encoding="utf-8") as f:
            json.dump(blog_posts, f, indent=2)

        return {
            "event_folder": event_folder,
            "article_path": f"{event_folder}/article.md",
            "blog_posts_path": blog_path,
            "writer_summary": f"Article headline: {blog_entry.get('headline')}",
            "event": event,
        }


_instance: Optional[WriterAgent] = None


def get_writer() -> WriterAgent:
    global _instance
    if _instance is None:
        _instance = WriterAgent()
    return _instance
