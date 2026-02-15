"use client";

import { useState, useEffect } from "react";
import Sidebar from "@/components/Sidebar";
import ChatPanel from "@/components/ChatPanel";
import { MemoryData, connectActivityWS, fetchMemory } from "@/lib/api";

export default function Home() {
  const [memory, setMemory] = useState<MemoryData | null>(null);
  const [isTracking, setIsTracking] = useState(false);

  useEffect(() => {
    // Initial fetch
    fetchMemory()
      .then((data) => {
        setMemory(data);
        setIsTracking(true);
      })
      .catch(() => {
        setIsTracking(false);
      });

    // WebSocket for real-time updates
    const disconnect = connectActivityWS(
      (memData) => {
        setMemory(memData);
        setIsTracking(true);
      },
      () => {
        // individual events are already part of the memory updates
      }
    );

    return () => disconnect();
  }, []);

  return (
    <div className="app-container">
      <Sidebar memory={memory} isTracking={isTracking} />
      <ChatPanel memory={memory} />
    </div>
  );
}
