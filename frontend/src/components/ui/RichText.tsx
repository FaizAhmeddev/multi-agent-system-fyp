import { Fragment, type ReactNode } from "react";

/**
 * Renders the small subset of Markdown that the AI writes in its answers: paragraphs, line breaks,
 * headings (#, ##, ###), bullet lists (-, *, •), numbered lists (1. or 1)), tables, **bold**, *italic*,
 * `code` and [links](https://...).
 *
 * Safe by construction: it builds React elements and never uses innerHTML, so text taken from a CV,
 * an email or a document cannot inject HTML or scripts. Links are kept only for http, https and
 * mailto addresses; anything else stays as plain text.
 */

const SAFE_URL = /^(https?:\/\/|mailto:)/i;
// One inline token at a time: `code`, **bold**, __bold__, *italic*, [label](url).
const INLINE = /(`[^`\n]+`)|(\*\*[^*\n]+?\*\*)|(__[^_\n]+?__)|(\*[^*\s][^*\n]*?\*)|(\[[^\]\n]+\]\([^)\s]+\))/;

function inline(text: string, key = "i"): ReactNode[] {
  const out: ReactNode[] = [];
  let rest = text;
  let n = 0;
  while (rest) {
    const m = INLINE.exec(rest);
    if (!m) {
      out.push(rest);
      break;
    }
    if (m.index > 0) out.push(rest.slice(0, m.index));
    const tok = m[0];
    const k = `${key}-${n++}`;
    if (m[1]) {
      out.push(<code key={k} className="rounded bg-surface-2 px-1 py-0.5 font-mono text-[0.85em]">{tok.slice(1, -1)}</code>);
    } else if (m[2] || m[3]) {
      out.push(<strong key={k} className="font-semibold">{inline(tok.slice(2, -2), k)}</strong>);
    } else if (m[4]) {
      out.push(<em key={k}>{inline(tok.slice(1, -1), k)}</em>);
    } else {
      const label = tok.slice(1, tok.indexOf("]("));
      const url = tok.slice(tok.indexOf("](") + 2, -1);
      out.push(
        SAFE_URL.test(url) ? (
          <a key={k} href={url} target="_blank" rel="noopener noreferrer" className="text-primary underline underline-offset-2">
            {inline(label, k)}
          </a>
        ) : (
          <Fragment key={k}>{tok}</Fragment>
        ),
      );
    }
    rest = rest.slice(m.index + tok.length);
  }
  return out;
}

type Block =
  | { kind: "p"; lines: string[] }
  | { kind: "h"; level: number; text: string }
  | { kind: "ul"; items: string[]; start: number }
  | { kind: "ol"; items: string[]; start: number }
  | { kind: "table"; head: string[]; rows: string[][] };

const BULLET = /^\s*[-*•]\s+(.*)$/;
const NUMBER = /^\s*(\d+)[.)]\s+(.*)$/;
const HEADING = /^\s{0,3}(#{1,3})\s+(.*?)\s*#*\s*$/;
const TABLE_ROW = /^\s*\|.*\|\s*$/;
const TABLE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

function cells(line: string): string[] {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}

function blocks(text: string): Block[] {
  const out: Block[] = [];
  let cur: Block | null = null;
  const flush = () => {
    if (cur) out.push(cur);
    cur = null;
  };
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    const line = raw.trimEnd();
    // A table: a header row, a --- rule, then body rows, all written with | between cells.
    if (TABLE_ROW.test(line) && i + 1 < lines.length && TABLE_RULE.test(lines[i + 1]) && lines[i + 1].includes("-")) {
      flush();
      const head = cells(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && TABLE_ROW.test(lines[i])) rows.push(cells(lines[i++]));
      i -= 1;
      out.push({ kind: "table", head, rows });
      continue;
    }
    if (!line.trim()) {
      flush();
      continue;
    }
    const h = HEADING.exec(line);
    const b = BULLET.exec(line);
    const o = NUMBER.exec(line);
    if (h) {
      flush();
      out.push({ kind: "h", level: h[1].length, text: h[2] });
    } else if (b) {
      if (cur?.kind !== "ul") {
        flush();
        cur = { kind: "ul", items: [], start: 1 };
      }
      cur.items.push(b[1]);
    } else if (o) {
      if (cur?.kind !== "ol") {
        flush();
        cur = { kind: "ol", items: [], start: Number(o[1]) || 1 };
      }
      cur.items.push(o[2]);
    } else if ((cur?.kind === "ul" || cur?.kind === "ol") && /^\s{2,}\S/.test(raw)) {
      cur.items[cur.items.length - 1] += ` ${line.trim()}`; // wrapped continuation of a list item
    } else {
      if (cur?.kind !== "p") {
        flush();
        cur = { kind: "p", lines: [] };
      }
      cur.lines.push(line);
    }
  }
  flush();
  return out;
}

export function RichText({ text, className }: { text: string; className?: string }) {
  return (
    <div className={["space-y-2 break-words text-sm", className].filter(Boolean).join(" ")} data-testid="rich-text">
      {blocks(text).map((b, i) => {
        const k = `b${i}`;
        if (b.kind === "h") {
          const size = b.level === 1 ? "text-base" : "text-sm";
          return <p key={k} role="heading" aria-level={b.level + 2} className={`${size} font-semibold`}>{inline(b.text, k)}</p>;
        }
        if (b.kind === "table") {
          return (
            <div key={k} className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-sm">
                <thead>
                  <tr>
                    {b.head.map((h, j) => (
                      <th key={j} scope="col" className="border-b border-border px-2 py-1 font-semibold">{inline(h, `${k}-h${j}`)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {b.rows.map((r, j) => (
                    <tr key={j} className="border-b border-border last:border-0">
                      {b.head.map((_, c) => <td key={c} className="px-2 py-1 align-top">{inline(r[c] ?? "", `${k}-${j}-${c}`)}</td>)}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        if (b.kind === "ul") {
          return (
            <ul key={k} className="list-disc space-y-1 pl-5">
              {b.items.map((it, j) => <li key={j}>{inline(it, `${k}-${j}`)}</li>)}
            </ul>
          );
        }
        if (b.kind === "ol") {
          return (
            <ol key={k} start={b.start} className="list-decimal space-y-1 pl-5">
              {b.items.map((it, j) => <li key={j}>{inline(it, `${k}-${j}`)}</li>)}
            </ol>
          );
        }
        return (
          <p key={k}>
            {b.lines.map((ln, j) => (
              <Fragment key={j}>
                {j > 0 && <br />}
                {inline(ln, `${k}-${j}`)}
              </Fragment>
            ))}
          </p>
        );
      })}
    </div>
  );
}
