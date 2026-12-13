#!/usr/bin/env node
// Builds the page published as a claude.ai Artifact from src/page.html, so the two never drift apart.
// The Artifact tool wraps the file in its own document skeleton and the frame has its own CSP, so this drops the
// document tags and the local server's nonce.
import { readFileSync, writeFileSync } from "node:fs";

export function buildArtifact(source) {
  const replaceOnce = (text, pattern, replacement) => {
    if (text.match(pattern)?.length !== 1) throw new Error(`expected exactly one match for ${pattern}`);
    return text.replace(pattern, replacement);
  };
  let html = source;
  html = replaceOnce(html, /<!doctype html>\n<html lang="zh-Hant">\n<head>\n<meta charset="utf-8">\n<meta name="viewport"[^>]*>\n<meta name="color-scheme"[^>]*>\n/, "");
  html = replaceOnce(html, /<link rel="icon" href="data:,">\n/, "");
  html = replaceOnce(html, /<\/head>\n<body>\n/, "");
  html = replaceOnce(html, /<\/body>\n<\/html>\n$/, "");
  html = replaceOnce(html, /<script nonce="__CSP_NONCE__">/, "<script>");
  return html;
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const root = new URL("../", import.meta.url);
  const html = buildArtifact(readFileSync(new URL("src/page.html", root), "utf8"));
  writeFileSync(new URL("artifact/board.html", root), html);
  console.log(`artifact/board.html ${Buffer.byteLength(html)} bytes`);
}
