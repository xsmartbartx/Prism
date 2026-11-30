import type { ReactNode } from "react";

/**
 * A dashboard text tile: the small Markdown subset of presentation/render/notes.py, built as
 * React elements (never HTML), so nothing in the text can become markup or script.
 * # / ## / ### headings, paragraphs (a newline is a line break), "- " / "* " and "1. " lists,
 * **bold**, *italic* / _italic_, `code`, and [links](https://…) to http(s) and mailto only.
 */
const INLINE = /(\*\*[^*\n]+\*\*|\*[^*\s][^*\n]*\*|_[^_\s][^_\n]*_|`[^`\n]+`|\[[^\]\n]+\]\([^)\s]+\))/;
const LINK = /^\[([^\]\n]+)\]\(([^)\s]+)\)$/;
const SAFE_URL = /^(https?:\/\/|mailto:)/i;
const HEADING = /^(#{1,3})\s+(.*)$/;
const BULLET = /^\s*[-*]\s+(.*)$/;
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;

function inline(text: string): ReactNode[] {
  return text.split(INLINE).filter(Boolean).map((part, i) => {
    if (!new RegExp(`^${INLINE.source}$`).test(part)) return part;
    if (part.startsWith("**")) return <strong key={i}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`")) return <code key={i}>{part.slice(1, -1)}</code>;
    if (part.startsWith("[")) {
      const m = LINK.exec(part);
      if (!m) return part;
      return SAFE_URL.test(m[2]) ? <a key={i} href={m[2]} target="_blank" rel="noopener noreferrer">{m[1]}</a> : m[1];
    }
    return <em key={i}>{part.slice(1, -1)}</em>;
  });
}

export function Note({ text }: Readonly<{ text: string }>) {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    const heading = HEADING.exec(line);
    if (heading) {
      const content = inline(heading[2].trim());
      const level = heading[1].length;
      blocks.push(level === 1 ? <h2 key={i}>{content}</h2> : level === 2 ? <h3 key={i}>{content}</h3> : <h4 key={i}>{content}</h4>);
      i++;
      continue;
    }
    const list = BULLET.test(line) ? BULLET : NUMBERED.test(line) ? NUMBERED : null;
    if (list) {
      const start = i;
      const items: ReactNode[] = [];
      for (let m = list.exec(lines[i]); i < lines.length && m; m = i < lines.length ? list.exec(lines[i]) : null) {
        items.push(<li key={i}>{inline(m[1].trim())}</li>);
        i++;
      }
      blocks.push(list === BULLET ? <ul key={start}>{items}</ul> : <ol key={start}>{items}</ol>);
      continue;
    }
    const start = i;
    const para: ReactNode[] = [];
    while (i < lines.length && lines[i].trim() && !HEADING.test(lines[i]) && !BULLET.test(lines[i]) && !NUMBERED.test(lines[i])) {
      if (para.length) para.push(<br key={`br${i}`} />);
      para.push(...inline(lines[i].trim()));
      i++;
    }
    blocks.push(<p key={start}>{para}</p>);
  }
  return <div className="note-tile">{blocks}</div>;
}
