/** Removes the agent's own words from what the microphone heard (speaker echo). */

const tokens = (s: string): string[] =>
  s.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}\p{M}\s]/gu, " ").split(/\s+/).filter(Boolean);

/**
 * If most of `heard` is made of words the agent just said, it is echo. Returns the text with the echoed words removed
 * (the retailer's real answer, if any was appended), or null when nothing is left. Short or unrelated text is returned unchanged.
 */
export function stripEcho(heard: string, agentText: string): string | null {
  const said = new Set(tokens(agentText));
  const words = tokens(heard);
  if (!said.size || words.length < 4) return heard;
  const echoed = words.filter((w) => said.has(w)).length;
  if (echoed / words.length < 0.6) return heard;
  const rest = words.filter((w) => !said.has(w));
  return rest.length ? rest.join(" ") : null;
}
