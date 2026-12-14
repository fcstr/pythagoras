import { test } from "node:test";
import assert from "node:assert/strict";
import {
  ELSEWHERE,
  HOME,
  agentKey,
  folderFrom,
  groupByFolder,
  moveFolder,
  projectKey,
  readFolderOrder,
  readFolderSort,
  readOpenFolders,
  sortFolders,
  type Places,
} from "../web/src/session-folders.ts";
import { bytesLabel, slugify } from "../web/src/projects.ts";

const places: Places = {
  home: "/data/agent-home",
  projects: [
    { name: "alpha", path: "/workspaces/alpha" },
    { name: "beta", path: "/workspaces/beta" },
  ],
};

test("groupByFolder groups home, projects, subfolders, and elsewhere", () => {
  const sessions = [
    { id: "1", workspace: "/data/agent-home", updated_at: "2026-12-10 10:00:00" },
    { id: "2", workspace: "/workspaces/alpha", updated_at: "2026-12-12 10:00:00" },
    { id: "3", workspace: "/workspaces/alpha/sub/dir", updated_at: "2026-12-13 10:00:00" },
    { id: "4", workspace: "/workspaces", updated_at: "2026-12-11 10:00:00" },
  ];
  const grouped = groupByFolder(sessions, places);
  assert.deepEqual(
    grouped.map((f) => [f.key, f.sessions.map((s) => s.id)]),
    [
      [HOME, ["1"]],
      [projectKey("alpha"), ["2", "3"]],
      [projectKey("beta"), []],
      [ELSEWHERE, ["4"]],
    ],
  );
  assert.equal(folderFrom(grouped, projectKey("alpha"))?.name, "alpha");
  assert.equal(folderFrom(grouped, "project:missing"), null);
});

test("groupByFolder omits Elsewhere when empty", () => {
  const grouped = groupByFolder(
    [{ id: "1", workspace: "/data/agent-home", updated_at: "2026-12-10 10:00:00" }],
    places,
  );
  assert.deepEqual(
    grouped.map((f) => f.key),
    [HOME, projectKey("alpha"), projectKey("beta")],
  );
});

test("sortFolders supports recent, name, and manual ordering + moveFolder preserves hidden keys", () => {
  const sessions = [
    { id: "1", workspace: "/data/agent-home", updated_at: "2026-12-10 10:00:00" },
    { id: "2", workspace: "/workspaces/beta", updated_at: "2026-12-14 10:00:00" },
    { id: "3", workspace: "/workspaces/alpha", updated_at: "2026-12-12 10:00:00" },
  ];
  const grouped = groupByFolder(sessions, places);
  assert.deepEqual(
    sortFolders(grouped, "recent").map((f) => f.key),
    [projectKey("beta"), projectKey("alpha"), HOME],
  );
  assert.deepEqual(
    sortFolders(grouped, "name").map((f) => f.key),
    [HOME, projectKey("alpha"), projectKey("beta")],
  );

  const moved = moveFolder(
    [HOME, projectKey("alpha"), projectKey("beta")],
    projectKey("beta"),
    0,
    [HOME, ELSEWHERE, projectKey("alpha"), projectKey("beta")],
  );
  assert.deepEqual(moved, [projectKey("beta"), ELSEWHERE, HOME, projectKey("alpha")]);
  assert.deepEqual(
    sortFolders(grouped, "manual", moved).map((f) => f.key),
    [projectKey("beta"), HOME, projectKey("alpha")],
  );
});

test("storage readers and project helpers handle edge cases", () => {
  assert.deepEqual(readFolderOrder('["home","home",123,"project:a"]'), ["home", "project:a"]);
  assert.deepEqual(readFolderOrder("not-json"), []);
  assert.equal(readFolderSort("manual"), "manual");
  assert.equal(readFolderSort("bogus"), "recent");
  assert.deepEqual(readOpenFolders('{"home":true,"bad":"yes"}'), { home: true });
  assert.equal(slugify("  Cool  Project! "), "cool-project");
  assert.equal(bytesLabel(512), "512 B");
  assert.equal(bytesLabel(2048), "2.0 KB");
});

test("groupByFolder separates multiple agents into their own Home folders", () => {
  const multiPlaces: Places = {
    home: "/data/agent-home",
    agents: [
      { id: "home", name: "Home", home: "/data/agent-home", first: true },
      { id: "architect", name: "Architect", home: "/data/agents/architect", first: false },
    ],
    projects: [{ name: "alpha", path: "/workspaces/alpha" }],
  };
  const sessions = [
    { id: "1", workspace: "/data/agent-home", updated_at: "2026-12-10 10:00:00" },
    { id: "2", workspace: "/data/agents/architect", updated_at: "2026-12-12 10:00:00" },
    { id: "3", workspace: "/workspaces/alpha", updated_at: "2026-12-11 10:00:00" },
  ];
  const grouped = groupByFolder(sessions, multiPlaces);
  assert.deepEqual(
    grouped.map((f) => [f.key, f.name, f.sessions.map((s) => s.id)]),
    [
      [HOME, "Home", ["1"]],
      [agentKey("architect"), "Architect", ["2"]],
      [projectKey("alpha"), "alpha", ["3"]],
    ],
  );
});
