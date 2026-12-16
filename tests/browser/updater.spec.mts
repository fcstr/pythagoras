import { expect, test } from "@playwright/test";

test("updates panel checks tags, saves policy, recovers from error, and reloads after restart", async ({ page }) => {
  const failures: string[] = [];
  page.on("pageerror", (e) => failures.push(e.message));

  let status: any = {
    state: "idle",
    mode: "git",
    currentVersion: "v0.1.0",
    latestVersion: "v0.1.0",
    updateAvailable: false,
    availableTags: ["v0.1.0"],
    runnerConnected: true,
    liveUpdateSafe: true,
    activeSessions: 1,
    lastCheckedAt: "2026-12-13T10:00:00Z",
    lastError: null,
    progress: [],
    config: {
      enabled: true,
      autoApply: false,
      intervalMinutes: 360,
      includePrerelease: false,
      repo: "fcstr/pythagoras",
    },
  };

  let applyCount = 0;
  let statusPollsDuringApply = 0;

  await page.route("**/api/auth/status", (r) => r.fulfill({ json: { authRequired: false, authed: true } }));
  await page.route("**/api/sessions", (r) => r.fulfill({ json: { sessions: [], executor: "host" } }));
  await page.route("**/api/workspaces", (r) => r.fulfill({ json: { workspaces: [] } }));
  await page.route("**/api/projects*", (r) =>
    r.fulfill({ json: { root: "/workspaces", home: "/data/agent-home", agents: [], projects: [] } }),
  );
  await page.route("**/api/agents", (r) => r.fulfill({ json: { agents: [] } }));
  await page.route("**/api/subagents/config", (r) =>
    r.fulfill({
      json: {
        config: { enabled: true, mode: "background", maxParallel: 3, keepChats: true, model: "auto" },
        pool: { running: 0, queued: 0, maxParallel: 3 },
      },
    }),
  );
  await page.route("**/api/sessions/*/subagents", (r) =>
    r.fulfill({
      json: {
        subagents: [],
        pool: { running: 0, queued: 0, maxParallel: 3 },
        config: { enabled: true, mode: "background", maxParallel: 3, keepChats: true, model: "auto" },
      },
    }),
  );
  await page.route("**/api/modes", (r) => r.fulfill({ json: { modes: [], tools: [] } }));
  await page.route("**/api/sessions/*/tools", (r) =>
    r.fulfill({ json: { mode: "standard", modeName: "Standard", excluded: [], toolsOff: [], toolsOn: [], tools: [] } }),
  );
  await page.route("**/api/sessions/*/user-questions", (r) => r.fulfill({ json: { questions: [] } }));
  await page.route("**/api/browser", (r) => r.fulfill({ json: { running: false, sessions: [], routines: [] } }));
  await page.route("**/api/extensions", (r) => r.fulfill({ json: { extensions: [], settingsPath: "/tmp/settings.json" } }));

  await page.route("**/api/updater/status", (r) => {
    if (applyCount === 1 && status.state === "updating") {
      statusPollsDuringApply += 1;
      status = { ...status, state: "error", lastError: "Working tree has uncommitted changes" };
    } else if (applyCount === 2 && (status.state === "updating" || status.state === "restarting")) {
      statusPollsDuringApply += 1;
      if (statusPollsDuringApply === 1) {
        status = { ...status, state: "restarting", progress: ["[1] Checking out v0.1.1..."] };
      } else if (statusPollsDuringApply === 2) {
        return r.abort("connectionreset");
      } else {
        status = {
          ...status,
          state: "idle",
          currentVersion: "v0.1.1",
          latestVersion: "v0.1.1",
          updateAvailable: false,
          progress: [],
        };
      }
    }
    return r.fulfill({ json: status });
  });

  await page.route("**/api/updater/check", (r) => {
    status = {
      ...status,
      latestVersion: "v0.1.1",
      updateAvailable: true,
      availableTags: ["v0.1.1", "v0.1.0"],
    };
    return r.fulfill({ json: status });
  });

  const savedPatches: any[] = [];
  await page.route("**/api/updater/config", async (r) => {
    const patch = r.request().postDataJSON();
    savedPatches.push(patch);
    status = { ...status, config: { ...status.config, ...patch } };
    return r.fulfill({ json: { ok: true, config: status.config, status } });
  });

  await page.route("**/api/updater/apply", (r) => {
    applyCount += 1;
    statusPollsDuringApply = 0;
    status = {
      ...status,
      state: "updating",
      lastError: null,
      progress: ["[1] Starting git update to v0.1.1"],
    };
    return r.fulfill({ json: status });
  });

  await page.goto("/settings/updates");
  await expect(page.getByText("v0.1.0")).toBeVisible();
  await expect(page.getByText("Live updates enabled")).toBeVisible();
  await expect(page.getByText("Up to date")).toBeVisible();

  await page.getByRole("button", { name: "Check now" }).click();
  await expect(page.getByText("v0.1.1 available")).toBeVisible();
  await expect(page.getByRole("button", { name: "Update to v0.1.1" })).toBeVisible();

  const autoApply = page.getByLabel("Auto-apply updates");
  await autoApply.click();
  await expect(autoApply).toBeChecked();
  await expect.poll(() => savedPatches.at(-1)?.autoApply).toBe(true);

  // Error path: reconnecting must clear when state moves to "error".
  await page.getByRole("button", { name: "Update to v0.1.1" }).click();
  await expect(page.getByText("Working tree has uncommitted changes")).toBeVisible({ timeout: 5000 });
  await expect(page.getByRole("button", { name: "Check now" })).toBeEnabled();

  // Success path: updating -> restarting -> transient disconnect -> idle -> page reload.
  const reloaded = page.waitForEvent("load");
  await page.getByRole("button", { name: "Update to v0.1.1" }).click();
  await reloaded;
  await expect(page.getByText("v0.1.1", { exact: true }).first()).toBeVisible();
  await expect(page.getByRole("status").getByText("Updated to v0.1.1")).toBeVisible();
  await expect(page.getByText("Up to date")).toBeVisible();
  expect(failures).toEqual([]);
});

