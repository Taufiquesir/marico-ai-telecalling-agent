import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AgentVoice } from "./speech";

describe("AgentVoice", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    (globalThis as unknown as Record<string, unknown>).SpeechSynthesisUtterance = class { text: string; constructor(t: string) { this.text = t; } };
    (window as unknown as Record<string, unknown>).speechSynthesis = { speak: vi.fn(), cancel: vi.fn(), getVoices: () => [] };
  });
  afterEach(() => { vi.useRealTimers(); });

  it("resumes listening even if the browser never reports the end of speech", () => {
    const v = new AgentVoice();
    const ended = vi.fn();
    v.onEnd = ended;
    v.speak("namaste", "hi-IN");
    expect(ended).not.toHaveBeenCalled();
    vi.advanceTimersByTime(10_000);
    expect(ended).toHaveBeenCalledTimes(1);
  });

  it("does not fire the watchdog after the speech was stopped", () => {
    const v = new AgentVoice();
    const ended = vi.fn();
    v.onEnd = ended;
    v.speak("namaste", "hi-IN");
    v.stop();
    vi.advanceTimersByTime(10_000);
    expect(ended).not.toHaveBeenCalled();
  });
});
