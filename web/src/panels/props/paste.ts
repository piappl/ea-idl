/** One spreadsheet row pasted into the attribute grid (name⇥type⇥mult⇥notes). */
export type PastedRow = { name: string; type: string; mult: string; notes: string };

/** A paste that adds rows (it has a tab or a line break); anything else is ordinary text for the cell. */
export const isRowPaste = (text: string) => /[\t\r\n]/.test(text);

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
