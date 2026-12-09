//voice-capture.tsx
"use client";
/**
 * Voice mode over the OpenAI Realtime API (GA), connected with WebRTC.
 *
 * Rewritten because the old version used @openai/realtime-api-beta, which
 * speaks the beta realtime protocol that OpenAI has disabled
 * (beta_api_shape_disabled), and put the real OpenAI key in the browser.
 *
 * Flow:
 *  1. Ask our backend for an ephemeral key (POST /realtime/session). The
 *     backend sets the instructions and the chat_voice tool.
 *  2. WebRTC to OpenAI: the mic goes up as an audio track, the assistant's
 *     voice comes back as one. Events travel on the "oai-events" data channel.
 *  3. When the model calls chat_voice, forward the user's words to our backend
 *     (/chat/voice), the same pipeline as text chat, and hand the reply back.
 *
 * The transcript is shared with text chat (owned by page.tsx), so the patient
 * can switch modes mid-conversation. Recent text turns are given to the voice
 * session as context when it opens.
 */
import { useState, useRef, useEffect, useCallback } from "react";
import { WavRenderer } from "../utils/wav_renderer";
import Bubble from "./chat/message";
import { useAuth, getSessionId, errorMessage } from "../auth/AuthContext";
import type { ChatMessage } from "@/app/page";

interface VoiceCaptureProps {
  messages: ChatMessage[];
  setMessages: React.Dispatch<React.SetStateAction<ChatMessage[]>>;
  onClose: () => void;
}

// Realtime API events are loosely typed JSON; only the fields used here
interface RealtimeEvent {
  type: string;
  item?: { id?: string; type?: string; role?: string };
  item_id?: string;
  transcript?: string;
  delta?: string;
  name?: string;
  call_id?: string;
  arguments?: string;
  response?: { status?: string };
  error?: { message?: string };
}

const OPENAI_CALLS_URL = "https://api.openai.com/v1/realtime/calls";
// How many recent transcript turns to hand the voice session as context
const CONTEXT_TURNS = 10;
// Our own ids for context items, so their echo events can be ignored
const CONTEXT_ID_PREFIX = "ctx_";

