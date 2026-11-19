import test from "node:test";
import assert from "node:assert/strict";
import { safeNextPath } from "../src/lib/auth.ts";

test("safeNextPath keeps same-site paths, including query strings", () => {
  assert.equal(safeNextPath("/library"), "/library");
  assert.equal(safeNextPath("/editor/abc-123?tab=ai"), "/editor/abc-123?tab=ai");
});

test("safeNextPath rejects anything that could leave the site", () => {
  for (const evil of [
    "https://evil.example/phish",
    "//evil.example",
    "/\\evil.example",
    "javascript:alert(1)",
    "evil.example",
  ]) {
    assert.equal(safeNextPath(evil), "/", evil);
  }
});

test("safeNextPath falls back to home when empty or pointing back at /login", () => {
  assert.equal(safeNextPath(null), "/");
  assert.equal(safeNextPath(undefined), "/");
  assert.equal(safeNextPath(""), "/");
  assert.equal(safeNextPath("/login?next=/library"), "/");
});
