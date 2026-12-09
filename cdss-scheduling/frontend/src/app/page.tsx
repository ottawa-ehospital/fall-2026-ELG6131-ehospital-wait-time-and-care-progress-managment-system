// src/app/page.tsx
"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@/auth/AuthContext";
import LoginSignupForm from "@/auth/LoginSignupForm";
import Chat from "@/components/chat";
import VoiceCapture from "@/components/voice-capture";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  mode?: "text" | "voice";
}

export default function Home() {
  const { user, authFetch } = useAuth();
  const [showVoice, setShowVoice] = useState(false);

  // One transcript for both modes, kept here so switching between text and
  // voice doesn't unmount it. In memory only: patient conversations are not
  // written to browser storage. The backend logs every turn either way.
  const [messages, setMessages] = useState<ChatMessage[]>([]);

  useEffect(() => {
    if (!user) {
      setMessages([]);
      setShowVoice(false);
    } else {
      setMessages((prev) =>
        prev.length
          ? prev
          : [{
              id: "initialai",
              role: "assistant",
              content: user.role === "doctor"
                ? `Hello Dr. ${user.lname || user.fname}, I'm the clinic's scheduling assistant. I can show your schedule and appointments, cancel appointments, and show patient feedback. How can I help?`
                : `Hello ${user.fname || "there"}, I'm the clinic's scheduling assistant. I can book, move or cancel appointments, and pass feedback about your care to your care team. I can't give medical advice. How can I help?`,
            }]
      );
    }
  }, [user]);

  // The care agent books urgent cases in the background; its messages to the
  // patient (the booking, or "no slot: call 911 or your doctor") appear here
  useEffect(() => {
    if (user?.role !== "patient") return;
    const check = async () => {
      try {
        const res = await authFetch("/care-messages");
        if (!res.ok) return;
        const { messages: notes } = (await res.json()) as { messages: string[] };
        if (notes.length) {
          setMessages((prev) => [
            ...prev,
            ...notes.map((n) => ({ id: crypto.randomUUID(), role: "assistant" as const, content: `**${n}**` })),
          ]);
        }
      } catch {
        // offline for a moment: the next check retries
      }
    };
    check();
    const timer = setInterval(check, 20000);
    return () => clearInterval(timer);
  }, [user, authFetch]);

  // Not logged in: only the login/signup form is rendered
  if (!user) {
    return <LoginSignupForm />;
  }

  return (
    <div className="bg-gray-50 min-h-screen flex items-center justify-center p-2 sm:p-4">
      {/* Fluid width: a fixed 440px card overflowed phones sideways */}
      <div className="w-full max-w-[440px] shadow-lg border rounded-md bg-white">
        {showVoice ? (
          <VoiceCapture messages={messages} setMessages={setMessages} onClose={() => setShowVoice(false)} />
        ) : (
          <Chat messages={messages} setMessages={setMessages} onMicClick={() => setShowVoice(true)} />
        )}
      </div>
    </div>
  );
}
