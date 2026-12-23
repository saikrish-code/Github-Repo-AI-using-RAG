import { ReactNode } from "react";

export type Citation = {
  path: string;
  start_line: number;
  end_line: number;
  symbol?: string | null;
};

export function lineRange(c: Citation) {
  return c.start_line === c.end_line ? `${c.start_line}` : `${c.start_line}–${c.end_line}`;
}

/** Link to the cited lines on GitHub. Markdown needs ?plain=1, otherwise GitHub ignores line anchors. */
export function sourceUrl(repoUrl: string, branch: string, c: Citation) {
  const encode = (s: string) => s.split("/").map(encodeURIComponent).join("/");
  const plain = /\.(md|markdown)$/i.test(c.path) ? "?plain=1" : "";
  const base = repoUrl.replace(/\/$/, "").replace(/\.git$/, "");
  return `${base}/blob/${encode(branch)}/${encode(c.path)}${plain}#L${c.start_line}-L${c.end_line}`;
}

/** Matches [2], and the [2:10-31] form some models write to narrow a citation. */
const REF = /^\[(\d+)(?::\s*L?(\d+)(?:[-–]L?(\d+))?)?\]$/;

type LinkFor = (n: number, from?: number, to?: number) => { href: string; label: string } | undefined;

function inline(text: string, linkFor: LinkFor): ReactNode[] {
  return text.split(/(`[^`]+`|\*\*.+?\*\*|\[\d+(?::\s*L?\d+(?:[-–]L?\d+)?)?\])/g).map((part, i) => {
    if (/^`[^`]+`$/.test(part)) return <code key={i}>{part.slice(1, -1)}</code>;
    if (/^\*\*.+\*\*$/.test(part)) return <strong key={i}>{inline(part.slice(2, -2), linkFor)}</strong>;
    const ref = part.match(REF);
    const link = ref && linkFor(Number(ref[1]), ref[2] ? Number(ref[2]) : undefined, ref[3] ? Number(ref[3]) : undefined);
    if (link) {
      return (
        <a key={i} className="ref" href={link.href} target="_blank" rel="noreferrer" title={link.label}>
          {part}
        </a>
      );
    }
    return part;
  });
}

const LIST = /^(\s*)([-*]|\d+[.)])\s+(.*)$/;
const cells = (row: string) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

/** Renders the markdown subset the model uses. Tolerates half-written blocks while an answer streams. */
export function Answer({ content, linkFor }: { content: string; linkFor: LinkFor }) {
  // "[1, 3]" becomes "[1][3]" so each number gets its own link.
  const lines = content
    .replace(/\[\d+(?:,\s*\d+)+\]/g, (m) => m.replace(/,\s*/g, "]["))
    .split("\n");
  const out: ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const key = i;

    if (!line.trim()) {
      i++;
    } else if (/^\s*```/.test(line)) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) body.push(lines[i++]);
      i++;
      out.push(<pre key={key} tabIndex={0}><code>{body.join("\n")}</code></pre>);
    } else if (/^#{1,6} /.test(line)) {
      out.push(<h3 key={key}>{inline(line.replace(/^#+ /, ""), linkFor)}</h3>);
      i++;
    } else if (/^\s*(-{3,}|\*{3,})\s*$/.test(line)) {
      out.push(<hr key={key} />);
      i++;
    } else if (/^\s*\|/.test(line) && /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1] ?? "") && lines[i + 1].includes("-")) {
      const head = cells(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(cells(lines[i++]));
      out.push(
        <div key={key} className="table-wrap">
          <table>
            <thead><tr>{head.map((c, n) => <th key={n}>{inline(c, linkFor)}</th>)}</tr></thead>
            <tbody>
              {rows.map((r, n) => <tr key={n}>{r.map((c, m) => <td key={m}>{inline(c, linkFor)}</td>)}</tr>)}
            </tbody>
          </table>
        </div>
      );
    } else if (LIST.test(line)) {
      const items: { depth: number; marker: string; text: string }[] = [];
      while (i < lines.length) {
        const m = lines[i].match(LIST);
        if (m) {
          items.push({ depth: Math.min(3, Math.floor(m[1].length / 2)), marker: /\d/.test(m[2]) ? m[2] : "–", text: m[3] });
        } else if (/^\s+\S/.test(lines[i]) && !/^\s*```/.test(lines[i])) {
          items[items.length - 1].text += ` ${lines[i].trim()}`;
        } else break;
        i++;
      }
      out.push(
        <ul key={key}>
          {items.map((it, n) => (
            <li key={n} style={{ marginLeft: it.depth * 24 }}>
              <span className="marker" aria-hidden={it.marker === "–"}>{it.marker}</span>
              <span>{inline(it.text, linkFor)}</span>
            </li>
          ))}
        </ul>
      );
    } else if (/^\s*>/.test(line)) {
      const quote: string[] = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) quote.push(lines[i++].replace(/^\s*>\s?/, ""));
      out.push(<blockquote key={key}>{inline(quote.join(" "), linkFor)}</blockquote>);
    } else {
      const para = [line];
      i++;
      while (i < lines.length && lines[i].trim() && !/^\s*(```|#{1,6} |>|\|)/.test(lines[i]) && !LIST.test(lines[i])) para.push(lines[i++]);
      out.push(<p key={key}>{inline(para.join(" "), linkFor)}</p>);
    }
  }
  return <div className="answer">{out}</div>;
}
