import assert from "node:assert/strict";
import test from "node:test";
import { BUILT_IN_PALETTES, coloursOf, toTriplet } from "../web/src/theme-palettes.ts";

test("toTriplet parses hex and RGB triplets and rejects invalid colours", () => {
  assert.equal(toTriplet("#d97757"), "217 119 87");
  assert.equal(toTriplet("#fff"), "255 255 255");
  assert.equal(toTriplet("34 211 238"), "34 211 238");
  assert.equal(toTriplet("300 0 0"), null);
  assert.equal(toTriplet("rgb(1,2,3)"), null);
  assert.equal(toTriplet(42), null);
});

test("coloursOf validates known theme tokens and rejects unknown ones", () => {
  assert.deepEqual(coloursOf({ canvas: "#161412", accent: "#d97757" }), {
    canvas: "22 20 18",
    accent: "217 119 87",
  });
  assert.equal(coloursOf({ bogus: "#ffffff" }), null);
  assert.equal(coloursOf([]), null);
});

test("built-in palettes include Warm, Dusk, Forest, Ocean, Rose, Amber, and Mono", () => {
  const ids = BUILT_IN_PALETTES.map((p) => p.id);
  for (const expected of ["warm", "dusk", "forest", "ocean", "rose", "amber", "mono"]) {
    assert.ok(ids.includes(expected), `missing built-in palette: ${expected}`);
  }
  for (const p of BUILT_IN_PALETTES) {
    assert.ok(p.dark?.canvas && p.dark?.accent, `${p.id} dark palette incomplete`);
    assert.ok(p.light?.canvas && p.light?.accent, `${p.id} light palette incomplete`);
  }
});
