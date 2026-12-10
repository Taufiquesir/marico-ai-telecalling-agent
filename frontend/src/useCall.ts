import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { api, ApiError, streamUrl } from "./api";
import { stripEcho } from "./audio/echo";
import { requestMicrophone, stopStream } from "./audio/microphone";
import { AgentVoice, BrowserRecognizer, recognitionSupported, ringTone } from "./audio/speech";
import { UtteranceRecorder } from "./audio/utterance";
import { initialState, reducer } from "./state/callReducer";
import type { ServerEvent, StartResponse } from "./types";
import { CallSocket } from "./ws/callSocket";

const RING_MS = 2500;
const CHUNK = 32 * 1024;
const uid = (): string => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`);

function speechErrorText(code: string): string {
  if (code === "not-allowed" || code === "service-not-allowed") return "The browser blocked speech recognition. Allow the microphone for this site, then start the call again. You can type meanwhile.";
  if (code === "network") return "Speech recognition could not reach its online service (needs Chrome or Edge and an internet connection). You can type instead.";
  if (code === "audio-capture") return "No working microphone was found. Check your input device. You can type instead.";
  return `Speech recognition error: ${code}. You can type instead.`;
}

export type MicStatus = "off" | "listening" | "denied" | "unavailable" | "paused";

export function useCall() {
  const [state, dispatch] = useReducer(reducer, initialState);
  const [mic, setMic] = useState<MicStatus>("off");
  const [inputMode, setInputMode] = useState<"text" | "browser-speech" | "server-speech">("text");
  const [bargeInEnabled, setBargeInEnabled] = useState(false);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [heard, setHeard] = useState("");                                   // live caption of what the microphone is hearing

  const socket = useRef<CallSocket | null>(null);
  const voice = useRef<AgentVoice | null>(null);
  const recorder = useRef<UtteranceRecorder | null>(null);
  const recognizer = useRef<BrowserRecognizer | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const stopRing = useRef<(() => void) | null>(null);
  const callRef = useRef<StartResponse | null>(null);
  const greeted = useRef(false);
  const agentSpeaking = useRef(false);
  const lastAgentText = useRef("");
  const resumeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const bargeRef = useRef(false);
  bargeRef.current = bargeInEnabled;

  const cleanup = useCallback(() => {
    stopRing.current?.(); stopRing.current = null;
    if (resumeTimer.current) { clearTimeout(resumeTimer.current); resumeTimer.current = null; }
    recognizer.current?.stop(); recognizer.current = null;
    recorder.current?.dispose(); recorder.current = null;
    stopStream(stream.current); stream.current = null;
    voice.current?.dispose(); voice.current = null;
    socket.current?.close(); socket.current = null;
    agentSpeaking.current = false;
    setMic("off");
  }, []);
  useEffect(() => cleanup, [cleanup]);                                      // tear everything down on unmount

  const interrupt = useCallback(() => {
    voice.current?.stop();
    agentSpeaking.current = false;
    dispatch({ kind: "agentSpeaking", on: false });
    socket.current?.sendJson({ type: "barge_in" });
  }, []);

  const holdMic = useCallback(() => {
    if (resumeTimer.current) { clearTimeout(resumeTimer.current); resumeTimer.current = null; }
    recorder.current?.setPaused(!bargeRef.current); recognizer.current?.setPaused(!bargeRef.current);
  }, []);
  /** Resume listening shortly AFTER the voice ends: Chrome delivers the last echo a moment late. */
  const releaseMicSoon = useCallback(() => {
    if (resumeTimer.current) clearTimeout(resumeTimer.current);
    resumeTimer.current = setTimeout(() => { resumeTimer.current = null; recorder.current?.setPaused(false); recognizer.current?.setPaused(false); }, 900);
  }, []);

  const sendText = useCallback((text: string, source = "typed", confidence: number | null = null) => {
    const clean = text.trim();
    if (!clean || !socket.current) return;
    if (agentSpeaking.current) interrupt();
    socket.current.sendReliable(uid(), { type: "user_text", text: clean, source, confidence });
  }, [interrupt]);

  const sendAudio = useCallback(async (blob: Blob, mime: string) => {
    const s = socket.current;
    if (!s) return;
    const buf = await blob.arrayBuffer();
    if (!s.sendJson({ type: "audio_start", mime })) { dispatch({ kind: "toast", level: "warn", text: "Connection lost; that speech was not sent." }); return; }
    for (let i = 0; i < buf.byteLength; i += CHUNK) s.sendBinary(buf.slice(i, i + CHUNK));
    s.sendJson({ type: "audio_end", id: uid() });
  }, []);

  const onSpeechStart = useCallback(() => {
    dispatch({ kind: "retailerSpeaking", on: true });
    if (agentSpeaking.current && bargeRef.current) interrupt();            // basic barge-in
  }, [interrupt]);

  const onEvent = useCallback((ev: ServerEvent) => {
    dispatch({ kind: "server", ev });
    const v = voice.current;
    if (ev.type === "ready" && !greeted.current) {
      greeted.current = true;
      const last = [...ev.transcript].reverse().find((e) => e.speaker === "agent");
      if (last?.tts === "browser" && v) v.speak(last.text, last.speech_lang ?? "en-IN");
    } else if (ev.type === "transcript" && ev.entry.speaker === "agent") {
      dispatch({ kind: "retailerSpeaking", on: false });
      lastAgentText.current = ev.entry.text;
      if (ev.entry.tts === "browser" && !bargeRef.current) { holdMic(); }                // stop listening BEFORE the voice starts (no echo)
      if (ev.entry.speech_lang) recognizer.current?.setLang(ev.entry.speech_lang);   // follows a language switch
      if (greeted.current && ev.entry.tts === "browser" && v) v.speak(ev.entry.text, ev.entry.speech_lang ?? "en-IN");
    } else if (ev.type === "agent_audio" && v) {
      void v.play(ev.audio_b64).catch(() => dispatch({ kind: "toast", level: "warn", text: "Audio playback failed; read the transcript." }));
    } else if (ev.type === "call_ended") {
      cleanup();
    }
  }, [cleanup, holdMic]);

  const start = useCallback(async (retailerId: string, wantVoice: boolean) => {
    cleanup();
    greeted.current = false;
    dispatch({ kind: "ringing" });
    if (wantVoice) stopRing.current = ringTone(RING_MS);
    const ringDone = new Promise((r) => setTimeout(r, RING_MS));
    let mediaOk = false;
    if (wantVoice) {
      const m = await requestMicrophone();
      if (m.ok) { stream.current = m.stream; mediaOk = true; setMic("listening"); }
      else { setMic(m.reason === "denied" ? "denied" : "unavailable"); dispatch({ kind: "toast", level: "warn", text: `${m.message} Continuing in text mode.` }); }
    }
    let call: StartResponse;
    try {
      call = await api.start(retailerId, mediaOk ? "voice" : "text");
    } catch (e) {
      cleanup(); dispatch({ kind: "reset" });
      dispatch({ kind: "toast", level: "error", text: e instanceof ApiError ? e.message : "Could not start the call." });
      return;
    }
    await ringDone;
    stopRing.current?.(); stopRing.current = null;
    callRef.current = call;
    setStartedAt(Date.now());
    dispatch({ kind: "started", call });
    voice.current = new AgentVoice();
    voice.current.onStart = () => { holdMic(); agentSpeaking.current = true; dispatch({ kind: "agentSpeaking", on: true }); recorder.current?.setPaused(!bargeRef.current); recognizer.current?.setPaused(!bargeRef.current); };
    voice.current.onEnd = () => { agentSpeaking.current = false; dispatch({ kind: "agentSpeaking", on: false }); releaseMicSoon(); };

    if (mediaOk && stream.current) {
      if (call.voice_tier === "unverified") dispatch({ kind: "toast", level: "warn", text: call.note ?? "Voice is not verified for this language." });
      if (call.stt.server_side) {
        recorder.current = new UtteranceRecorder(stream.current, {
          onSpeechStart, onLevel: (rms) => dispatch({ kind: "level", rms }),
          onUtterance: (blob, mime) => { dispatch({ kind: "retailerSpeaking", on: false }); void sendAudio(blob, mime); },
        });
        recorder.current.start();
        setInputMode("server-speech");
      } else if (recognitionSupported()) {
        recognizer.current = new BrowserRecognizer(call.speech_lang, {
          onFinal: (t, c) => {
            dispatch({ kind: "retailerSpeaking", on: false }); setHeard("");
            const clean = stripEcho(t, lastAgentText.current);                      // the microphone may have heard the agent itself
            if (clean) sendText(clean, "browser_stt", c);
          },
          onInterim: (t) => setHeard(t),
          onSpeechStart,
          onError: (code) => { setMic(code === "not-allowed" || code === "service-not-allowed" ? "denied" : "unavailable"); dispatch({ kind: "toast", level: "warn", text: speechErrorText(code) }); },
        });
        recognizer.current.start();
        setInputMode("browser-speech");
      } else {
        setMic("unavailable"); setInputMode("text");
        dispatch({ kind: "toast", level: "warn", text: "This browser has no speech recognition. Use text input (or Chrome)." });
      }
    } else setInputMode("text");

    socket.current = new CallSocket({ url: streamUrl(call.call_id), onEvent, onStatus: (status) => dispatch({ kind: "socket", status }) });
    socket.current.connect();
  }, [cleanup, onEvent, onSpeechStart, sendAudio, sendText, holdMic, releaseMicSoon]);

  const end = useCallback(async () => {
    const call = callRef.current;
    if (!call) return;
    try { await api.end(call.call_id); }
    catch (e) { dispatch({ kind: "toast", level: "error", text: e instanceof ApiError ? e.message : "Could not end the call." }); }
  }, []);

  const reset = useCallback(() => { cleanup(); callRef.current = null; setStartedAt(null); dispatch({ kind: "reset" }); }, [cleanup]);

  return { state, mic, heard, inputMode, bargeInEnabled, setBargeInEnabled, startedAt, start, end, sendText, interrupt, reset, dismissToast: (id: number) => dispatch({ kind: "dismissToast", id }) };
}
