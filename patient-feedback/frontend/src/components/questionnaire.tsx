// src/components/questionnaire.tsx
// A follow-up questionnaire the patient's doctor set in the scheduler. Opens
// over the chat once a patient ID with a due questionnaire is entered.
"use client";

import { useState } from "react";
import { apiFetch, errorMessage, feedbackReply, FeedbackResult } from "@/lib/api";

export interface Questionnaire {
  id: number;
  doctor: string;
  questions: string[];
}

export default function QuestionnaireForm({
  questionnaire, patientId, onDone, onLater,
}: {
  questionnaire: Questionnaire;
  patientId: string;
  onDone: (reply: string) => void;
  onLater: () => void;
}) {
  const [answers, setAnswers] = useState<string[]>(questionnaire.questions.map(() => ""));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!answers.some((a) => a.trim())) {
      setError("Please answer at least one question.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const res = await apiFetch(`/questionnaires/${questionnaire.id}/answers`, {
        method: "POST",
        body: JSON.stringify({ patient_id: Number(patientId), answers }),
      });
      if (!res.ok) {
        setError(await errorMessage(res, "Sorry, your answers couldn't be sent"));
        return;
      }
      onDone(feedbackReply((await res.json()) as FeedbackResult));
    } catch {
      setError("Sorry, I couldn't reach the feedback service. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-10 flex items-center justify-center bg-black/40 p-2 sm:p-4">
      <form
        role="dialog"
        aria-modal="true"
        aria-labelledby="questionnaire-title"
        onSubmit={submit}
        className="w-full max-w-[440px] max-h-[calc(100dvh-1rem)] overflow-y-auto rounded-md bg-white p-4 shadow-lg"
      >
        <h2 id="questionnaire-title" className="text-lg font-semibold text-gray-900">Follow-up questionnaire</h2>
        <p className="mb-3 text-sm text-gray-600">
          From {questionnaire.doctor}. Your answers go to your doctor. In an emergency, call 911.
        </p>
        {questionnaire.questions.map((q, i) => (
          <div key={i} className="mb-3">
            <label htmlFor={`q${i}`} className="block text-sm font-medium text-gray-800">{i + 1}. {q}</label>
            <textarea
              id={`q${i}`}
              rows={2}
              maxLength={1000}
              value={answers[i]}
              onChange={(e) => setAnswers((prev) => prev.map((a, j) => (j === i ? e.target.value : a)))}
              className="mt-1 w-full rounded-md border border-gray-300 p-2 text-sm text-gray-900"
            />
          </div>
        ))}
        {error && <p role="alert" className="mb-2 text-sm text-red-600">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onLater} className="rounded-md px-3 py-2 text-sm text-gray-700 hover:bg-gray-100">
            Answer later
          </button>
          <button type="submit" disabled={busy}
                  className="rounded-md bg-blue-600 px-4 py-2 text-sm text-white hover:bg-blue-700 disabled:opacity-50">
            {busy ? "Sending…" : "Send answers"}
          </button>
        </div>
      </form>
    </div>
  );
}
