"use client";

import { motion, AnimatePresence } from "framer-motion";
import {
    MemoryData,
    ActivityEvent,
    getPageTypeIcon,
    getEventIcon,
    formatTime,
} from "@/lib/api";

interface SidebarProps {
    memory: MemoryData | null;
    isTracking: boolean;
}

const containerVariants = {
    hidden: { opacity: 0 },
    show: {
        opacity: 1,
        transition: {
            staggerChildren: 0.1,
            delayChildren: 0.2,
        },
    },
};

const itemVariants = {
    hidden: { opacity: 0, x: -20 },
    show: { opacity: 1, x: 0 },
};

export default function Sidebar({ memory, isTracking }: SidebarProps) {
    const tabs = memory?.open_tabs || [];
    const activity = [...(memory?.recent_activity || [])].reverse();
    const domains = memory?.visited_domains || [];
    const searches = memory?.recent_searches || [];

    return (
        <aside className="sidebar">
            {/* Header */}
            <div className="sidebar-header">
                <div className="sidebar-logo">
                    <motion.div
                        className="sidebar-logo-icon"
                        whileHover={{ rotate: 15, scale: 1.1 }}
                        transition={{ type: "spring", stiffness: 300 }}
                    >
                        🧠
                    </motion.div>
                    <div>
                        <div className="sidebar-logo-text">MemoryAI</div>
                        <div className="sidebar-logo-sub">Browser Intelligence</div>
                    </div>
                </div>
                <motion.div
                    className="status-bar"
                    animate={{
                        backgroundColor: isTracking ? "rgba(99, 102, 241, 0.08)" : "rgba(148, 163, 184, 0.1)",
                        borderColor: isTracking ? "rgba(99, 102, 241, 0.2)" : "rgba(148, 163, 184, 0.2)"
                    }}
                >
                    <div className={`status-dot ${isTracking ? "" : "inactive"}`} />
                    <span className="status-text">
                        {isTracking
                            ? `Tracking · ${memory?.open_tabs_count || 0} tabs`
                            : "Not tracking"}
                    </span>
                </motion.div>
            </div>

            {/* Scrollable content */}
            <motion.div
                className="sidebar-content"
                variants={containerVariants}
                initial="hidden"
                animate="show"
            >
                {/* Desktop Focus */}
                {memory?.current_window && (
                    <motion.div className="sidebar-section" variants={itemVariants}>
                        <div className="sidebar-section-title">Desktop Focus</div>
                        <motion.div
                            className="activity-card"
                            style={{
                                borderLeft: "3px solid var(--accent-secondary)", // Different color for desktop
                                background: "var(--bg-secondary)",
                                boxShadow: "var(--shadow-md)"
                            }}
                            whileHover={{ y: -2 }}
                        >
                            <div className="activity-title" style={{ fontWeight: 600 }}>
                                🖥️ {memory.current_window.app || "Desktop"}
                            </div>
                            <div className="activity-intent" style={{ marginTop: 4 }}>
                                {memory.current_window.title}
                            </div>
                        </motion.div>
                    </motion.div>
                )}

                {/* Current Task */}
                {memory?.current_task && (
                    <motion.div className="sidebar-section" variants={itemVariants}>
                        <div className="sidebar-section-title">Current Focus</div>
                        <motion.div
                            className="activity-card"
                            style={{
                                borderLeft: "3px solid var(--accent-primary)",
                                background: "var(--bg-secondary)",
                                boxShadow: "var(--shadow-md)"
                            }}
                            whileHover={{ y: -2 }}
                        >
                            <div className="activity-title" style={{ fontWeight: 600 }}>
                                {memory.current_task}
                            </div>
                        </motion.div>
                    </motion.div>
                )}

                {/* Recent Searches */}
                {searches.length > 0 && (
                    <motion.div className="sidebar-section" variants={itemVariants}>
                        <div className="sidebar-section-title">🔍 Recent Searches</div>
                        <div className="domain-list">
                            {searches.map((q, i) => (
                                <motion.span
                                    key={i}
                                    className="domain-pill"
                                    whileHover={{ scale: 1.05, borderColor: "var(--accent-primary)", color: "var(--accent-primary)" }}
                                    whileTap={{ scale: 0.95 }}
                                >
                                    {q}
                                </motion.span>
                            ))}
                        </div>
                    </motion.div>
                )}

                {/* Open Tabs */}
                <motion.div className="sidebar-section" variants={itemVariants}>
                    <div className="sidebar-section-title">
                        Open Tabs ({tabs.length})
                    </div>
                    {tabs.length === 0 ? (
                        <div className="empty-state">
                            <div className="empty-state-icon">📭</div>
                            <div className="empty-state-text">No tabs detected yet</div>
                        </div>
                    ) : (
                        <AnimatePresence mode="popLayout">
                            {tabs.map((tab, i) => (
                                <motion.a
                                    key={tab.domain + tab.title + i}
                                    className={`tab-card ${tab.url ? "clickable-card" : ""}`}
                                    href={tab.url || undefined}
                                    target={tab.url ? "_blank" : undefined}
                                    rel={tab.url ? "noopener noreferrer" : undefined}
                                    layout
                                    initial={{ opacity: 0, x: -10 }}
                                    animate={{ opacity: 1, x: 0 }}
                                    exit={{ opacity: 0, scale: 0.9 }}
                                    whileHover={{ x: 4, backgroundColor: "var(--bg-hover)" }}
                                >
                                    <div className="tab-favicon">
                                        {getPageTypeIcon(tab.page_type)}
                                    </div>
                                    <div className="tab-info">
                                        <div className="tab-title">{tab.title}</div>
                                        <div className="tab-domain">{tab.domain}</div>
                                    </div>
                                </motion.a>
                            ))}
                        </AnimatePresence>
                    )}
                </motion.div>

                {/* Activity Feed */}
                <motion.div className="sidebar-section" variants={itemVariants}>
                    <div className="sidebar-section-title">
                        Recent Activity
                    </div>
                    {activity.length === 0 ? (
                        <div className="empty-state">
                            <div className="empty-state-icon">📊</div>
                            <div className="empty-state-text">
                                Activity will appear here as you browse
                            </div>
                        </div>
                    ) : (
                        <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
                            <AnimatePresence mode="popLayout">
                                {activity.slice(0, 15).map((evt, i) => (
                                    <ActivityCard key={evt.time + evt.tab_id + i} event={evt} index={i} />
                                ))}
                            </AnimatePresence>
                        </div>
                    )}
                </motion.div>

                {/* Visited Domains */}
                {domains.length > 0 && (
                    <motion.div className="sidebar-section" variants={itemVariants}>
                        <div className="sidebar-section-title">Visited Domains</div>
                        <div className="domain-list">
                            {domains.map((d, i) => (
                                <motion.span
                                    key={d}
                                    className="domain-pill"
                                    whileHover={{ scale: 1.05, borderColor: "var(--accent-primary)", color: "var(--accent-primary)" }}
                                >
                                    🌐 {d}
                                </motion.span>
                            ))}
                        </div>
                    </motion.div>
                )}
            </motion.div>
        </aside>
    );
}

