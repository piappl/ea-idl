import { describe, expect, it } from "vitest";
import { toMarkers } from "./markers";

const err = (line: number, col: number, end_line: number, end_col: number) => ({
  line,
  col,
  end_line,
  end_col,
  message: "bad",
});

describe("toMarkers", () => {
  it("passes the server's positions through: 1-based lines and UTF-16 columns, exclusive end", () => {
    expect(toMarkers([err(3, 5, 3, 9), err(2, 1, 4, 2)], 8)).toEqual([
      {
        severity: 8,
        message: "bad",
        startLineNumber: 3,
        startColumn: 5,
        endLineNumber: 3,
        endColumn: 9,
      },
      {
        severity: 8,
        message: "bad",
        startLineNumber: 2,
        startColumn: 1,
        endLineNumber: 4,
        endColumn: 2,
      },
    ]);
  });

  it("widens an empty span to one character so it shows", () => {
    expect(toMarkers([err(7, 4, 7, 4)], 4)[0]).toMatchObject({
      startLineNumber: 7,
      startColumn: 4,
      endLineNumber: 7,
      endColumn: 5,
    });
  });
});
