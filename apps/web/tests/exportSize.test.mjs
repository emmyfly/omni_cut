import test from "node:test";
import assert from "node:assert/strict";
import { parseSizeMb, SIZE_PRESETS_MB, MAX_SIZE_MB } from "../src/lib/exportSize.ts";

test("parseSizeMb accepts plain and decimal sizes in MB", () => {
  assert.equal(parseSizeMb("8"), 8);
  assert.equal(parseSizeMb(" 12.5 "), 12.5);
  assert.equal(parseSizeMb("0.5"), 0.5);
});

test("parseSizeMb refuses anything that is not a usable positive size", () => {
  for (const bad of ["", "  ", "abc", "-3", "0", "8mb", "1e400", "NaN", "Infinity"]) {
    assert.equal(parseSizeMb(bad), null, `should refuse ${JSON.stringify(bad)}`);
  }
  assert.equal(parseSizeMb(String(MAX_SIZE_MB + 1)), null); // the API refuses above this too
  assert.equal(parseSizeMb(String(MAX_SIZE_MB)), MAX_SIZE_MB);
});

test("presets are valid sizes", () => {
  for (const mb of SIZE_PRESETS_MB) assert.equal(parseSizeMb(String(mb)), mb);
});