/* ─── Activity Card sub-component ─── */
function ActivityCard({ event: evt, index }: { event: ActivityEvent; index: number }) {
    const isClickable = Boolean(evt.url);

    return (
        <motion.a
            className={`activity-card ${isClickable ? "clickable-card" : ""}`}
            href={evt.url || undefined}
            target={isClickable ? "_blank" : undefined}
            rel={isClickable ? "noopener noreferrer" : undefined}
            layout
            initial={{ opacity: 0, y: 20, scale: 0.9 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, scale: 0.8 }}
            whileHover={{ y: -2, boxShadow: "var(--shadow-md)" }}
            transition={{ type: "spring", stiffness: 400, damping: 25 }}
        >
            <div className="activity-card-header">
                <div className="activity-icon">{getEventIcon(evt.event)}</div>
                <div className="activity-domain">{evt.domain || "—"}</div>
                <div className="activity-time">{formatTime(evt.time)}</div>
            </div>
            <div className="activity-title">{evt.title || "Untitled"}</div>
            {evt.intent?.action && (
                <div className="activity-intent">
                    {getPageTypeIcon(evt.page_type)}{" "}
                    {evt.intent.action.replace(/_/g, " ")}
                    {evt.intent.subject ? ` · ${evt.intent.subject.slice(0, 40)}` : ""}
                </div>
            )}
        </motion.a>
    );
}
