import type { CSSProperties } from "react";

// A screen's wireframe as the `layout` field of a `screen` record stores it. The server checks the same rules on
// every version (backend/app/work/layouts.py); here they decide what is drawn and what the editor may write.

export interface WireElement { type: string; text?: string; style?: Record<string, string | number> }
export interface Layout { align?: "center" | "left"; elements: WireElement[] }

export const STYLE_KEYS = ["color", "backgroundColor", "fontSize", "fontWeight", "fontFamily", "padding", "margin",
  "border", "borderRadius", "width", "height", "textAlign"] as const;
export const STYLE_LABEL: Record<string, string> = {
  color: "Text colour", backgroundColor: "Background", fontSize: "Font size", fontWeight: "Weight", fontFamily: "Font",
  padding: "Padding", margin: "Margin", border: "Border", borderRadius: "Corner radius", width: "Width", height: "Height",
  textAlign: "Text align",
};
/** Drawn as what they are; any other type (a wheel, a chart) is a labelled box the designer can shape with styles. */
export const KNOWN_TYPES = ["heading", "text", "button", "input", "image", "list", "card", "message", "link", "divider",
  "form", "nav"] as const;
export const MAX_ELEMENTS = 100;
const UNSAFE = /url\s*\(|expression|javascript:|[<>;{}\\]|@import/i;
const TYPE = /^[a-z][a-z0-9_ -]{0,39}$/;

export const isLayout = (v: unknown): v is Layout =>
  Boolean(v && typeof v === "object" && Array.isArray((v as Layout).elements));

export const emptyLayout = (): Layout => ({ align: "center", elements: [] });

/** A value the server accepts for a style: short and unable to load anything. */
export const safeValue = (v: unknown): v is string | number =>
  (typeof v === "string" || (typeof v === "number" && Number.isFinite(v))) && String(v).length <= 60 && !UNSAFE.test(String(v));

/** Only the allowed properties with safe values, as React style (set through the DOM, never as HTML). */
export function styleOf(style: WireElement["style"]): CSSProperties {
  const out: Record<string, string | number> = {};
  for (const [k, v] of Object.entries(style ?? {})) {
    if ((STYLE_KEYS as readonly string[]).includes(k) && safeValue(v)) out[k] = v;
  }
  return out as CSSProperties;
}

/** What is wrong with a layout before it is saved: the same rules the server applies. */
export function problems(layout: Layout): string[] {
  const out: string[] = [];
  if (layout.elements.length > MAX_ELEMENTS) out.push(`A screen can have at most ${MAX_ELEMENTS} elements.`);
  layout.elements.forEach((e, i) => {
    if (!TYPE.test(e.type)) out.push(`Element ${i + 1} needs a type of lowercase letters, such as button.`);
    if ((e.text ?? "").length > 500) out.push(`The text of element ${i + 1} is longer than 500 characters.`);
    for (const [k, v] of Object.entries(e.style ?? {})) {
      if (!(STYLE_KEYS as readonly string[]).includes(k)) out.push(`Element ${i + 1}: ${k} is not a style a wireframe uses.`);
      else if (!safeValue(v)) out.push(`Element ${i + 1}: ${STYLE_LABEL[k]} must be a short plain value such as 16px or #1f2a44.`);
    }
  });
  return out;
}

/** The layout without empty texts and styles, as it is stored. */
export function cleaned(layout: Layout): Layout {
  return {
    align: layout.align === "left" ? "left" : "center",
    elements: layout.elements.map((e) => {
      const style = Object.fromEntries(Object.entries(e.style ?? {}).filter(([, v]) => String(v).trim() !== ""));
      return { type: e.type.trim(), ...(e.text?.trim() ? { text: e.text.trim() } : {}),
        ...(Object.keys(style).length ? { style } : {}) };
    }),
  };
}

export function move<T>(list: T[], from: number, to: number): T[] {
  if (to < 0 || to >= list.length) return list;
  const next = [...list];
  const [x] = next.splice(from, 1);
  next.splice(to, 0, x);
  return next;
}
