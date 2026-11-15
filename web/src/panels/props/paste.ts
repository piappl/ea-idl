import { messageOf, parseMultiplicity, resolveType, type TypeOption } from "../fields";

/** One spreadsheet row pasted into the attribute grid (name⇥type⇥mult⇥notes). */
export type PastedRow = { name: string; type: string; mult: string; notes: string };

/** eaedit needs a name: a new row, or a pasted one without a name, gets this one. */
export const UNNAMED = "(unnamed)";

/**
 * A paste that adds rows (it has a tab or a line break); anything else is ordinary text for the cell. One copied
 * spreadsheet cell ends in a line break: that is still text for the cell.
 */
export const isRowPaste = (text: string) => /[\t\r\n]/.test(text.replace(/\r?\n$/, ""));

/** One row per non-blank line, cells split on tabs; missing cells are empty, columns after the fourth ignored. */
export function parseRows(text: string): PastedRow[] {
  return text
    .split(/\r?\n/)
    .filter((line) => line.trim() !== "")
    .map((line) => {
      const [name = "", type = "", mult = "", notes = ""] = line.split("\t");
      return { name, type, mult, notes };
    });
}

/**
 * The add_attribute arguments for pasted rows (literals take the name and notes only); a multiplicity that does
 * not parse refuses the whole paste before anything is added.
 */
export function pastedArgs(
  text: string,
  el: string,
  literals: boolean,
  types: TypeOption[],
  ownerPackage?: string,
): Record<string, unknown>[] {
  return parseRows(text).map((r, i) => {
    const args: Record<string, unknown> = { el, name: r.name.trim() || UNNAMED };
    if (r.notes.trim()) args.notes = r.notes;
    if (literals) return args;
    if (r.type.trim()) args.type = resolveType(r.type, types, ownerPackage);
    if (r.mult.trim()) {
      const m = parseMultiplicity(r.mult);
      if ("error" in m) throw new Error(`row ${i + 1}: ${m.error}`);
      Object.assign(args, m);
    }
    return args;
  });
}

/** Run the adds in order; a failure part way says how many went in. */
export async function addAll(
  all: Record<string, unknown>[],
  add: (args: Record<string, unknown>) => Promise<unknown>,
): Promise<void> {
  for (const [k, args] of all.entries()) {
    try {
      await add(args);
    } catch (e) {
      throw new Error(`added ${k} of ${all.length} rows: ${messageOf(e)}`);
    }
  }
}
