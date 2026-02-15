"""
FastAPI Backend — MemoryAI Chatbot Server
REST + WebSocket API for browser activity tracking and LLM chat.
"""

import asyncio
import json
import os
from typing import List, Dict, Optional
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from dotenv import load_dotenv

load_dotenv()

import tracker
import llm


# ═══════════════════════════════════════════════════════════════════════════
#  LIFESPAN — start tracker on boot
# ═══════════════════════════════════════════════════════════════════════════
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Try to start browser tracker, but don't fail if unavailable
    try:
        result = tracker.start_tracking()
        print(f"🚀 Tracker: {result}")
    except Exception as e:
        print(f"⚠️ Tracker not started (will serve from files): {e}")
    yield
    # Stop tracker on shutdown
    tracker.stop_tracking()
    print("🛑 Tracker stopped")


app = FastAPI(
    title="MemoryAI",
    description="Browser activity tracking + LLM chatbot API",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS for frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ═══════════════════════════════════════════════════════════════════════════
#  MODELS
# ═══════════════════════════════════════════════════════════════════════════
class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    message: str
    history: Optional[List[ChatMessage]] = None


class ChatResponse(BaseModel):
    response: str
    memory_snapshot: Optional[Dict] = None


# ═══════════════════════════════════════════════════════════════════════════
#  REST ENDPOINTS
# ═══════════════════════════════════════════════════════════════════════════
@app.get("/")
async def root():
    return {
        "name": "MemoryAI",
        "version": "1.0.0",
        "tracking": tracker.is_tracking(),
    }


@app.get("/api/memory")
async def get_memory():
    """Get the current memory snapshot (LLM-ready context)."""
    return tracker.get_memory()


@app.get("/api/activity")
async def get_activity(limit: int = 50):
    """Get recent activity events."""
    events = tracker.get_recent_events(limit)
    return {"events": events, "count": len(events)}


@app.get("/api/status")
async def get_status():
    """Get tracker status."""
    memory = tracker.get_memory()
    return {
        "tracking": tracker.is_tracking(),
        "open_tabs": memory.get("open_tabs_count", 0),
        "current_task": memory.get("current_task", ""),
        "recent_searches": memory.get("recent_searches", []),
        "visited_domains": memory.get("visited_domains", []),
    }


@app.post("/api/chat")
async def chat_endpoint(request: ChatRequest):
    """Send a chat message and get LLM response with memory context."""
    memory = tracker.get_memory()
    history = [{"role": m.role, "content": m.content} for m in (request.history or [])]

    try:
        response = llm.chat(request.message, memory, history)
        return ChatResponse(response=response)
    except Exception as e:
        return ChatResponse(response=f"Error: {str(e)}")


@app.post("/api/chat/stream")
async def chat_stream_endpoint(request: ChatRequest):
    """Send a chat message and get streaming LLM response."""
    memory = tracker.get_memory()
    history = [{"role": m.role, "content": m.content} for m in (request.history or [])]

    def generate():
        try:
            for chunk in llm.chat_stream(request.message, memory, history):
                yield f"data: {json.dumps({'content': chunk})}\n\n"
            yield "data: [DONE]\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")


@app.post("/api/tracker/start")
async def start_tracker():
    """Start the browser tracker."""
    result = tracker.start_tracking()
    return result


@app.post("/api/tracker/stop")
async def stop_tracker():
    """Stop the browser tracker."""
    result = tracker.stop_tracking()
    return result


# ═══════════════════════════════════════════════════════════════════════════
#  WEBSOCKET — real-time activity feed
# ═══════════════════════════════════════════════════════════════════════════
class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        self.active_connections.remove(websocket)

    async def broadcast(self, data: dict):
        for connection in self.active_connections[:]:
            try:
                await connection.send_json(data)
            except:
                try:
                    self.active_connections.remove(connection)
                except:
                    pass


ws_manager = ConnectionManager()


@app.websocket("/ws/activity")
async def websocket_activity(websocket: WebSocket):
    """WebSocket endpoint for real-time activity updates."""
    await ws_manager.connect(websocket)
    try:
        # Send current state immediately
        memory = tracker.get_memory()
        await websocket.send_json({"type": "memory", "data": memory})

        # Poll for updates
        last_event_count = len(tracker.get_recent_events())
        while True:
            await asyncio.sleep(2)

            # Send updated memory
            memory = tracker.get_memory()
            await websocket.send_json({"type": "memory", "data": memory})

            # Send new events
            events = tracker.get_recent_events()
            if len(events) > last_event_count:
                new_events = events[last_event_count:]
                for event in new_events:
                    await websocket.send_json({"type": "event", "data": event})
                last_event_count = len(events)

    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
    except Exception:
        ws_manager.disconnect(websocket)


# ═══════════════════════════════════════════════════════════════════════════
#  ENTRY
# ═══════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
