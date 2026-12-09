// src/app/page.tsx
"use client";

import { useEffect, useState } from "react";
import Chat from "@/components/chat";
import VoiceCapture from "@/components/voice-capture";
import { apiFetch } from "@/lib/api";
import QuestionnaireForm, { Questionnaire } from "@/components/questionnaire";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  mode?: "text" | "voice";
}

const WELCOME: ChatMessage = {
  id: "initialai",
  role: "assistant",
  content: "Hello, I'm the clinic's feedback assistant. Enter your patient ID above, then tell me how your " +
    "treatment, medication or visit has been going. I can't give medical advice.",
};

export default function Home() {
  const [showVoice, setShowVoice] = useState(false);
  // No login in this app: the patient ID is entered once and shared by both modes
  const [patientId, setPatientId] = useState("");

  // One transcript for both modes, kept here so switching between text and
  // voice doesn't unmount it. In memory only.
  const [messages, setMessages] = useState<ChatMessage[]>([WELCOME]);

  // The care agent books urgent cases in the background; its messages to this
  // patient (the booking, or "no slot: call 911 or your doctor") appear here
  useEffect(() => {
    if (!/^\d+$/.test(patientId)) return;
    const check = async () => {
      try {
        const res = await apiFetch(`/care-messages/${patientId}`);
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
    const timer = setInterval(check, 20000);
    return () => clearInterval(timer);
  }, [patientId]);

  // Follow-up questionnaires the patient's doctor set: checked once the ID
  // has stopped changing, then shown over the chat
  const [questionnaires, setQuestionnaires] = useState<Questionnaire[]>([]);
  useEffect(() => {
    setQuestionnaires([]);
    if (!/^\d+$/.test(patientId)) return;
    const timer = setTimeout(async () => {
      try {
        const res = await apiFetch(`/questionnaires/${patientId}`);
        if (res.ok) setQuestionnaires(((await res.json()) as { questionnaires: Questionnaire[] }).questionnaires);
      } catch {
        // offline: the questionnaire shows the next time the ID is entered
      }
    }, 800);
    return () => clearTimeout(timer);
  }, [patientId]);

  const say = (content: string) =>
    setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: "assistant", content }]);
  const current = questionnaires[0];

  return (
    <div className="bg-gray-50 min-h-screen flex items-center justify-center p-2 sm:p-4">
      {current && (
        <QuestionnaireForm
          key={current.id}
          questionnaire={current}
          patientId={patientId}
          onDone={(reply) => {
            say(reply);
            setQuestionnaires((prev) => prev.slice(1));
          }}
          onLater={() => {
            say(`You have a questionnaire from ${current.doctor} to answer. Enter your patient ID again any time ` +
              "to open it.");
            setQuestionnaires([]);
          }}
        />
      )}
      <div className="w-full max-w-[440px] shadow-lg border rounded-md bg-white">
        {showVoice ? (
          <VoiceCapture
            messages={messages}
            setMessages={setMessages}
            onClose={() => setShowVoice(false)}
            patientId={Number(patientId)}
          />
        ) : (
          <Chat
            messages={messages}
            setMessages={setMessages}
            onMicClick={() => setShowVoice(true)}
            patientId={patientId}
            setPatientId={setPatientId}
          />
        )}
      </div>
    </div>
  );
}
