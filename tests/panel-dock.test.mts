import assert from "node:assert/strict";
import test from "node:test";
import {
  dockedSize,
  dropTarget,
  fitFrame,
  fitSides,
  groupPanels,
  readFrames,
  readPlaceSizes,
  readPlaces,
  spreadFrames,
} from "../web/src/panel-dock.ts";

test("dockedSize clamps panels while preserving chat space", () => {
  assert.deepEqual(dockedSize({ width: 900, height: 600 }, { w: 1000, h: 700 }), {
    width: 680,
    height: 440,
  });
  assert.deepEqual(dockedSize({ width: 100, height: 50 }, { w: 1000, h: 700 }), {
    width: 300,
    height: 160,
  });
});

test("fitSides balances left and right docks around chat width", () => {
  const ample = fitSides(360, 400, 1400, "right");
  assert.deepEqual(ample, { left: 360, right: 400 });

  // Tight viewport: lead side keeps more width while giving the other side minimum room.
  const tight = fitSides(500, 500, 1000, "right");
  assert.ok(tight.left + tight.right <= 1000 - 320 - 8);
  assert.ok(tight.right >= tight.left);
});

test("fitFrame & spreadFrames keep floating windows visible and non-overlapping", () => {
  const area = { w: 1000, h: 700 };
  const f1 = fitFrame(null, area);
  assert.ok(f1.x >= 0 && f1.y >= 0 && f1.x + f1.w <= area.w && f1.y + f1.h <= area.h);

  const spread = spreadFrames([f1, { ...f1 }], area);
  assert.equal(spread.length, 2);
  assert.ok(Math.abs(spread[0].x - spread[1].x) >= 1 || Math.abs(spread[0].y - spread[1].y) >= 1);
});

test("dropTarget maps edges to docks and center to float", () => {
  const area = { w: 1000, h: 700 };
  assert.equal(dropTarget({ x: 20, y: 300 }, area), "left");
  assert.equal(dropTarget({ x: 960, y: 300 }, area), "right");
  assert.equal(dropTarget({ x: 500, y: 660 }, area), "bottom");
  assert.equal(dropTarget({ x: 500, y: 300 }, area), "float");
});

test("storage readers ignore invalid entries and groupPanels orders docks cleanly", () => {
  assert.deepEqual(readPlaces('{"files":"left","git":"bogus","terminal":"bottom"}'), {
    files: "left",
    terminal: "bottom",
  });
  assert.deepEqual(readPlaceSizes('{"left":420,"bottom":50,"lead":"left"}'), {
    left: 420,
    lead: "left",
  });
  assert.deepEqual(readFrames('{"kanban":{"x":10,"y":20,"w":400,"h":300},"bad":{"x":1}}'), {
    kanban: { x: 10, y: 20, w: 400, h: 300 },
  });
  const grouped = groupPanels(["files", "git", "terminal"] as const, (k) =>
    k === "files" ? "left" : k === "terminal" ? "bottom" : "right",
  );
  assert.deepEqual(grouped, [
    { place: "left", kinds: ["files"] },
    { place: "right", kinds: ["git"] },
    { place: "bottom", kinds: ["terminal"] },
  ]);
});
