export type MicResult =
  | { ok: true; stream: MediaStream }
  | { ok: false; reason: "denied" | "not_found" | "unsupported" | "insecure" | "busy" | "error"; message: string };

/** Ask for the microphone and translate browser errors into messages a user can act on. */
export async function requestMicrophone(
  nav: Pick<Navigator, "mediaDevices"> | undefined = typeof navigator === "undefined" ? undefined : navigator,
  secure: boolean = typeof window === "undefined" ? true : window.isSecureContext,
): Promise<MicResult> {
  if (!secure) return { ok: false, reason: "insecure", message: "Microphone access needs https or localhost." };
  if (!nav?.mediaDevices?.getUserMedia) return { ok: false, reason: "unsupported", message: "This browser cannot access a microphone." };
  try {
    const stream = await nav.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    return { ok: true, stream };
  } catch (e) {
    const name = (e as DOMException).name;
    if (name === "NotAllowedError" || name === "SecurityError")
      return { ok: false, reason: "denied", message: "Microphone permission was denied. Allow it in the browser address bar, or use text mode." };
    if (name === "NotFoundError" || name === "OverconstrainedError")
      return { ok: false, reason: "not_found", message: "No microphone was found. Use text mode or plug one in." };
    if (name === "NotReadableError" || name === "AbortError")
      return { ok: false, reason: "busy", message: "The microphone is in use by another application." };
    return { ok: false, reason: "error", message: "The microphone could not be started." };
  }
}

export function stopStream(stream: MediaStream | null | undefined): void {
  stream?.getTracks().forEach((t) => t.stop());
}
