/**
 * Point Chromium at the fonts the pinned package unpacked.
 *
 * The package's own configuration names /tmp/fonts, but it unpacks under TMPDIR.
 * With a private TMPDIR on a host without system fonts, Chromium finds none and
 * either draws nothing or aborts. Call after chromium.executablePath().
 */
import assert from "node:assert/strict";
import { existsSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

export function useBundledFonts() {
  const fonts = join(tmpdir(), "fonts");
  assert.ok(existsSync(fonts), "Pinned Chromium fonts were not unpacked");
  const file = join(tmpdir(), "bundled-fonts.conf");
  writeFileSync(file, `<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig>` +
    `<dir>${fonts}</dir><cachedir>${join(tmpdir(), "fonts-cache")}</cachedir></fontconfig>`);
  process.env.FONTCONFIG_FILE = file;
}
