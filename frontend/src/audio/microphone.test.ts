import { describe, expect, it, vi } from "vitest";
import { requestMicrophone, stopStream } from "./microphone";

const nav = (impl: () => Promise<unknown>) => ({ mediaDevices: { getUserMedia: vi.fn(impl) } }) as unknown as Navigator;
const rejectWith = (name: string) => nav(() => Promise.reject(Object.assign(new Error(name), { name })));

describe("requestMicrophone", () => {
  it("returns the stream when permission is granted", async () => {
    const stream = { getTracks: () => [] } as unknown as MediaStream;
    const r = await requestMicrophone(nav(() => Promise.resolve(stream)), true);
    expect(r).toEqual({ ok: true, stream });
  });
  it("reports a denied permission with an actionable message", async () => {
    const r = await requestMicrophone(rejectWith("NotAllowedError"), true);
    expect(r.ok).toBe(false);
    if (!r.ok) { expect(r.reason).toBe("denied"); expect(r.message).toMatch(/text mode/i); }
  });
  it.each([["NotFoundError", "not_found"], ["NotReadableError", "busy"], ["WeirdError", "error"]])("maps %s to %s", async (name, reason) => {
    const r = await requestMicrophone(rejectWith(name), true);
    expect(!r.ok && r.reason).toBe(reason);
  });
  it("refuses insecure pages and browsers without getUserMedia", async () => {
    expect((await requestMicrophone(nav(() => Promise.resolve({})), false))).toMatchObject({ ok: false, reason: "insecure" });
    expect((await requestMicrophone({} as Navigator, true))).toMatchObject({ ok: false, reason: "unsupported" });
  });
  it("stops every track on cleanup and tolerates null", () => {
    const stop = vi.fn();
    stopStream({ getTracks: () => [{ stop }, { stop }] } as unknown as MediaStream);
    expect(stop).toHaveBeenCalledTimes(2);
    expect(() => stopStream(null)).not.toThrow();
  });
});
