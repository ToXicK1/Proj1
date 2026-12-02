import { useEffect, useState } from "react";
import { decodeCodes } from "./c4";

// Mermaid runs in this browser from our own bundle; the text is never sent anywhere. The drawing is shown as an image,
// so nothing in it can run or load anything, on top of Mermaid's own strict mode.
let next = 0;

export function MermaidView({ text, alt }: { text: string; alt: string }) {
  const [src, setSrc] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    let url: string | null = null;
    setSrc(null);
    setError(null);
    (async () => {
      const { default: mermaid } = await import("mermaid");
      mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: "neutral", htmlLabels: false, flowchart: { htmlLabels: false, useMaxWidth: false } });
      const { svg } = await mermaid.render(`mermaid-view-${(next += 1)}`, text);
      if (!live) return;
      url = URL.createObjectURL(new Blob([decodeCodes(svg)], { type: "image/svg+xml" }));
      setSrc(url);
    })().catch(() => { if (live) setError("Mermaid could not draw this diagram."); });
    return () => { live = false; if (url) URL.revokeObjectURL(url); };
  }, [text]);
  if (error) return <p role="alert" className="error">{error}</p>;
  if (!src) return <p className="muted small" role="status">Drawing…</p>;
  return <div className="c4-mermaid"><img src={src} alt={alt} /></div>;
}
