#!/usr/bin/env python3
"""
Q&A over memory.json using Groq API.

Examples:
  py memory_qa_ollama.py
  py memory_qa_ollama.py --ask "what did I do recently?"
"""

import argparse
import os
import sys
import time

from groq import Groq

MEMORY_PATH = "memory.json"
MODEL = "llama-3.3-70b-versatile"

SYSTEM_PROMPT = (
    "You are the user's short-term memory assistant. "
    "Use only the provided JSON memory data. Never invent facts. "
    "Answer with a chronological summary of actions and key observations. "
    "If the user asks in French, answer in French."
)


def load_dotenv(path: str = ".env") -> None:
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as file_handle:
        for raw_line in file_handle:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def load_memory(path: str) -> str:
    if not os.path.exists(path):
        raise FileNotFoundError(f"Memory file not found: {path}")
    with open(path, "r", encoding="utf-8") as file_handle:
        return file_handle.read()


def ask_groq(client: Groq, question: str, memory_json: str, model: str) -> str:
    completion = client.chat.completions.create(
        model=model,
        temperature=0,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"MEMORY JSON:\n{memory_json}\n\nQUESTION: {question}"},
        ],
    )
    return (completion.choices[0].message.content or "").strip()


def main() -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(description="Q&A over browser memory using Groq")
    parser.add_argument("--ask", type=str, help="Single question mode")
    parser.add_argument("--memory", type=str, default=MEMORY_PATH, help="Path to memory.json")
    parser.add_argument("--model", type=str, default=MODEL, help="Groq model")
    parser.add_argument("--api-key", type=str, default=os.getenv("GROQ_API_KEY", ""), help="Groq API key (optional if set in .env)")
    args = parser.parse_args()

    if not args.api_key:
        print("❌ Missing Groq API key. Use --api-key or set GROQ_API_KEY in .env.")
        return 1

    client = Groq(api_key=args.api_key)

    print(f"🧠 Groq  |  model: {args.model}")
    print(f"📄 memory: {os.path.abspath(args.memory)}")

    if args.ask:
        try:
            memory_json = load_memory(args.memory)
            start = time.perf_counter()
            answer = ask_groq(client, args.ask, memory_json, args.model)
            elapsed = time.perf_counter() - start
            print(f"\n{'─' * 60}\n{answer}\n{'─' * 60}\n⏱  {elapsed:.1f}s")
            return 0
        except Exception as error:
            print(f"❌ Error: {error}")
            return 1

    print("Ask about your recent browsing. Type 'exit' to quit.\n")
    while True:
        try:
            question = input("You > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye.")
            return 0

        if question.lower() in ("exit", "quit", "q"):
            print("Bye.")
            return 0
        if not question:
            continue

        try:
            memory_json = load_memory(args.memory)
            start = time.perf_counter()
            answer = ask_groq(client, question, memory_json, args.model)
            elapsed = time.perf_counter() - start
            print(f"\n{'─' * 60}\n{answer}\n{'─' * 60}\n⏱  {elapsed:.1f}s\n")
        except FileNotFoundError:
            print("⚠️  memory.json not found — run test2.py first.\n")
        except Exception as error:
            print(f"❌ Error: {error}\n")


if __name__ == "__main__":
    sys.exit(main())
