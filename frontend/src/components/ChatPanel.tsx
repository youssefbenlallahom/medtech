"use client";

import { useState, useRef, useEffect, useCallback } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
    ChatMessageData,
    MemoryData,
    sendMessageStream,
} from "@/lib/api";

interface ChatPanelProps {
    memory: MemoryData | null;
}

const SUGGESTIONS = [
    { icon: "🔍", text: "What did I search for recently?" },
    { icon: "🌐", text: "Which websites did I visit?" },
    { icon: "🛒", text: "Was I looking at any products?" },
    { icon: "📊", text: "Summarize my browsing session" },
];

export default function ChatPanel({ memory }: ChatPanelProps) {
    const [messages, setMessages] = useState<ChatMessageData[]>([]);
    const [input, setInput] = useState("");
    const [isLoading, setIsLoading] = useState(false);
    const messagesEndRef = useRef<HTMLDivElement>(null);
    const textareaRef = useRef<HTMLTextAreaElement>(null);
    const streamContentRef = useRef("");

    const scrollToBottom = useCallback(() => {
        messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }, []);

    useEffect(() => {
        scrollToBottom();
    }, [messages, scrollToBottom]);

    // Auto-resize textarea
    useEffect(() => {
        if (textareaRef.current) {
            textareaRef.current.style.height = "auto";
            textareaRef.current.style.height = `${textareaRef.current.scrollHeight}px`;
        }
    }, [input]);

    const handleSend = async (text?: string) => {
        const msg = text || input.trim();
        if (!msg || isLoading) return;

        const userMsg: ChatMessageData = {
            role: "user",
            content: msg,
            timestamp: new Date().toISOString(),
        };

        const currentMessages = [...messages, userMsg];
        setMessages(currentMessages);
        setInput("");
        setIsLoading(true);

        // Reset streaming ref
        streamContentRef.current = "";

        // Add placeholder assistant message for streaming
        const assistantMsg: ChatMessageData = {
            role: "assistant",
            content: "",
            timestamp: new Date().toISOString(),
        };
        setMessages([...currentMessages, assistantMsg]);

        try {
            await sendMessageStream(
                msg,
                currentMessages,
                (chunk) => {
                    // Use ref to accumulate content (avoids React state mutation issues)
                    streamContentRef.current += chunk;
                    const newContent = streamContentRef.current;
                    setMessages((prev) => {
                        const updated = prev.slice(0, -1);
                        const lastMsg = prev[prev.length - 1];
                        return [...updated, { ...lastMsg, content: newContent }];
                    });
                },
                () => {
                    setIsLoading(false);
                }
            );
        } catch {
            setMessages((prev) => {
                const updated = prev.slice(0, -1);
                const lastMsg = prev[prev.length - 1];
                return [
                    ...updated,
                    {
                        ...lastMsg,
                        content:
                            "Sorry, I couldn't connect to the server. Make sure the backend is running on port 8000.",
                    },
                ];
            });
            setIsLoading(false);
        }
    };

    const handleKeyDown = (e: React.KeyboardEvent) => {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            handleSend();
        }
    };

    const formatMessageContent = (content: string) => {
        // Simple markdown-like formatting
        const lines = content.split("\n");
        return lines.map((line, i) => {
            // Bold
            const boldFormatted = line.replace(
                /\*\*(.*?)\*\*/g,
                "<strong>$1</strong>"
            );
            // Inline code
            const codeFormatted = boldFormatted.replace(
                /`([^`]+)`/g,
                "<code>$1</code>"
            );
            // Bullet points
            if (line.startsWith("- ") || line.startsWith("• ")) {
                return (
                    <li key={i} dangerouslySetInnerHTML={{ __html: codeFormatted.slice(2) }} />
                );
            }
            // Numbered list
            if (/^\d+\.\s/.test(line)) {
                return (
                    <li key={i} dangerouslySetInnerHTML={{ __html: codeFormatted.replace(/^\d+\.\s/, "") }} />
                );
            }
            // Headers
            if (line.startsWith("### ")) {
                return (
                    <h4
                        key={i}
                        style={{ color: "var(--accent-primary)", fontSize: 15, fontWeight: 700, margin: "12px 0 6px" }}
                        dangerouslySetInnerHTML={{ __html: codeFormatted.slice(4) }}
                    />
                );
            }
            if (line.startsWith("## ")) {
                return (
                    <h3
                        key={i}
                        style={{ color: "var(--accent-primary)", fontSize: 17, fontWeight: 700, margin: "16px 0 8px" }}
                        dangerouslySetInnerHTML={{ __html: codeFormatted.slice(3) }}
                    />
                );
            }
            // Empty line
            if (!line.trim()) return <br key={i} />;
            // Regular paragraph
            return (
                <p key={i} dangerouslySetInnerHTML={{ __html: codeFormatted }} />
            );
        });
    };

    return (
        <main className="chat-panel">
            {/* Header */}
            <header className="chat-header">
                <div className="chat-header-title">
                    <motion.span
                        animate={{ rotate: [0, 10, -10, 0] }}
                        transition={{ repeat: Infinity, duration: 5, repeatDelay: 2 }}
                    >
                        💬
                    </motion.span>
                    <span>MemoryAI Chat</span>
                    <span className="chat-header-badge">LIVE</span>
                </div>
                <div style={{ fontSize: 12, color: "var(--text-muted)", fontWeight: 500 }}>
                    {memory?.open_tabs_count
                        ? `${memory.open_tabs_count} tabs tracked`
                        : "Waiting for browser data..."}
                </div>
            </header>

            {/* Messages Area */}
            <div className="chat-messages">
                {messages.length === 0 ? (
                    /* Welcome Screen */
                    <div className="chat-welcome">
                        <motion.div
                            className="welcome-icon"
                            initial={{ scale: 0, rotate: -20 }}
                            animate={{ scale: 1, rotate: 0 }}
                            transition={{ type: "spring", stiffness: 200, damping: 15 }}
                        >
                            🧠
                        </motion.div>
                        <motion.h1
                            className="welcome-title"
                            initial={{ opacity: 0, y: 15 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ delay: 0.15 }}
                        >
                            What have you been up to?
                        </motion.h1>
                        <motion.p
                            className="welcome-subtitle"
                            initial={{ opacity: 0, y: 15 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ delay: 0.25 }}
                        >
                            I can see your browser activity in real-time. Ask me about your
                            searches, visited sites, products you looked at, or anything
                            from your session.
                        </motion.p>
                        <div className="welcome-suggestions">
                            {SUGGESTIONS.map((s, i) => (
                                <motion.button
                                    key={i}
                                    className="suggestion-chip"
                                    onClick={() => handleSend(s.text)}
                                    whileHover={{ scale: 1.03, y: -2, backgroundColor: "var(--bg-secondary)", borderColor: "var(--accent-primary)" }}
                                    whileTap={{ scale: 0.98 }}
                                    initial={{ opacity: 0, y: 20 }}
                                    animate={{ opacity: 1, y: 0 }}
                                    transition={{ delay: 0.35 + i * 0.08 }}
                                >
                                    <div className="suggestion-chip-icon">{s.icon}</div>
                                    <div className="suggestion-chip-text">{s.text}</div>
                                </motion.button>
                            ))}
                        </div>
                    </div>
                ) : (
                    /* Messages */
                    <div className="chat-messages-inner">
                        <AnimatePresence mode="popLayout" initial={false}>
                            {messages.map((msg, i) => (
                                <motion.div
                                    key={i}
                                    className={`message-row ${msg.role}`}
                                    initial={{ opacity: 0, y: 20, scale: 0.95 }}
                                    animate={{ opacity: 1, y: 0, scale: 1 }}
                                    transition={{ type: "spring", duration: 0.5 }}
                                >
                                    {msg.role === "assistant" && (
                                        <div className="message-avatar ai">🧠</div>
                                    )}
                                    <div className="message-content">
                                        <div className={`message-bubble ${msg.role}`}
                                            style={msg.role === 'assistant' ? {
                                                boxShadow: "var(--shadow-sm)",
                                                background: "var(--bg-secondary)",
                                                border: "1px solid var(--border-subtle)"
                                            } : {
                                                boxShadow: "0 4px 15px rgba(99, 102, 241, 0.3)"
                                            }}
                                        >
                                            {msg.role === "user" ? (
                                                msg.content
                                            ) : msg.content ? (
                                                formatMessageContent(msg.content)
                                            ) : null}
                                        </div>
                                        <div
                                            className="message-time"
                                            style={{
                                                textAlign: msg.role === "user" ? "right" : "left",
                                            }}
                                        >
                                            {msg.timestamp
                                                ? new Date(msg.timestamp).toLocaleTimeString([], {
                                                    hour: "2-digit",
                                                    minute: "2-digit",
                                                })
                                                : ""}
                                        </div>
                                    </div>
                                    {msg.role === "user" && (
                                        <div className="message-avatar user">👤</div>
                                    )}
                                </motion.div>
                            ))}
                        </AnimatePresence>

                        {/* Typing Indicator */}
                        {isLoading &&
                            messages[messages.length - 1]?.role === "assistant" &&
                            !messages[messages.length - 1]?.content && (
                                <motion.div
                                    className="typing-indicator"
                                    initial={{ opacity: 0 }}
                                    animate={{ opacity: 1 }}
                                >
                                    <div className="message-avatar ai">🧠</div>
                                    <div className="typing-dots" style={{ background: "var(--bg-secondary)", boxShadow: "var(--shadow-sm)" }}>
                                        <div className="typing-dot" />
                                        <div className="typing-dot" />
                                        <div className="typing-dot" />
                                    </div>
                                </motion.div>
                            )}

                        <div ref={messagesEndRef} />
                    </div>
                )}
            </div>

            {/* Floating Input Bar */}
            <div className="chat-input-area">
                <motion.div
                    className="chat-input-wrapper"
                    initial={{ opacity: 0, y: 30 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ delay: 0.3, type: "spring" }}
                    style={{
                        boxShadow: "var(--shadow-lg)",
                        background: "rgba(255, 255, 255, 0.8)",
                        backdropFilter: "blur(12px)",
                        border: "1px solid rgba(255, 255, 255, 0.6)",
                        borderRadius: "var(--radius-xl)"
                    }}
                >
                    <textarea
                        ref={textareaRef}
                        className="chat-input"
                        placeholder="Ask about your browsing activity..."
                        value={input}
                        onChange={(e) => setInput(e.target.value)}
                        onKeyDown={handleKeyDown}
                        rows={1}
                        disabled={isLoading}
                        style={{ background: "transparent", fontSize: "15px" }}
                    />
                    <motion.button
                        className="chat-send-btn"
                        onClick={() => handleSend()}
                        disabled={!input.trim() || isLoading}
                        whileHover={{ scale: 1.1, backgroundColor: "var(--accent-secondary)" }}
                        whileTap={{ scale: 0.9 }}
                    >
                        ↑
                    </motion.button>
                </motion.div>
                <div className="chat-input-hint">
                    MemoryAI can see your browser tabs and activity in real-time
                </div>
            </div>
        </main>
    );
}
