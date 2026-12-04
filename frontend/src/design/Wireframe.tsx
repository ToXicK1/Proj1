import type { ReactNode } from "react";
import { type Layout, type WireElement, styleOf } from "./layout";

// Draws a screen's wireframe from its stored layout. Every element is a plain React element with its text as text,
// so nothing in a layout can be run or inserted as HTML.

function Element({ e, selected, onSelect }: { e: WireElement; selected: boolean; onSelect?: () => void }) {
  const style = styleOf(e.style);
  const text = e.text ?? "";
  let body: ReactNode;
  switch (e.type) {
    case "heading": body = <h3 className="wf-heading" style={style}>{text || "Heading"}</h3>; break;
    case "text": body = <p className="wf-text" style={style}>{text || "Text"}</p>; break;
    case "button": body = <span className="wf-button" style={style}>{text || "Button"}</span>; break;
    case "input": body = <span className="wf-input" style={style}>{text || "Input"}</span>; break;
    case "link": body = <span className="wf-link" style={style}>{text || "Link"}</span>; break;
    case "message": body = <p className="wf-message" style={style}>{text || "Message"}</p>; break;
    case "divider": body = <hr className="wf-divider" style={style} />; break;
    case "list": body = (
      <ul className="wf-list" style={style}>{(text || "Item one\nItem two").split("\n").map((t, i) => <li key={i}>{t}</li>)}</ul>);
      break;
    case "image": body = <span className="wf-box wf-image" style={style}>{text || "Image"}</span>; break;
    default: body = (
      <span className="wf-box" style={style}>
        <span className="wf-kind">{e.type}</span>{text && <span>{text}</span>}
      </span>);
  }
  // a div, not a button: headings and lists may not sit inside a button
  return onSelect ? (
    <div role="button" tabIndex={0} className={`wf-el${selected ? " selected" : ""}`} onClick={onSelect}
      onKeyDown={(ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); onSelect(); } }}
      aria-label={`${e.type}${text ? `: ${text}` : ""}`} aria-pressed={selected}>{body}</div>
  ) : <div className="wf-el">{body}</div>;
}

export function Wireframe({ layout, device = "desktop", selected = -1, onSelect, title }: {
  layout: Layout; device?: "phone" | "desktop"; selected?: number; onSelect?: (i: number) => void; title?: string;
}) {
  return (
    <figure className={`wf-frame wf-${device}`} aria-label={title ? `Wireframe of ${title}` : "Wireframe"}>
      <div className="wf-bar" aria-hidden="true"><span /><span /><span /></div>
      <div className={`wf-page wf-align-${layout.align === "left" ? "left" : "center"}`}>
        {layout.elements.length === 0
          ? <p className="muted small">Nothing on this screen yet. Add elements on the right.</p>
          : layout.elements.map((e, i) => (
            <Element key={i} e={e} selected={i === selected} onSelect={onSelect ? () => onSelect(i) : undefined} />))}
      </div>
    </figure>
  );
}
