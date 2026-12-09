// src/components/chat.tsx
// Mirrors cdss-scheduling's chat.tsx; the header has a patient ID field in
// place of the logout button, and messages go to the feedback service.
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
import { apiFetch, CHAT_SESSION_ID, errorMessage, feedbackReply } from "@/lib/api";
import type { ChatMessage } from "@/app/page";

interface ChatProps {
  // Owned by page.tsx and shared with voice mode, so switching modes keeps the conversation
  messages: ChatMessage[];
  setMessages: React.Dispatch<React.SetStateAction<ChatMessage[]>>;
  onMicClick: () => void; // callback to open voice capture
  patientId: string;
  setPatientId: (id: string) => void;
}

const validId = (id: string) => /^\d+$/.test(id) && Number(id) > 0;

export default function Chat({ messages, setMessages, onMicClick, patientId, setPatientId }: ChatProps) {
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const scrollAreaRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    scrollAreaRef.current?.scrollTo({ top: scrollAreaRef.current.scrollHeight, behavior: "smooth" });
  }, [messages]);

  const say = (content: string) =>
    setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: "assistant", content, mode: "text" }]);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = input.trim();
    if (!text || isLoading) return;
    // The original app guessed a random patient ID when none was given
    if (!validId(patientId)) {
      say("Please enter your patient ID (a number) above first.");
      return;
    }

    setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: "user", content: text, mode: "text" }]);
    setInput("");
    setIsLoading(true);

    let reply: string;
    try {
      const res = await apiFetch("/chatbot/", {
        method: "POST",
        body: JSON.stringify({ patient_id: Number(patientId), feedback: text, session_id: CHAT_SESSION_ID }),
      });
      reply = res.ok ? feedbackReply(await res.json()) : await errorMessage(res, "Sorry, something went wrong");
    } catch (err) {
      console.error("Feedback API error:", err);
      reply = "Sorry, I couldn't reach the feedback service. Please check your connection and try again.";
    } finally {
      setIsLoading(false);
    }
    say(reply);
  }

  function openVoice() {
    if (!validId(patientId)) {
      say("Please enter your patient ID above before using voice.");
      return;
    }
    onMicClick();
  }

  return (
    <Card className="w-full h-[calc(100dvh-1rem-2px)] sm:h-[calc(100dvh-2rem-2px)] max-h-[750px] flex flex-col">
      <CardHeader className="py-2 sm:py-3">
        <div className="flex flex-row items-start justify-between gap-2">
          <div>
            <CardTitle className="text-lg text-gray-900">Patient Feedback</CardTitle>
            <CardDescription className="text-xs text-gray-500">
              Tell us how your care is going. Not medical advice. In an emergency, call 911.
            </CardDescription>
          </div>
          <label className="flex items-center gap-1 text-sm text-gray-700 whitespace-nowrap">
            Patient ID
            <input
              inputMode="numeric"
              value={patientId}
              onChange={(e) => setPatientId(e.target.value.trim())}
              placeholder="e.g. 11"
              aria-label="Patient ID"
              className="w-16 rounded-md border border-blue-100 bg-blue-50 px-2 py-1 text-sm text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
          </label>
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
          onMicClick={openVoice}
        />
      </CardFooter>
    </Card>
  );
}
