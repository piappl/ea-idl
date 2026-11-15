const ENTITIES: Record<string, string> = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  nbsp: " ",
};

/** A numeric entity's character; the entity text itself when it names no code point. */
const codePoint = (m: string, n: number) => (n <= 0x10ffff ? String.fromCodePoint(n) : m);

const decode = (s: string) =>
  s.replace(/&(#\d+|[a-z]+);/gi, (m, e: string) =>
    e.startsWith("#") ? codePoint(m, Number(e.slice(1))) : (ENTITIES[e.toLowerCase()] ?? m),
  );

/**
 * EA note text (its HTML subset: b/i/u, ul/ol/li, br) as plain lines, the way the server SVG
 * writes them: list items prefixed `- ` or `1. `, inline formatting dropped, blank lines skipped.
 */
export function plainNote(raw: string | null | undefined): string[] {
  if (!raw) return [];
  const lines: string[] = [];
  const lists: { ordered: boolean; n: number }[] = [];
  let cur = "";
  const flush = () => {
    const t = decode(cur.replace(/\s+/g, " ").trim());
    if (t) lines.push(t);
    cur = "";
  };
  for (const part of raw.split(/(<\/?[a-z][a-z0-9]*[^>]*>)/i)) {
    const tag = /^<(\/?)([a-z][a-z0-9]*)/i.exec(part);
    if (!tag) {
      part.split(/\r?\n/).forEach((s, i) => {
        if (i > 0) flush();
        cur += s;
      });
      continue;
    }
    const closing = tag[1] === "/";
    const name = tag[2].toLowerCase();
    if (name === "ul" || name === "ol") {
      flush();
      if (closing) lists.pop();
      else lists.push({ ordered: name === "ol", n: 0 });
    } else if (name === "li" && !closing) {
      flush();
      const list = lists.at(-1);
      cur = list?.ordered ? `${++list.n}. ` : "- ";
    } else if (name === "li" || name === "br" || name === "p") {
      flush();
    }
  }
  flush();
  return lines;
}