test("shows available-update toast with one-click Update outside Settings → Updates", async ({ page }) => {
  let appliedTag: string | null = null;
  let status: any = {
    state: "idle",
    mode: "git",
    currentVersion: "v0.1.9",
    latestVersion: "v0.1.10",
    updateAvailable: true,
    availableTags: ["v0.1.10", "v0.1.9"],
    runnerConnected: true,
    runnerVersion: "v0.1.9",
    runnerOutdated: false,
    liveUpdateSafe: true,
    activeSessions: 1,
    busySessions: 0,
    lastCheckedAt: "2026-12-15T20:00:00Z",
    lastError: null,
    progress: [],
    config: {
      enabled: true,
      autoApply: false,
      intervalMinutes: 360,
      includePrerelease: false,
      repo: "fcstr/pythagoras",
    },
  };

  await page.route("**/api/auth/status", (r) => r.fulfill({ json: { authRequired: false, authed: true } }));
  await page.route("**/api/sessions", (r) => r.fulfill({ json: { sessions: [], executor: "host" } }));
  await page.route("**/api/workspaces", (r) => r.fulfill({ json: { workspaces: [] } }));
  await page.route("**/api/projects*", (r) =>
    r.fulfill({ json: { root: "/workspaces", home: "/data/agent-home", agents: [], projects: [] } }),
  );
  await page.route("**/api/agents", (r) => r.fulfill({ json: { agents: [] } }));
  await page.route("**/api/browser", (r) => r.fulfill({ json: { running: false, sessions: [], routines: [] } }));
  await page.route("**/api/updater/status", (r) => r.fulfill({ json: status }));
  await page.route("**/api/updater/apply", (r) => {
    const body = r.request().postDataJSON();
    appliedTag = body?.tag ?? null;
    status = { ...status, state: "updating", progress: ["Starting git update to v0.1.10"] };
    return r.fulfill({ json: status });
  });

  await page.goto("/");
  const toast = page.getByRole("status");
  await expect(toast.getByText("v0.1.10 available")).toBeVisible();
  await toast.getByRole("button", { name: "Update", exact: true }).click();
  await expect.poll(() => appliedTag).toBe("v0.1.10");
  await expect(toast.getByText("Updating Pythagoras to v0.1.10…")).toBeVisible();
});
