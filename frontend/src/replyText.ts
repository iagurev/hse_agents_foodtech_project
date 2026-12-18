// Keep up with frequent snapshots and limit the delay for a whole reply delivered at once.
export function nextReplyText(shown: string, output: string, active: boolean): string {
  if (!output.startsWith(shown)) return output;
  const remaining = output.length - shown.length;
  const step = Math.max(3, Math.ceil(remaining / (active ? 5 : 14)));
  let end = shown.length + step;
  const next = output.charCodeAt(end);
  if (next >= 0xdc00 && next <= 0xdfff) end++;
  return output.slice(0, end);
}