export default function VoiceCapture({ messages, setMessages, onClose }: VoiceCaptureProps) {
  const { authFetch } = useAuth();

  const [status, setStatus] = useState<"connecting" | "connected" | "error">("connecting");
  const [errorText, setErrorText] = useState("");
  const [checking, setChecking] = useState(false);

  // Snapshot for the connect effect, which runs once and would otherwise see
  // only the first render's messages
  const messagesRef = useRef(messages);
  messagesRef.current = messages;

  // The backend's reply goes into the transcript the moment it arrives. The
  // model then reads it aloud as a new assistant item, which is hidden: the
  // exact backend text is already on screen.
  const awaitingReadoutRef = useRef(false);
  const hiddenIdsRef = useRef<Set<string>>(new Set());
  const lastCallRef = useRef<{ message: string; at: number } | null>(null);
  // The browser's own transcript of the latest utterance, sent with each
  // request so the backend can check a spoken yes/no against it
  const lastTranscriptRef = useRef<string>("");
  // A response.create sent while another response is running is rejected
  // (conversation_already_has_active_response), so read-outs queue until
  // the current response finishes
  const responseActiveRef = useRef(false);
  const queuedResponseRef = useRef<object | null>(null);
  const closingRef = useRef(false);

  const pcRef = useRef<RTCPeerConnection | null>(null);
  const dcRef = useRef<RTCDataChannel | null>(null);
  const micRef = useRef<MediaStream | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const micAnalyserRef = useRef<AnalyserNode | null>(null);
  const botAnalyserRef = useRef<AnalyserNode | null>(null);

  const clientCanvasRef = useRef<HTMLCanvasElement>(null);
  const serverCanvasRef = useRef<HTMLCanvasElement>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  // Insert a message, or update it in place, keeping first-seen order. User
  // transcripts arrive after the assistant has started replying, so each
  // message gets its slot when the item is created and its text when ready.
  const upsertLine = useCallback(
    (id: string, role: ChatMessage["role"], update: (text: string) => string) => {
      setMessages((prev) => {
        const i = prev.findIndex((m) => m.id === id);
        if (i === -1) return [...prev, { id, role, content: update(""), mode: "voice" }];
        const next = prev.slice();
        next[i] = { ...next[i], content: update(next[i].content) };
        return next;
      });
    },
    [setMessages]
  );

  const send = useCallback((event: object) => {
    const dc = dcRef.current;
    if (dc && dc.readyState === "open") dc.send(JSON.stringify(event));
  }, []);

  const requestResponse = useCallback((event: object) => {
    if (responseActiveRef.current) queuedResponseRef.current = event;
    else send(event);
  }, [send]);

  const addReply = useCallback((callId: string, text: string) => {
    setMessages((prev) => [...prev, { id: `reply_${callId}`, role: "assistant", content: text, mode: "voice" }]);
  }, [setMessages]);

  // The model asked us to run chat_voice: send the user's words to our backend
  const runChatVoice = useCallback(
    async (callId: string, argsJson: string) => {
      // Every call_id needs an output or the model waits on it forever
      const answer = (output: object, readOut: string | null) => {
        send({
          type: "conversation.item.create",
          item: { type: "function_call_output", call_id: callId, output: JSON.stringify(output) },
        });
        if (readOut === null) return;
        awaitingReadoutRef.current = true;
        requestResponse({
          type: "response.create",
          response: {
            // Session instructions alone weren't enough: the model said "here
            // are the slots for next week" and read none of them. A
            // per-response instruction is followed much more closely.
            instructions:
              "Read the following to the user exactly as written, word for word, including every " +
              "numbered or bulleted line. Add nothing before or after it.\n\n" + readOut,
            // No tools while reading out: the model called chat_voice again
            // mid read-out, sending the same request twice
            tool_choice: "none",
          },
        });
      };

      // Malformed arguments (a filler sound transcribed as Chinese) used to
      // throw and tell the patient the system was down
      let message = "";
      try {
        message = String(JSON.parse(argsJson || "{}").message ?? "").trim();
      } catch {
        console.warn("[voice] chat_voice arguments were not valid JSON");
      }
      if (!message) {
        const retry = "Sorry, I didn't catch that. Could you say it again?";
        addReply(callId, retry);
        answer({ reply: retry }, retry);
        return;
      }

      // Same words again within a few seconds: already being handled
      const last = lastCallRef.current;
      if (last && last.message === message && Date.now() - last.at < 5000) {
        answer({ note: "Duplicate request, already answered." }, null);
        return;
      }
      lastCallRef.current = { message, at: Date.now() };

      let reply = "Sorry, I couldn't reach the scheduling system. Please try again.";
      setChecking(true);
      try {
        const res = await authFetch("/chat/voice", {
          method: "POST",
          body: JSON.stringify({
            message,
            context: {
              session_id: getSessionId(),
              timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
              input_mode: "voice",
              transcript: lastTranscriptRef.current,
            },
          }),
        });
        if (res.status === 401) {
          // authFetch has logged out; still answer so the model isn't left waiting
          answer({ reply: "Your session expired." }, null);
          return;
        }
        reply = res.ok ? (await res.json()).reply || reply : await errorMessage(res, reply);
      } catch (err) {
        console.error("[voice] chat_voice failed:", err);
      } finally {
        setChecking(false);
      }
      addReply(callId, reply);
      // Only the reply text goes back; the slot list is already written out inside it
      answer({ reply }, reply);
    },
    [authFetch, send, requestResponse, addReply]
  );

  const teardown = useCallback(() => {
    closingRef.current = true;
    dcRef.current?.close();
    pcRef.current?.close();
    micRef.current?.getTracks().forEach((t) => t.stop());
    audioCtxRef.current?.close();
    dcRef.current = null;
    pcRef.current = null;
    micRef.current = null;
    audioCtxRef.current = null;
    micAnalyserRef.current = null;
    botAnalyserRef.current = null;
  }, []);

  const fail = useCallback((text: string) => {
    if (closingRef.current) return;
    setErrorText(text);
    setStatus("error");
    teardown();
  }, [teardown]);

  const handleEvent = useCallback(
    (ev: RealtimeEvent) => {
      switch (ev.type) {
        case "response.created":
          responseActiveRef.current = true;
          break;
        case "response.done": {
          responseActiveRef.current = false;
          // A read-out that failed or was cut off must not hide the next reply
          if (ev.response?.status && ev.response.status !== "completed") awaitingReadoutRef.current = false;
          const queued = queuedResponseRef.current;
          if (queued) {
            queuedResponseRef.current = null;
            send(queued);
          }
          break;
        }
        case "conversation.item.added": {
          const item = ev.item;
          // Context we seeded from the transcript is already on screen
          if (!item?.id || item.type !== "message" || item.id.startsWith(CONTEXT_ID_PREFIX)) break;
          if (item.role === "assistant" && awaitingReadoutRef.current) {
            // The spoken read-out of a reply that's already on screen
            awaitingReadoutRef.current = false;
            hiddenIdsRef.current.add(item.id);
          } else if (item.role === "user" || item.role === "assistant") {
            upsertLine(item.id, item.role, (t) => t);
          }
          break;
        }
        case "conversation.item.input_audio_transcription.completed": {
          const text = (ev.transcript || "").trim();
          lastTranscriptRef.current = text;
          if (ev.item_id) upsertLine(ev.item_id, "user", () => text || "(inaudible)");
          break;
        }
        case "response.output_audio_transcript.delta":
          if (ev.item_id && !hiddenIdsRef.current.has(ev.item_id)) upsertLine(ev.item_id, "assistant", (t) => t + (ev.delta || ""));
          break;
        case "response.output_audio_transcript.done":
          if (ev.item_id && !hiddenIdsRef.current.has(ev.item_id)) upsertLine(ev.item_id, "assistant", () => ev.transcript || "");
          break;
        case "response.function_call_arguments.done":
          if (ev.name === "chat_voice" && ev.call_id) runChatVoice(ev.call_id, ev.arguments || "");
          break;
        case "error":
          console.error("[voice] realtime error:", ev.error);
          awaitingReadoutRef.current = false;
          setErrorText(ev.error?.message || "The voice service reported an error.");
          break;
      }
    },
    [upsertLine, runChatVoice, send]
  );

  // Connect once on mount. `cancelled` covers React StrictMode's dev-only
  // mount/unmount/mount, and closing the panel mid-connect.
  useEffect(() => {
    let cancelled = false;
    closingRef.current = false;

    (async () => {
      try {
        // 1. Ephemeral key from our backend
        const res = await authFetch("/realtime/session", { method: "POST" });
        if (res.status === 401) return; // logged out with a notice
        if (!res.ok) throw new Error(await errorMessage(res, "Could not start a voice session"));
        const { value: ephemeralKey } = await res.json();
        if (cancelled) return;

        // 2. Microphone
        const mic = await navigator.mediaDevices.getUserMedia({ audio: true });
        if (cancelled) {
          mic.getTracks().forEach((t) => t.stop());
          return;
        }
        micRef.current = mic;

        const audioCtx = new AudioContext();
        audioCtxRef.current = audioCtx;
        const micAnalyser = audioCtx.createAnalyser();
        audioCtx.createMediaStreamSource(mic).connect(micAnalyser);
        micAnalyserRef.current = micAnalyser;

        // 3. WebRTC peer: mic up, assistant voice down, events on a data channel
        const pc = new RTCPeerConnection();
        pcRef.current = pc;
        mic.getTracks().forEach((t) => pc.addTrack(t, mic));

        // A dropped network or an expired realtime session used to leave the
        // UI looking connected with the mic still open
        pc.onconnectionstatechange = () => {
          if (["failed", "disconnected", "closed"].includes(pc.connectionState)) {
            fail("The voice connection was lost. Go back to chat and open voice mode again.");
          }
        };

        const audioEl = new Audio();
        audioEl.autoplay = true;
        pc.ontrack = (e) => {
          audioEl.srcObject = e.streams[0];
          const botAnalyser = audioCtx.createAnalyser();
          audioCtx.createMediaStreamSource(e.streams[0]).connect(botAnalyser);
          botAnalyserRef.current = botAnalyser;
        };

        const dc = pc.createDataChannel("oai-events");
        dcRef.current = dc;
        dc.onmessage = (m) => handleEvent(JSON.parse(m.data));
        dc.onclose = () => fail("The voice session ended. Go back to chat and open voice mode again.");
        dc.onopen = () => {
          setStatus("connected");

          // Hand over the recent conversation so voice can pick up where text left off
          const recent = messagesRef.current.filter((m) => m.content && m.id !== "initialai").slice(-CONTEXT_TURNS);
          recent.forEach((m, i) =>
            dc.send(JSON.stringify({
              type: "conversation.item.create",
              item: {
                id: `${CONTEXT_ID_PREFIX}${i}`,
                type: "message",
                role: m.role,
                content: [{ type: m.role === "user" ? "input_text" : "output_text", text: m.content }],
              },
            }))
          );

          // Fresh conversation: the session instructions say how to greet.
          // Mid-conversation: a short cue instead of greeting all over again.
          dc.send(JSON.stringify(
            recent.length
              ? { type: "response.create", response: { instructions: 'Say only: "Voice mode is on. Go ahead."' } }
              : { type: "response.create" }
          ));
        };

        const offer = await pc.createOffer();
        await pc.setLocalDescription(offer);
        if (cancelled) return;
        const sdpRes = await fetch(OPENAI_CALLS_URL, {
          method: "POST",
          body: offer.sdp,
          headers: { Authorization: `Bearer ${ephemeralKey}`, "Content-Type": "application/sdp" },
        });
        if (!sdpRes.ok) throw new Error(`OpenAI rejected the voice connection (HTTP ${sdpRes.status})`);
        const answerSdp = await sdpRes.text();
        if (cancelled) return;
        await pc.setRemoteDescription({ type: "answer", sdp: answerSdp });
      } catch (err) {
        if (cancelled) return;
        console.error("[voice] connect failed:", err);
        const denied = err instanceof DOMException && err.name === "NotAllowedError";
        fail(denied ? "Microphone access was blocked. Allow it in the browser and try again."
                    : err instanceof Error ? err.message : "Voice connection failed.");
      }
    })();

    return () => {
      cancelled = true;
      teardown();
    };
    // Connect exactly once per mount
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Level bars for the mic (blue) and the assistant (green)
  useEffect(() => {
    let running = true;
    const draw = (canvas: HTMLCanvasElement | null, analyser: AnalyserNode | null, color: string) => {
      if (!canvas) return;
      // Match the canvas to its displayed size; the 300x150 default was
      // drawn squashed into the 128x64 box
      if (canvas.width !== canvas.offsetWidth || canvas.height !== canvas.offsetHeight) {
        canvas.width = canvas.offsetWidth;
        canvas.height = canvas.offsetHeight;
      }
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      let values = new Float32Array([0]);
      if (analyser) {
        const bytes = new Uint8Array(analyser.frequencyBinCount);
        analyser.getByteFrequencyData(bytes);
        // Lower third of the spectrum is where speech sits
        values = Float32Array.from(bytes.slice(0, Math.floor(bytes.length / 3)), (b) => b / 255);
      }
      WavRenderer.drawBars(canvas, ctx, values, color, 10, 0, 8);
    };
    const render = () => {
      if (!running) return;
      draw(clientCanvasRef.current, micAnalyserRef.current, "#0099ff");
      draw(serverCanvasRef.current, botAnalyserRef.current, "#009900");
      requestAnimationFrame(render);
    };
    render();
    return () => {
      running = false;
    };
  }, []);

  const disconnect = useCallback(() => {
    teardown();
    onClose();
  }, [teardown, onClose]);

  return (
    <div className="flex flex-col h-[calc(100dvh-1rem-2px)] sm:h-[calc(100dvh-2rem-2px)] max-h-[750px]">
      <div className="flex-grow overflow-y-auto p-2 sm:p-4" aria-live="polite">
        <div className="space-y-6 py-2">
          {/* The same transcript as text chat, rendered the same way */}
          {messages.filter((m) => m.content).map((m) => (
            <Bubble key={m.id} message={m} />
          ))}
          {status === "connecting" && <div role="status" className="text-sm text-gray-500">Connecting voice…</div>}
          {checking && <div role="status" className="text-sm text-gray-500 italic">Checking the schedule…</div>}
          {errorText && <div role="alert" className="text-sm text-red-600">{errorText}</div>}
          <div ref={messagesEndRef} />
        </div>
      </div>

      <div className="visualization flex justify-center gap-8 p-4 border-t" aria-hidden="true">
        <div className="visualization-entry client w-32">
          <canvas ref={clientCanvasRef} className="w-full h-16" />
        </div>
        <div className="visualization-entry server w-32">
          <canvas ref={serverCanvasRef} className="w-full h-16" />
        </div>
      </div>

      <div className="p-4 border-t mt-auto">
        <button
          type="button"
          onClick={disconnect}
          className="w-full bg-gray-100 hover:bg-gray-200 text-gray-800 font-semibold py-2 px-4 rounded"
        >
          Back to Chat
        </button>
      </div>
    </div>
  );
}
