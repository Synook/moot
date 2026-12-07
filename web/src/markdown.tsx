// Minimal safe Markdown renderer for admin-authored player text (such as MOTD).
// Supports paragraphs with preserved line breaks, emphasis, inline code, and
// http/https links opened in new tabs; renders exclusively as React nodes with
// no raw HTML injection.

import type { ReactNode } from "react";

// Characters that can be backslash-escaped in Markdown.
const ESCAPABLE = "\\\\`*_{}\\[\\]()<>#+\\-.!|";

/** Inline Markdown token patterns in match precedence order. */
const INLINE = new RegExp(
  [
    `\\\\([${ESCAPABLE}])`, // 1: escaped character
    "`([^`\\n]+)`", // 2: inline code
    "\\*\\*(?=\\S)([\\s\\S]*?\\S)\\*\\*(?!\\*)", // 3: strong (**...**)
    "__(?=\\S)([\\s\\S]*?\\S)__", // 4: strong (__...__)
    "\\*(?=\\S)([\\s\\S]*?\\S)\\*", // 5: emphasis (*...*)
    "(?<![A-Za-z0-9])_(?=\\S)([\\s\\S]*?\\S)_(?![A-Za-z0-9])", // 6: emphasis (_..._, not mid-word)
    "\\[([^\\]\\n]+)\\]\\(\\s*((?:[^()\\s]|\\([^()\\s]*\\))+)\\s*\\)", // 7, 8: [label](url)
    "<(https?://[^>\\s]+)>", // 9: <url> autolink
  ].join("|"),
  "g",
);

/** Returns a normalized URL string if `href` uses http or https, otherwise null. */
export function webAddress(href: string): string | null {
  try {
    const url = new URL(href);
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}

function link(href: string, children: ReactNode, key: string): ReactNode {
  const address = webAddress(href);
  if (!address) return <span key={key}>{children}</span>;
  return (
    <a key={key} href={address} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}

/** Parses and renders inline Markdown formatting within a single line. */
function inline(text: string, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  let at = 0;
  let n = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > at) out.push(text.slice(at, m.index));
    const k = `${key}.${n++}`;
    if (m[1] !== undefined) out.push(m[1]);
    else if (m[2] !== undefined) out.push(<code key={k}>{m[2]}</code>);
    else if (m[3] !== undefined || m[4] !== undefined) out.push(<strong key={k}>{inline(m[3] ?? m[4], k)}</strong>);
    else if (m[5] !== undefined || m[6] !== undefined) out.push(<em key={k}>{inline(m[5] ?? m[6], k)}</em>);
    else if (m[7] !== undefined) out.push(link(m[8], inline(m[7], k), k));
    else if (m[9] !== undefined) out.push(link(m[9], m[9], k));
    at = m.index + m[0].length;
  }
  if (at < text.length) out.push(text.slice(at));
  return out;
}

/** Renders limited Markdown text into paragraph React elements. */
export function renderMarkdown(text: string): ReactNode[] {
  const paragraphs = text
    .replace(/\r\n?/g, "\n")
    .split(/\n[ \t]*\n/)
    .map((p) => p.replace(/^\n+|\s+$/g, ""))
    .filter((p) => p.trim() !== "");
  return paragraphs.map((p, i) => (
    <p key={i}>
      {p.split("\n").flatMap((line, j) => {
        const marked = inline(line, `${i}.${j}`);
        return j === 0 ? marked : [<br key={`${i}.${j}`} />, ...marked];
      })}
    </p>
  ));
}
