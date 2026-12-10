import { describe, expect, it } from "vitest";
import { stripEcho } from "./echo";

const AGENT = "नमस्ते जी! मीरिको से एआई सहायक बोल रहा हूं। क्या मैं जान सकता हूं कि मैं किससे बात कर रहा हूं और आपकी दुकान का नाम क्या है जी?";

describe("stripEcho", () => {
  it("drops pure echo of the agent's question", () => {
    expect(stripEcho("नमस्ते जी बोल रहा हूं क्या मैं जान सकता हूं कि मैं किससे बात कर रहा हूं", AGENT)).toBeNull();
  });
  it("keeps the retailer's own answer appended to an echo", () => {
    expect(stripEcho("नमस्ते जी बोल रहा हूं क्या मैं जान सकता हूं कि मैं किससे बात कर रहा हूं और आपकी दुकान का नाम क्या है मॉडर्न किराना स्टोर", AGENT)).toBe("मॉडर्न किराना स्टोर");
  });
  it("leaves a genuine answer untouched", () => {
    expect(stripEcho("मॉडर्न किराना स्टोर", AGENT)).toBe("मॉडर्न किराना स्टोर");
    expect(stripEcho("haan ji main Modern Kirana Store se bol raha hoon", AGENT)).toBe("haan ji main Modern Kirana Store se bol raha hoon");
  });
  it("ignores short text and missing agent text", () => {
    expect(stripEcho("हां जी", AGENT)).toBe("हां जी");
    expect(stripEcho("anything at all here ok", "")).toBe("anything at all here ok");
  });
});
