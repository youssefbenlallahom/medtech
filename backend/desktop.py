import ctypes
import time
import threading
import sys
from datetime import datetime, timezone
from typing import Optional, Dict, Callable

# Windows API constants and setup
if sys.platform == "win32":
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
else:
    user32 = None
    kernel32 = None

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def _sanitize(text: str) -> str:
    return " ".join((text or "").split())

class WindowTracker:
    def __init__(self, on_event: Callable[[Dict], None], poll_interval: float = 0.5):
        self._on_event = on_event
        self._poll_interval = poll_interval
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._current_window: Optional[Dict] = None
        self._window_start_time = 0.0

    def start(self):
        if self._running:
            return
        if sys.platform != "win32":
            print("⚠️ Window tracking only supported on Windows.")
            return

        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        print("🖥️ Desktop window tracking started.")

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=1.0)
        print("🛑 Desktop window tracking stopped.")

    def _get_active_window(self) -> Optional[Dict]:
        if not user32:
            return None

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None

        length = user32.GetWindowTextLengthW(hwnd)
        buff = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buff, length + 1)
        title = _sanitize(buff.value)

        pid = ctypes.c_ulong()
        thread_id = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        
        # Optional: Get process name could be added here if needed, 
        # but requires psutil or more ctypes logic. For now, title is main.

        return {
            "hwnd": hwnd,
            "pid": pid.value,
            "title": title,
            "timestamp": _now_iso()
        }

    def _loop(self):
        last_heartbeat = time.time()
        
        while self._running:
            try:
                info = self._get_active_window()
                now = time.time()

                if info:
                    # If window changed
                    if not self._current_window or info["hwnd"] != self._current_window["hwnd"]:
                        
                        # Close previous window event
                        if self._current_window:
                            duration = now - self._window_start_time
                            self._on_event({
                                "type": "window_focus",
                                "status": "end",
                                "app": self._current_window["title"], # Using title as app for now
                                "title": self._current_window["title"],
                                "duration": duration,
                                "timestamp": _now_iso()
                            })

                        # Start new window event
                        self._current_window = info
                        self._window_start_time = now
                        self._on_event({
                            "type": "window_focus",
                            "status": "start",
                            "app": info["title"],
                            "title": info["title"],
                            "timestamp": info["timestamp"]
                        })
                    
                    # Heartbeat every 10 seconds
                    elif now - last_heartbeat > 10:
                        duration = now - self._window_start_time
                        self._on_event({
                            "type": "window_focus",
                            "status": "heartbeat",
                            "app": info["title"],
                            "title": info["title"],
                            "duration": duration,
                            "timestamp": _now_iso()
                        })
                        last_heartbeat = now

            except Exception as e:
                print(f"Error in window tracking loop: {e}")
            
            time.sleep(self._poll_interval)
