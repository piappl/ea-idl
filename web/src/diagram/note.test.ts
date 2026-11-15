import { expect, test } from "vitest";
import { plainNote } from "./note";

test("EA note HTML becomes the server SVG's plain lines", () => {
  const raw =
    "This is formatted note.\r\nWe have bullets:\r\n<ul>\r\n\t<li>one </li>\r\n\t<li>two</li>\r\n</ul>\r\n" +
    "Enumeration\r\n<ol>\r\n\t<li>one</li>\r\n\t<li>two</li>\r\n</ol>\r\n\r\n\r\n" +
    "Ther is <b>bold, </b><i>italic, </i><u>underline </u><b><i><u>and all of them.</u></i></b>\r\n" +
    "<b><i><u>\r\n</u></i></b>";
  expect(plainNote(raw)).toEqual([
    "This is formatted note.",
    "We have bullets:",
    "- one",
    "- two",
    "Enumeration",
    "1. one",
    "2. two",
    "Ther is bold, italic, underline and all of them.",
  ]);
});

test("entities decode and empty notes give no lines", () => {
  expect(plainNote("a &lt; b &amp;&amp; c")).toEqual(["a < b && c"]);
  expect(plainNote(null)).toEqual([]);
});

test("numeric entities beyond Unicode stay as written", () => {
  expect(plainNote("x &#65; &#1114112; &#99999999999999999999;")).toEqual([
    "x A &#1114112; &#99999999999999999999;",
  ]);
});
