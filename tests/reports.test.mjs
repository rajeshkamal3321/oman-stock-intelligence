import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const html = fs.readFileSync(new URL("../index.html", import.meta.url), "utf-8");

test("every report linked on the landing page is a PDF in reports/ and opens in a new tab", () => {
  const links = [...html.matchAll(/<a [^>]*href="\.\/reports\/([^"]+)"[^>]*>/g)];
  assert.ok(links.length > 0);
  for (const [tag, file] of links) {
    assert.equal(fs.readFileSync(new URL(`../reports/${file}`, import.meta.url)).subarray(0, 5).toString(), "%PDF-");
    assert.match(tag, /target="_blank"/);
  }
});
