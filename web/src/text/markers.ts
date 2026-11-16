import type { TextError } from "../api/edit";

/** A Monaco marker (`editor.IMarkerData`), kept free of Monaco so it is testable without it. */
export type Marker = {
  severity: number;
  message: string;
  startLineNumber: number;
  startColumn: number;
  endLineNumber: number;
  endColumn: number;
};

/**
 * Markers for the server's errors or warnings: its positions are Monaco's own (1-based lines, 1-based UTF-16
 * columns, exclusive end), passed through; an empty span is widened to one character so it still shows.
 */
export function toMarkers(errors: TextError[], severity: number): Marker[] {
  return errors.map((e) => ({
    severity,
    message: e.message,
    startLineNumber: e.line,
    startColumn: e.col,
    endLineNumber: e.end_line,
    endColumn: e.end_line === e.line && e.end_col <= e.col ? e.col + 1 : e.end_col,
  }));
}
