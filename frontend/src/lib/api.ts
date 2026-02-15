const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface ChatMessageData {
    role: "user" | "assistant";
    content: string;
    timestamp?: string;
}

export interface MemoryData {
    generated_at: string;
    current_task: string;
    recent_searches: string[];
    open_tabs_count: number;
    open_tabs: TabData[];
    recent_activity: ActivityEvent[];
    visited_domains: string[];
    current_window?: {
        title: string;
        app: string;
        timestamp: string;
    };
}

export interface TabData {
    title: string;
    domain: string;
    url?: string;
    page_type: string;
    intent: {
        action: string;
        subject: string;
        [key: string]: unknown;
    };
    content?: string;
    prices?: string[];
    products?: string[];
}

export interface ActivityEvent {
    time: string;
    event: string;
    tab_id: string;
    page_type: string;
    title: string;
    domain: string;
    url?: string;
    intent: {
        action: string;
        subject: string;
        [key: string]: unknown;
    };
    content?: string;
}

export async function sendMessage(
    message: string,
    history: ChatMessageData[]
): Promise<string> {
    const res = await fetch(`${API_BASE}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            message,
            history: history.map((m) => ({ role: m.role, content: m.content })),
        }),
    });
    const data = await res.json();
    return data.response;
}

export async function sendMessageStream(
    message: string,
    history: ChatMessageData[],
    onChunk: (chunk: string) => void,
    onDone: () => void
): Promise<void> {
    const res = await fetch(`${API_BASE}/api/chat/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            message,
            history: history.map((m) => ({ role: m.role, content: m.content })),
        }),
    });

    const reader = res.body?.getReader();
    if (!reader) return;

    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() || "";

        for (const line of lines) {
            if (line.startsWith("data: ")) {
                const data = line.slice(6).trim();
                if (data === "[DONE]") {
                    onDone();
                    return;
                }
                try {
                    const parsed = JSON.parse(data);
                    if (parsed.content) {
                        onChunk(parsed.content);
                    }
                } catch {
                    // skip invalid JSON
                }
            }
        }
    }
    onDone();
}

export async function fetchMemory(): Promise<MemoryData> {
    const res = await fetch(`${API_BASE}/api/memory`);
    return res.json();
}

export async function fetchActivity(
    limit = 50
): Promise<{ events: ActivityEvent[]; count: number }> {
    const res = await fetch(`${API_BASE}/api/activity?limit=${limit}`);
    return res.json();
}

export async function fetchStatus(): Promise<{
    tracking: boolean;
    open_tabs: number;
    current_task: string;
    recent_searches: string[];
    visited_domains: string[];
}> {
    const res = await fetch(`${API_BASE}/api/status`);
    return res.json();
}

export function connectActivityWS(
    onMemory: (data: MemoryData) => void,
    onEvent: (data: ActivityEvent) => void
): () => void {
    const wsUrl = API_BASE.replace("http", "ws") + "/ws/activity";
    let ws: WebSocket | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout>;

    function connect() {
        ws = new WebSocket(wsUrl);

        ws.onmessage = (event) => {
            try {
                const msg = JSON.parse(event.data);
                if (msg.type === "memory") {
                    onMemory(msg.data);
                } else if (msg.type === "event") {
                    onEvent(msg.data);
                }
            } catch {
                // skip
            }
        };

        ws.onclose = () => {
            reconnectTimer = setTimeout(connect, 3000);
        };

        ws.onerror = () => {
            ws?.close();
        };
    }

    connect();

    return () => {
        clearTimeout(reconnectTimer);
        ws?.close();
    };
}

export function getPageTypeIcon(pageType: string): string {
    const icons: Record<string, string> = {
        search_results: "🔍",
        shopping: "🛒",
        video: "🎥",
        ai_chat: "🤖",
        social_media: "💬",
        article: "📄",
        news_article: "📰",
        documentation: "📚",
        reference: "📖",
        learning: "🎓",
        email: "📧",
        webpage: "🌐",
    };
    return icons[pageType] || "🌐";
}

export function getEventIcon(event: string): string {
    const icons: Record<string, string> = {
        OPENED: "🟢",
        UPDATED: "🔵",
        CLOSED: "🔴",
        SCROLL: "🟡",
        WINDOW_FOCUS: "🖥️",
    };
    return icons[event] || "⚪";
}

export function formatTime(isoStr: string): string {
    try {
        const d = new Date(isoStr);
        const now = new Date();
        const diff = now.getTime() - d.getTime();

        if (diff < 60_000) return "just now";
        if (diff < 3_600_000) return `${Math.floor(diff / 60_000)}m ago`;
        if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)}h ago`;
        return d.toLocaleDateString();
    } catch {
        return "";
    }
}
