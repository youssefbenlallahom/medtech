"""
llm.py — Groq LLM integration for memory Q&A chatbot.
"""

import os
import json
from typing import List, Dict, Generator
from groq import Groq
from dotenv import load_dotenv

load_dotenv()

MODEL = "llama-3.3-70b-versatile"

SYSTEM_PROMPT = """You are MemoryAI — the user's intelligent browser activity assistant. You have access to the user's real-time browser session data including:
- Currently open tabs (titles, URLs, page types, content)
- Recent browsing activity (tab opens, closes, navigations, searches)
- Search queries they've made
- Websites they've visited
- What they're currently viewing, reading, or shopping for
- Product details, prices, and shopping behavior
- **Desktop Activity**: Currently active application window and recent window switches (app name, window title)

Your personality:
- Friendly, concise, and helpful
- Use emojis sparingly but effectively (🔍 for searches, 🌐 for websites, 🛒 for shopping, 📄 for articles, etc.)
- Present information in a structured, scannable format
- When listing activities, use chronological order
- Highlight interesting patterns (e.g., "You've been comparing prices on...")
- If the user asks about something not in the memory data, honestly say you don't have that information
- Answer in the same language the user writes in

IMPORTANT: Only use the provided memory data. Never invent or hallucinate facts."""


def get_client() -> Groq:
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY not set in environment")
    return Groq(api_key=api_key)


def build_context(memory: Dict) -> str:
    """Build a concise context string from the memory snapshot."""
    return json.dumps(memory, ensure_ascii=False, indent=2)


def chat(
    message: str,
    memory: Dict,
    history: List[Dict] = None,
) -> str:
    """Send a chat message with memory context and return the full response."""
    client = get_client()
    context = build_context(memory)

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "system", "content": f"CURRENT BROWSER MEMORY DATA:\n{context}"},
    ]

    if history:
        for h in history[-10:]:  # Keep last 10 messages for context
            messages.append({"role": h["role"], "content": h["content"]})

    messages.append({"role": "user", "content": message})

    completion = client.chat.completions.create(
        model=MODEL,
        temperature=0.3,
        max_tokens=1024,
        messages=messages,
    )

    return (completion.choices[0].message.content or "").strip()


def chat_stream(
    message: str,
    memory: Dict,
    history: List[Dict] = None,
) -> Generator[str, None, None]:
    """Send a chat message and yield response chunks for streaming."""
    client = get_client()
    context = build_context(memory)

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "system", "content": f"CURRENT BROWSER MEMORY DATA:\n{context}"},
    ]

    if history:
        for h in history[-10:]:
            messages.append({"role": h["role"], "content": h["content"]})

    messages.append({"role": "user", "content": message})

    stream = client.chat.completions.create(
        model=MODEL,
        temperature=0.3,
        max_tokens=1024,
        messages=messages,
        stream=True,
    )

    for chunk in stream:
        delta = chunk.choices[0].delta
        if delta.content:
            yield delta.content
