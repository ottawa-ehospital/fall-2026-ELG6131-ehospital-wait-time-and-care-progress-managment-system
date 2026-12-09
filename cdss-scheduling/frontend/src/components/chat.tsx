// src/components/chat.tsx
"use client";

import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/card";
import { ScrollArea } from "@/components/scroll-area";
import { useEffect, useRef, useState } from "react";
import Bubble from "./chat/message";
import SendForm from "./chat/chat-form";
import { useAuth, getSessionId, errorMessage } from "@/auth/AuthContext";
import type { ChatMessage } from "@/app/page";

interface ChatProps {
  // Owned by page.tsx and shared with voice mode, so switching modes keeps the conversation
  messages: ChatMessage[];
  setMessages: React.Dispatch<React.SetStateAction<ChatMessage[]>>;
  onMicClick: () => void; // callback to open voice capture
}

export default function Chat({ messages, setMessages, onMicClick }: ChatProps) {
  const { user, logout, authFetch } = useAuth();
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const scrollAreaRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    scrollAreaRef.current?.scrollTo({ top: scrollAreaRef.current.scrollHeight, behavior: "smooth" });
  }, [messages]);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = input.trim();
    // One request at a time: a second "yes" while the first is in flight
    // used to send two requests on the same session
    if (!text || isLoading) return;

    setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: "user", content: text, mode: "text" }]);
    setInput("");
    setIsLoading(true);

    let reply: string;
    try {
      const res = await authFetch("/chat/text", {
        method: "POST",
        body: JSON.stringify({
          message: text,
          context: {
            session_id: getSessionId(),
            timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
            input_mode: "text",
          },
        }),
      });
      if (res.status === 401) return; // authFetch has logged out with a notice
      reply = res.ok ? (await res.json()).reply : await errorMessage(res, "Sorry, something went wrong");
    } catch (err) {
      console.error("Chat API error:", err);
      reply = "Sorry, I couldn't reach the assistant. Please check your connection and try again.";
    } finally {
      setIsLoading(false);
    }
    setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: "assistant", content: reply, mode: "text" }]);
  }

  return (
    <Card className="w-full h-[calc(100dvh-1rem-2px)] sm:h-[calc(100dvh-2rem-2px)] max-h-[750px] flex flex-col">
      <CardHeader className="py-2 sm:py-3">
        <div className="flex flex-row items-start justify-between gap-2">
          <div>
            <CardTitle className="text-lg text-gray-900">Clinic Scheduling Assistant</CardTitle>
            <CardDescription className="text-xs text-gray-500">
              {user?.role === "doctor"
                ? "Schedule, appointments and patient feedback."
                : "Books appointments only. Not medical advice. In an emergency, call 911."}
            </CardDescription>
          </div>
          <button
            type="button"
            onClick={logout}
            className="text-blue-600 bg-blue-50 border border-blue-100 rounded-md px-3 py-1 text-sm hover:bg-blue-100 transition whitespace-nowrap"
          >
            Logout
          </button>
        </div>
      </CardHeader>

      <CardContent className="flex-grow min-h-0 overflow-hidden p-0">
        <ScrollArea
          ref={scrollAreaRef}
          className="h-full overflow-y-auto w-full space-y-4 px-4"
          aria-live="polite"
        >
          {/* Voice items start empty until transcribed */}
          {messages.filter((m) => m.content).map((msg) => (
            <Bubble key={msg.id} message={msg} />
          ))}
          {isLoading && <div role="status" className="text-gray-500 italic">Assistant is typing…</div>}
        </ScrollArea>
      </CardContent>

      <CardFooter className="mt-auto border-t p-4">
        <SendForm
          input={input}
          handleSubmit={handleSubmit}
          isLoading={isLoading}
          handleInputChange={(e) => setInput(e.target.value)}
          onMicClick={onMicClick}
        />
      </CardFooter>
    </Card>
  );
}
