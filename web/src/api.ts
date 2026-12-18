export type SessionStatus = "idle" | "running" | "error" | "interrupted";

export interface Session {
  id: string;
  title: string;
  workspace: string;
  executor: string;
  status: SessionStatus;
  created_at: string;
  updated_at: string;
  last_error: string | null;
  pinned: boolean;
  live?: boolean;
  /** Per-session overrides, used to paint the composer pills before any fetch. */
  provider: string | null;
  model: string | null;
  thinking_level: string | null;
  /** How the session came to exist. */
  kind?: "task" | "agent" | "routine" | "heartbeat";
  /** Which agent owns this session's identity and memory. */
  agent_id?: string | null;
  /** Parent chat id for subagent child chats (null for top-level chats). */
  parent_id?: string | null;
  /** Whether shown in the sidebar list. */
  listed?: boolean;
  /** Who created this chat (e.g. "subagent"). */
  creator?: string | null;
  /** Active chat mode id (null = "standard"). */
  mode?: string | null;
  tools_off?: string;
  tools_on?: string;
}

export interface ChatMode {
  id: string;
  name: string;
  builtin: boolean;
  description: string;
  instructions: string;
  toolsOff: string[];
  toolsOn: string[];
  provider: string | null;
  model: string | null;
  thinkingLevel: string | null;
  temperature: number | null;
  createdAt?: string;
  updatedAt?: string;
}

export interface ToolInfo {
  name: string;
  group: string;
  description: string;
}

export interface ToolSwitchItem extends ToolInfo {
  enabled: boolean;
  optIn?: boolean;
  disabledByMode: boolean;
  overridden: boolean;
}

export interface SessionToolsView {
  mode: string;
  modeName: string;
  excluded: string[];
  toolsOff: string[];
  toolsOn: string[];
  semanticCompactActive?: boolean;
  tools: ToolSwitchItem[];
}

export interface UserQuestion {
  id: string;
  sessionId: string;
  question: string;
  options: string[];
  allowCustom: boolean;
  multiple: boolean;
  createdAt: string;
}

export type SubagentStatus = "queued" | "running" | "done" | "stopped" | "error";

export interface SubagentItem {
  id: string;
  parentId: string;
  title: string;
  task: string;
  agentId: string;
  agentName: string;
  model: string | null;
  status: SubagentStatus;
  background: boolean;
  queuedAt: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  waitedMs: number;
  answer: string;
  error: string | null;
  listed?: boolean;
  updatedAt?: string | null;
}

export interface SubagentPool {
  running: number;
  queued: number;
  maxParallel: number;
}

export interface SubagentConfig {
  enabled: boolean;
  mode: "background" | "interrupt";
  maxParallel: number;
  keepChats: boolean;
  model: string;
}

/** A set of instructions the agent pulls in when the description matches. */
export interface Skill {
  name: string;
  description: string;
  path: string;
  scope: string;
  /** Only skills under the agent directory can be changed here. */
  editable: boolean;
  /** Invocable as /skill:name, never chosen by the model itself. */
  manualOnly: boolean;
  /** On disk but unparseable — pi is not loading it. */
  broken: boolean;
  /** Off means pi is not loading it at all — not merely hidden here. */
  enabled: boolean;
  /** Set when it was imported rather than written here. */
  source: SkillSource | null;
  content: string;
}

/** Where an imported skill came from, so it can be updated later. */
export interface SkillSource {
  spec: string;
  url: string;
  ref?: string;
  subpath?: string;
  importedAt: string;
}

/** A skill sitting in a repository, before you decide to take it. */
export interface FoundSkill {
  name: string;
  description: string;
  installed: boolean;
  from: string;
}

export interface SkillDiagnostic {
  type: string;
  message: string;
  path?: string;
}

/** Work the agent does on a schedule. */
export interface Routine {
  id: string;
  slug: string;
  name: string;
  enabled: boolean;
  /** Five-field cron, or an @shorthand. Empty for a one-off. */
  schedule: string;
  /** ISO instant for a one-off, instead of a schedule. */
  runAt: string | null;
  mode: "once" | "repeats";
  /** A one-off that has already happened. */
  done: boolean;
  instructions: string;
  freshSession: boolean;
  /** False lets this routine act on what it read — see the guard. */
  guard: boolean;
  /** Per-rule taint exemptions configured under Settings → Guard. */
  guardExempt?: string[];
  /** True lets this routine's runs drive the agent's browser. */
  browser: boolean;
  /** Which agent runs this routine. */
  agentId?: string;
  /** Optional per-routine run timeout in minutes (null inherits ROUTINE_RUN_TIMEOUT_MIN). */
  timeoutMinutes?: number | null;
  /** null inherits the portal default; "" means this one never reports. */
  reportChannel: string | null;
  reportTarget: string | null;
  /** When a run last reached a person through the report tool. */
  lastReportAt: string | null;
  lastRun: string | null;
  lastStatus: string | null;
  lastOutput: string | null;
  lastMs: number | null;
  nextRun: string | null;
  createdAt: string;
  updatedAt: string;
}

/** The agent's home directory and the files that define it. */
export interface AgentSetup {
  home: string;
  initialised: boolean;
  files: { name: string; exists: boolean; content: string }[];
}

export interface AgentHeartbeat {
  minutes: number | null;
  quietStart: string;
  quietEnd: string;
  lastAt: string | null;
  status: string;
  running: boolean;
  hasWatch: boolean;
}

export interface Agent {
  id: string;
  name: string;
  home: string;
  first: boolean;
  initialised: boolean;
  chats: number;
  channels: { slug: string; name: string }[];
  routines: { slug: string; name: string }[];
  voice: string;
  unreadNotes: number;
  heartbeat: AgentHeartbeat;
  createdAt?: string;
}

export interface ActivityNote {
  id: string;
  agent_id: string;
  session_id: string | null;
  title: string;
  detail: string;
  at: string;
  read_at: string | null;
}

/** A conversation that reached the agent through a channel. */
export interface AgentSession extends Session {
  /** The package-supplied conversation key, prefixed with the channel id (null for sidebar task chats). */
  channel_key: string | null;
  channel: { slug: string; name: string; kind: string | null; present: boolean } | null;
}

export interface Workspace {
  name: string;
  path: string;
  isGit: boolean;
}

/** A folder made on purpose for chats to work in. Home, where "New" starts one, is not a project. */
export interface Project {
  name: string;
  path: string;
  isGit: boolean;
  /** Whether the folder has an AGENTS.md — the project's instructions. */
  hasInstructions: boolean;
  /** How many chats work in it, and when one last moved. */
  sessions: number;
  lastActive: string | null;
}

/** What deleting a project would take with it. */
export interface ProjectContents extends Project {
  files: number;
  bytes: number;
  /** False when the count stopped early on a very large folder. */
  complete: boolean;
}

export interface CompactionSettings {
  enabled: boolean;
  /** The floor a compaction cannot go below — kept verbatim, never summarised. */
  keepRecentTokens: number;
}

export interface PortalEvent {
  seq: number;
  type: string;
  /** When the server recorded it, epoch ms. Absent on anything older than the field. */
  at?: number;
  payload: any;
}

export class ApiError extends Error {
  status: number;
  code?: string;
  data: Record<string, any>;
  constructor(message: string, status: number, data: Record<string, any> = {}) {
    super(message);
    this.status = status;
    this.code = typeof data.code === "string" ? data.code : undefined;
    this.data = data;
  }
}

async function json<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as Record<string, any>;
    throw new ApiError(body.error || `HTTP ${res.status}`, res.status, body);
  }
  return res.json();
}

export const DEFAULT_VAD = { positiveSpeechThreshold: 0.65, negativeSpeechThreshold: 0.35, minSpeechMs: 256, preSpeechPadMs: 320, redemptionMs: 1000 };
export interface VoiceConfig {
  sentenceChunks?: boolean;
  ttsPrefetch?: boolean;
  comparison?: boolean;
  statusSpeech?: boolean;
  pipelineMode?: "parallel" | "sequential";
  vad?: typeof DEFAULT_VAD;
  enabled: boolean; lazyLoad?: boolean; managed?: boolean; whisperUrl: string; breezeUrl: string; instruction: string; voice?: string; language?: string; cfgScale?: number; runtime?: "breeze" | "audio-cpp";
}

export interface VoiceInstallStatus { available: boolean; state: string; busy: boolean; progress: string; error: string; }
export const api = {
  voiceInstallStatus: () => json<VoiceInstallStatus>('/api/voice/install'),
  voiceAction: (action: 'install' | 'start' | 'stop') => json<{ok:boolean}>(`/api/voice/${action}`, {method:'POST'}),
  connectVoice: () => json<VoiceConfig>('/api/voice/connect', {method:'POST'}),
  voice: () => json<VoiceConfig>("/api/voice"),
  setVoice: (value: VoiceConfig) => json<VoiceConfig>("/api/voice", { method: "PUT", body: JSON.stringify(value) }),
  authStatus: () => json<AuthStatus>("/api/auth/status"),
  setupPassword: (password: string) =>
    json<{ ok: true }>("/api/auth/setup", { method: "POST", body: JSON.stringify({ password }) }),
  login: (password: string) =>
    json<{ ok: true }>("/api/auth/login", { method: "POST", body: JSON.stringify({ password }) }),
  logout: () => json<{ ok: true; endSessionUrl?: string }>("/api/auth/logout", { method: "POST" }),
  changePassword: (currentPassword: string, newPassword: string) =>
    json<{ ok: true }>("/api/auth/password", {
      method: "POST",
      body: JSON.stringify({ currentPassword, newPassword }),
    }),
  sso: () => json<SsoState>("/api/auth/sso"),
  saveSso: (payload: { currentPassword: string; settings: SsoInput; only: boolean }) =>
    json<SsoState>("/api/auth/sso", { method: "PUT", body: JSON.stringify(payload) }),
  deleteSso: (currentPassword: string) =>
    json<SsoState>("/api/auth/sso", {
      method: "DELETE",
      body: JSON.stringify({ currentPassword }),
    }),
  logs: (opts?: { since?: number; level?: LogLevel; limit?: number }) => {
    const q = new URLSearchParams();
    if (opts?.since !== undefined) q.set("since", String(opts.since));
    if (opts?.level) q.set("level", opts.level);
    if (opts?.limit !== undefined) q.set("limit", String(opts.limit));
    const qs = q.toString();
    return json<LogsResponse>(`/api/logs${qs ? `?${qs}` : ""}`);
  },
  backups: () => json<{ dir: string; backups: BackupInfo[] }>("/api/backups"),
  createBackup: (label?: string) =>
    json<{ backup: BackupInfo; backups: BackupInfo[] }>("/api/backups", {
      method: "POST",
      body: JSON.stringify(label ? { label } : {}),
    }),
  deleteBackup: (name: string) =>
    json<{ ok: true; backups: BackupInfo[] }>(`/api/backups/${encodeURIComponent(name)}`, {
      method: "DELETE",
    }),
  workspaces: () => json<{ root: string; workspaces: Workspace[] }>("/api/workspaces"),
  createWorkspace: (name: string) =>
    json<Workspace>("/api/workspaces", { method: "POST", body: JSON.stringify({ name }) }),
  sessions: () => json<{ sessions: Session[]; executor: string }>("/api/sessions"),
  /** Without a workspace the chat starts in the agent's Home (or default Home). */
  createSession: (workspace?: string, title?: string, agentId?: string) =>
    json<Session>("/api/sessions", {
      method: "POST",
      body: JSON.stringify({ workspace, title, ...(agentId ? { agentId } : {}) }),
    }),
  projects: () =>
    json<{
      root: string;
      home: string;
      agents?: { id: string; name: string; home: string; first: boolean }[];
      projects: Project[];
    }>("/api/projects"),
  /** Lightweight Home + agent + project paths without session counts for folder-tree polling. */
  places: () =>
    json<{
      root: string;
      home: string;
      agents?: { id: string; name: string; home: string; first: boolean }[];
      projects: { name: string; path: string }[];
    }>("/api/projects?bare=1"),
  createProject: (name: string, instructions?: string) =>
    json<Project>("/api/projects", {
      method: "POST",
      body: JSON.stringify({ name, instructions }),
    }),
  projectContents: (name: string) =>
    json<ProjectContents>(`/api/projects/${encodeURIComponent(name)}`),
  projectInstructions: (name: string) =>
    json<{ text: string }>(`/api/projects/${encodeURIComponent(name)}/instructions`),
  setProjectInstructions: (name: string, text: string) =>
    json<{ ok: true }>(`/api/projects/${encodeURIComponent(name)}/instructions`, {
      method: "PUT",
      body: JSON.stringify({ text }),
    }),
  deleteProject: (name: string) =>
    json<{ ok: true; sessionsDeleted: number }>(`/api/projects/${encodeURIComponent(name)}`, {
      method: "DELETE",
    }),
  renameSession: (id: string, title: string) =>
    json<Session>(`/api/sessions/${id}`, { method: "PATCH", body: JSON.stringify({ title }) }),
  deleteSession: (id: string) => json<{ ok: true }>(`/api/sessions/${id}`, { method: "DELETE" }),
  bulkDeleteSessions: (ids: string[]) =>
    json<{ ok: true; deleted: string[] }>("/api/sessions/bulk-delete", {
      method: "POST",
      body: JSON.stringify({ ids }),
    }),
  deleteMessage: (sessionId: string, seq: number) =>
    json<{ ok: true; removed: number; from: number; to: number | null }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/messages/${seq}`,
      { method: "DELETE" }
    ),
  editMessage: (sessionId: string, seq: number, message: string) =>
    json<{ ok: true; status: string }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/messages/${seq}/edit`,
      { method: "POST", body: JSON.stringify({ message }) }
    ),
  sessionQueue: (sessionId: string) =>
    json<{ queued: QueuedPrompt[] }>(`/api/sessions/${encodeURIComponent(sessionId)}/queue`),
  editQueuedPrompt: (
    sessionId: string,
    seq: number,
    message: string,
    deliver?: "steer" | "followUp"
  ) =>
    json<{ ok: true; queued: QueuedPrompt[] }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/queued/${seq}`,
      {
        method: "PATCH",
        body: JSON.stringify({ message, ...(deliver ? { deliver } : {}) }),
      }
    ),
  removeQueuedPrompt: (sessionId: string, seq: number) =>
    json<{ ok: true; queued: QueuedPrompt[] }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/queued/${seq}`,
      { method: "DELETE" }
    ),
  sendQueuedPromptNow: (sessionId: string, seq: number) =>
    json<{ ok: true; status: string; queued: QueuedPrompt[] }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/queued/${seq}/send`,
      { method: "POST" }
    ),
  prompt: (
    id: string,
    message: string,
    options?: { voice?: boolean; deliver?: "steer" | "followUp"; mediaIds?: string[] }
  ) =>
    json<{ ok: true }>(`/api/sessions/${id}/prompt`, {
      method: "POST",
      body: JSON.stringify({
        message,
        ...(options?.voice ? { voice: true } : {}),
        ...(options?.deliver ? { deliver: options.deliver } : {}),
        ...(options?.mediaIds?.length ? { mediaIds: options.mediaIds } : {}),
      }),
    }),
  respondUi: (
    sessionId: string,
    id: string,
    payload: { value?: unknown; confirmed?: boolean; cancelled?: boolean }
  ) =>
    json<{ ok: boolean }>(`/api/sessions/${sessionId}/ui-response`, {
      method: "POST",
      body: JSON.stringify({ id, ...payload }),
    }),

  guard: () => json<GuardState>("/api/guard"),
  setGuardServer: (name: string, trusted: boolean) =>
    json<{ name: string; trusted: boolean }>(`/api/guard/servers/${encodeURIComponent(name)}`, {
      method: "PUT",
      body: JSON.stringify({ trusted }),
    }),
  setGuardRoutine: (id: string, exempt: string[]) =>
    json<{ id: string; exempt: string[] }>(`/api/guard/routines/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify({ exempt }),
    }),
  setGuardAllowlist: (domains: string) =>
    json<{ allowlist: string }>("/api/guard/allowlist", {
      method: "PUT",
      body: JSON.stringify({ domains }),
    }),
  revokeApproval: (id: string) =>
    json<{ ok: true }>(`/api/guard/approvals/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  untrustResult: (sessionId: string, resultId: string) =>
    json<{ ok: true }>(
      `/api/guard/trusted/${encodeURIComponent(sessionId)}/${encodeURIComponent(resultId)}`,
      { method: "DELETE" }
    ),
  sessionGuard: (sessionId: string) =>
    json<SessionGuardState>(`/api/sessions/${encodeURIComponent(sessionId)}/guard`),
  trustFlagged: (sessionId: string, resultId: string) =>
    json<{ ok: true; tainted: boolean; trustedIds: string[] }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/trust-flagged`,
      { method: "POST", body: JSON.stringify({ resultId }) }
    ),

  sandbox: () => json<SandboxState>("/api/sandbox"),
  setSandbox: (policy: SandboxPolicy) =>
    json<{
      policy: SandboxPolicy;
      report: SandboxReport;
      chats: { reloaded: number; waiting: number };
    }>("/api/sandbox", {
      method: "PUT",
      body: JSON.stringify(policy),
    }),

  mcp: () => json<McpConfigView>("/api/mcp"),
  saveMcpServer: (name: string, entry: McpServerEntry, from?: string) =>
    json<{ ok: true }>(`/api/mcp/servers/${encodeURIComponent(name)}`, {
      method: "PUT",
      body: JSON.stringify({ entry, from }),
    }),
  setMcpServerExposure: (
    name: string,
    exposure: McpExposure,
    description?: string
  ) =>
    json<{ ok: true; name: string; exposure: McpExposure }>(
      `/api/mcp/servers/${encodeURIComponent(name)}/exposure`,
      {
        method: "PUT",
        body: JSON.stringify({
          exposure,
          ...(description !== undefined ? { description } : {}),
        }),
      }
    ),
  saveMcpLazy: (body: {
    limits?: { tokens: number; tools: number };
    marks?: Record<string, "lazy" | "direct">;
    autoEnableCodemode?: boolean;
    applyToServers?: boolean;
  }) =>
    json<LazyToolConfig & { autoEnableCodemode: boolean }>("/api/mcp/lazy", {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  deleteMcpServer: (name: string) =>
    json<{ ok: true }>(`/api/mcp/servers/${encodeURIComponent(name)}`, { method: "DELETE" }),
  saveMcpSettings: (settings: Record<string, unknown>) =>
    json<{ ok: true }>("/api/mcp/settings", {
      method: "PUT",
      body: JSON.stringify({ settings }),
    }),
  importMcp: (text: string) =>
    json<{ ok: true; added: string[]; skipped: { name: string; reason: string }[] }>(
      "/api/mcp/import",
      { method: "POST", body: JSON.stringify({ text }) }
    ),
  saveMcpRaw: (content: string) =>
    json<{ ok: true }>("/api/mcp/raw", { method: "PUT", body: JSON.stringify({ content }) }),

  skills: () =>
    json<{ root: string; skills: Skill[]; diagnostics: SkillDiagnostic[] }>("/api/skills"),
  previewSkillImport: (spec: string) =>
    json<{ spec: string; found: FoundSkill[] }>("/api/skills/preview-import", {
      method: "POST",
      body: JSON.stringify({ spec }),
    }),
  importSkills: (spec: string, only: string[], overwrite: boolean) =>
    json<{ ok: true; imported: string[]; skipped: { name: string; reason: string }[] }>(
      "/api/skills/import",
      { method: "POST", body: JSON.stringify({ spec, only, overwrite }) }
    ),
  updateSkill: (name: string) =>
    json<{ ok: true; imported: string[] }>(`/api/skills/${encodeURIComponent(name)}/update`, {
      method: "POST",
    }),

  createSkill: (name: string, description: string, body?: string) =>
    json<{ ok: true; name: string; path: string }>("/api/skills", {
      method: "POST",
      body: JSON.stringify({ name, description, body }),
    }),
  saveSkill: (name: string, content: string) =>
    json<{ ok: true }>(`/api/skills/${encodeURIComponent(name)}`, {
      method: "PUT",
      body: JSON.stringify({ content }),
    }),
  setSkillEnabled: (name: string, enabled: boolean) =>
    json<{ ok: true; enabled: boolean }>(`/api/skills/${encodeURIComponent(name)}/enabled`, {
      method: "POST",
      body: JSON.stringify({ enabled }),
    }),
  deleteSkill: (name: string) =>
    json<{ ok: true }>(`/api/skills/${encodeURIComponent(name)}`, { method: "DELETE" }),

  people: () => json<{ people: Person[] }>("/api/people"),
  browser: () => json<BrowserStatus>("/api/browser"),
  openTerminal: (sessionId?: string) =>
    json<{ id: string; cwd: string }>("/api/terminal", {
      method: "POST",
      body: JSON.stringify({ sessionId }),
    }),
  terminalInput: (id: string, data: string) =>
    json<{ ok: true }>(`/api/terminal/${id}/input`, {
      method: "POST",
      body: JSON.stringify({ data }),
    }),
  terminalResize: (id: string, rows: number, cols: number) =>
    json<{ ok: true }>(`/api/terminal/${id}/resize`, {
      method: "POST",
      body: JSON.stringify({ rows, cols }),
    }),
  closeTerminal: (id: string) => json<{ ok: true }>(`/api/terminal/${id}`, { method: "DELETE" }),
  installBrowser: () => json<{ ok: true }>("/api/browser/install", { method: "POST" }),
  startBrowser: () => json<{ ok: true }>("/api/browser/start", { method: "POST" }),
  stopBrowser: () => json<{ ok: true }>("/api/browser/stop", { method: "POST" }),
  removeBrowser: (forgetProfile = false) =>
    json<{ ok: true }>(`/api/browser/install${forgetProfile ? "?profile=forget" : ""}`, {
      method: "DELETE",
    }),
  setBrowserConfig: (patch: { user?: string; password?: string }) =>
    json<{ user: string; hasPassword: boolean }>("/api/browser/config", {
      method: "PUT",
      body: JSON.stringify(patch),
    }),
  suggestBrowserPassword: () =>
    json<{ password: string }>("/api/browser/suggest-password"),
  connectBrowser: () =>
    json<{ connectedAs: string | null }>("/api/browser/connect", { method: "POST" }),
  disconnectBrowser: () =>
    json<{ connectedAs: string | null }>("/api/browser/connect", { method: "DELETE" }),
  setBrowserAllowlist: (domains: string) =>
    json<{ allowlist: string }>("/api/browser/allowlist", {
      method: "PUT",
      body: JSON.stringify({ domains }),
    }),
  setSessionBrowser: (id: string, enabled: boolean) =>
    json<{ enabled: boolean }>(`/api/sessions/${id}/browser`, {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    }),

  audit: (limit = 200) => json<{ entries: AuditEntry[] }>(`/api/audit?limit=${limit}`),
  toolRules: () => json<{ rules: ToolRule[] }>("/api/tool-rules"),
  addToolRule: (rule: {
    role: string;
    tool: string;
    pattern: string;
    note?: string;
    /** Narrows the rule to one person; omitted, it applies to the whole role. */
    personKey?: string;
  }) =>
    json<{ rules: ToolRule[] }>("/api/tool-rules", {
      method: "POST",
      body: JSON.stringify(rule),
    }),
  deleteToolRule: (id: string) =>
    json<{ rules: ToolRule[] }>(`/api/tool-rules/${id}`, { method: "DELETE" }),
  updatePerson: (key: string, patch: { name?: string; role?: Role; notes?: string }) =>
    json<{ person: Person }>(`/api/people/${encodeURIComponent(key)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  forgetPerson: (key: string) =>
    json<{ ok: true }>(`/api/people/${encodeURIComponent(key)}`, { method: "DELETE" }),

  routines: () => json<{ routines: Routine[]; defaultTimeoutMinutes?: number }>("/api/routines"),
  reportTargets: () =>
    json<{ targets: ReportTarget[]; default: ReportTo | null }>("/api/routines/report-targets"),
  setReportDefault: (to: ReportTo | null) =>
    json<{ default: ReportTo | null }>("/api/routines/report-default", {
      method: "PUT",
      body: JSON.stringify(to ?? {}),
    }),
  createRoutine: (input: {
    name: string;
    schedule?: string;
    runAt?: string;
    instructions?: string;
    agentId?: string;
    timeoutMinutes?: number | null;
    reportChannel?: string | null;
    reportTarget?: string | null;
  }) =>
    json<Routine>("/api/routines", { method: "POST", body: JSON.stringify(input) }),
  updateRoutine: (
    id: string,
    patch: {
      name?: string;
      slug?: string;
      schedule?: string;
      runAt?: string;
      instructions?: string;
      enabled?: boolean;
      freshSession?: boolean;
      guard?: boolean;
      browser?: boolean;
      agentId?: string;
      timeoutMinutes?: number | null;
      reportChannel?: string | null;
      reportTarget?: string | null;
    }
  ) => json<Routine>(`/api/routines/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  deleteRoutine: (id: string) => json<{ ok: true }>(`/api/routines/${id}`, { method: "DELETE" }),
  runRoutine: (id: string) => json<Routine>(`/api/routines/${id}/run`, { method: "POST" }),
  previewSchedule: (schedule: string) =>
    json<{ expression: string; runs: string[] }>("/api/routines/preview", {
      method: "POST",
      body: JSON.stringify({ schedule }),
    }),
  routineSessions: (id: string) =>
    json<{ sessions: Session[] }>(`/api/routines/${id}/sessions`),

  agents: () => json<{ agents: Agent[] }>("/api/agents"),
  createAgent: (
    name: string,
    setup?: {
      agentName?: string;
      vibe?: string;
      userName: string;
      userAbout?: string;
      userPrefers?: string;
    }
  ) => json<Agent>("/api/agents", { method: "POST", body: JSON.stringify({ name, setup }) }),
  renameAgent: (id: string, name: string) =>
    json<Agent>(`/api/agents/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify({ name }),
    }),
  deleteAgent: (id: string, deleteFolder = false) =>
    json<{ ok: true; sessionsDeleted: number }>(
      `/api/agents/${encodeURIComponent(id)}${deleteFolder ? "?deleteFolder=1" : ""}`,
      { method: "DELETE" }
    ),
  setAgentVoice: (id: string, voice: string) =>
    json<Agent>(`/api/agents/${encodeURIComponent(id)}/voice`, {
      method: "PUT",
      body: JSON.stringify({ voice }),
    }),
  setAgentHeartbeat: (
    id: string,
    input: { minutes: number | null; quietStart: string; quietEnd: string }
  ) =>
    json<Agent>(`/api/agents/${encodeURIComponent(id)}/heartbeat`, {
      method: "PUT",
      body: JSON.stringify(input),
    }),
  runAgentHeartbeat: (id: string) =>
    json<{ ok: true; agent: Agent }>(`/api/agents/${encodeURIComponent(id)}/heartbeat/run`, {
      method: "POST",
    }),
  agentActivity: (id: string) =>
    json<{ notes: ActivityNote[]; unread: number }>(
      `/api/agents/${encodeURIComponent(id)}/activity`
    ),
  markActivityRead: (id: string) =>
    json<{ ok: true; unread: number }>(
      `/api/agents/${encodeURIComponent(id)}/activity/read`,
      { method: "POST" }
    ),
  markActivityNoteRead: (id: string, noteId: string) =>
    json<{ ok: true; unread: number }>(
      `/api/agents/${encodeURIComponent(id)}/activity/${encodeURIComponent(noteId)}/read`,
      { method: "POST" }
    ),
  deleteActivityNote: (id: string, noteId: string) =>
    json<{ ok: true; unread: number }>(
      `/api/agents/${encodeURIComponent(id)}/activity/${encodeURIComponent(noteId)}`,
      { method: "DELETE" }
    ),

  agentSetup: (agentId?: string) =>
    json<AgentSetup>(
      agentId ? `/api/agents/${encodeURIComponent(agentId)}/setup` : "/api/agent/setup"
    ),
  runAgentWizard: (
    input: {
      agentName: string;
      vibe?: string;
      userName: string;
      userAbout?: string;
      userPrefers?: string;
    },
    agentId?: string
  ) =>
    json<AgentSetup>(
      agentId ? `/api/agents/${encodeURIComponent(agentId)}/setup` : "/api/agent/setup",
      { method: "POST", body: JSON.stringify(input) }
    ),
  saveAgentFile: (name: string, content: string, agentId?: string) =>
    json<AgentSetup>(
      agentId
        ? `/api/agents/${encodeURIComponent(agentId)}/files/${encodeURIComponent(name)}`
        : `/api/agent/files/${encodeURIComponent(name)}`,
      {
        method: "PUT",
        body: JSON.stringify({ content }),
      }
    ),

  /** Any session by id, including agent and routine ones the task list omits. */
  olderEvents: (id: string, before: number, limit = 1200) =>
    json<{ events: PortalEvent[]; more: boolean }>(
      `/api/sessions/${id}/events/before?before=${before}&limit=${limit}`
    ),
  session: (id: string) => json<Session>(`/api/sessions/${id}`),
  startAgentChat: (title?: string, agentId?: string) =>
    json<Session>(
      agentId ? `/api/agents/${encodeURIComponent(agentId)}/sessions` : "/api/agent/sessions",
      { method: "POST", body: JSON.stringify({ title }) }
    ),

  agentSessions: (agentId?: string) =>
    json<{ sessions: AgentSession[]; agentHome: string; agent?: Agent }>(
      agentId ? `/api/agents/${encodeURIComponent(agentId)}/sessions` : "/api/agent/sessions"
    ),

  pinSession: (id: string, pinned: boolean) =>
    json<Session>(`/api/sessions/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ pinned }),
    }),

  subagentConfig: () =>
    json<{ config: SubagentConfig; pool: SubagentPool }>("/api/subagents/config"),
  setSubagentConfig: (patch: Partial<SubagentConfig>) =>
    json<{ config: SubagentConfig; pool: SubagentPool }>("/api/subagents/config", {
      method: "PUT",
      body: JSON.stringify(patch),
    }),
  sessionSubagents: (sessionId: string) =>
    json<{ subagents: SubagentItem[]; pool: SubagentPool; config: SubagentConfig }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/subagents`
    ),
  spawnSubagent: (
    sessionId: string,
    input: {
      task: string;
      title?: string;
      agentId?: string;
      model?: string;
      background?: boolean;
    }
  ) =>
    json<SubagentItem & { pool: SubagentPool; message: string }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/subagents`,
      { method: "POST", body: JSON.stringify(input) }
    ),
  messageSubagent: (sessionId: string, childId: string, message: string) =>
    json<SubagentItem & { pool: SubagentPool; steered?: boolean; message: string }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/subagents/${encodeURIComponent(childId)}/message`,
      { method: "POST", body: JSON.stringify({ message }) }
    ),
  stopSubagent: (sessionId: string, childId: string) =>
    json<{ ok: true; id: string; status: SubagentStatus; pool: SubagentPool }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/subagents/${encodeURIComponent(childId)}/stop`,
      { method: "POST" }
    ),

  modes: () => json<{ modes: ChatMode[]; tools: ToolInfo[] }>("/api/modes"),
  createMode: (input: {
    name: string;
    description?: string;
    instructions?: string;
    toolsOff?: string[];
    toolsOn?: string[];
    provider?: string | null;
    model?: string | null;
    thinkingLevel?: string | null;
    temperature?: number | null;
  }) => json<ChatMode>("/api/modes", { method: "POST", body: JSON.stringify(input) }),
  updateMode: (
    id: string,
    patch: {
      name?: string;
      description?: string;
      instructions?: string;
      toolsOff?: string[];
      toolsOn?: string[];
      provider?: string | null;
      model?: string | null;
      thinkingLevel?: string | null;
      temperature?: number | null;
    }
  ) =>
    json<ChatMode>(`/api/modes/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  deleteMode: (id: string) =>
    json<{ ok: true }>(`/api/modes/${encodeURIComponent(id)}`, { method: "DELETE" }),

  setSessionMode: (sessionId: string, mode: string) =>
    json<{ mode: string; modeName: string; tools: SessionToolsView }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/mode`,
      { method: "PUT", body: JSON.stringify({ mode }) }
    ),
  sessionTools: (sessionId: string) =>
    json<SessionToolsView>(`/api/sessions/${encodeURIComponent(sessionId)}/tools`),
  toggleSessionTool: (sessionId: string, tool: string, enabled: boolean) =>
    json<SessionToolsView>(`/api/sessions/${encodeURIComponent(sessionId)}/tools`, {
      method: "PUT",
      body: JSON.stringify({ tool, enabled }),
    }),

  sessionUserQuestions: (sessionId: string) =>
    json<{ questions: UserQuestion[] }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/user-questions`
    ),
  answerUserQuestion: (
    sessionId: string,
    qid: string,
    payload: { answer?: string; selected?: string[]; cancelled?: boolean }
  ) =>
    json<{ ok: boolean }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/user-questions/${encodeURIComponent(qid)}/answer`,
      { method: "POST", body: JSON.stringify(payload) }
    ),

  kanbanBoards: (sessionId?: string) =>
    json<KanbanBoardList>(
      sessionId
        ? `/api/kanban/boards?sessionId=${encodeURIComponent(sessionId)}`
        : "/api/kanban/boards"
    ),
  kanbanCreateBoard: (input: {
    name: string;
    description?: string;
    columns?: string[];
    workspace?: string;
    sessionId?: string;
  }) =>
    json<{ board: KanbanBoard }>("/api/kanban/boards", {
      method: "POST",
      body: JSON.stringify(input),
    }),
  kanbanBoard: (id: string, ifVersion?: number) =>
    json<{ board?: KanbanBoard; unchanged?: boolean; id?: string; version?: number }>(
      ifVersion !== undefined
        ? `/api/kanban/boards/${encodeURIComponent(id)}?version=${ifVersion}`
        : `/api/kanban/boards/${encodeURIComponent(id)}`
    ),
  kanbanUpdateBoard: (
    id: string,
    patch: { name?: string; description?: string; workspace?: string }
  ) =>
    json<{ board: KanbanBoard }>(`/api/kanban/boards/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  kanbanDeleteBoard: (id: string) =>
    json<{ ok: true; id: string }>(`/api/kanban/boards/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  kanbanAddColumn: (boardId: string, name: string, position?: number) =>
    json<{ board: KanbanBoard; column: KanbanColumn }>(
      `/api/kanban/boards/${encodeURIComponent(boardId)}/columns`,
      { method: "POST", body: JSON.stringify({ name, position }) }
    ),
  kanbanUpdateColumn: (
    boardId: string,
    colId: string,
    patch: { name?: string; position?: number }
  ) =>
    json<{ board: KanbanBoard }>(
      `/api/kanban/boards/${encodeURIComponent(boardId)}/columns/${encodeURIComponent(colId)}`,
      { method: "PATCH", body: JSON.stringify(patch) }
    ),
  kanbanDeleteColumn: (boardId: string, colId: string, moveTo?: string) =>
    json<{ board: KanbanBoard }>(
      `/api/kanban/boards/${encodeURIComponent(boardId)}/columns/${encodeURIComponent(colId)}`,
      { method: "DELETE", body: JSON.stringify(moveTo ? { moveTo } : {}) }
    ),
  kanbanAddCard: (
    boardId: string,
    input: {
      title: string;
      column?: string;
      position?: number;
      description?: string;
      labels?: string[];
      assignee?: string;
      priority?: KanbanPriority;
      due?: string | null;
      sessionId?: string | null;
    }
  ) =>
    json<{ board: KanbanBoard; card: KanbanCard }>(
      `/api/kanban/boards/${encodeURIComponent(boardId)}/cards`,
      { method: "POST", body: JSON.stringify(input) }
    ),
  kanbanUpdateCard: (
    cardId: string,
    patch: {
      title?: string;
      description?: string;
      labels?: string[];
      assignee?: string;
      priority?: KanbanPriority;
      due?: string | null;
      archived?: boolean;
      sessionId?: string | null;
      note?: string;
    }
  ) =>
    json<{ board: KanbanBoard; card: KanbanCard; changed: string[] }>(
      `/api/kanban/cards/${encodeURIComponent(cardId)}`,
      { method: "PATCH", body: JSON.stringify(patch) }
    ),
  kanbanMoveCard: (
    cardId: string,
    input: { column: string; position?: number; note?: string }
  ) =>
    json<{
      board: KanbanBoard;
      card: KanbanCard;
      from: KanbanColumn;
      to: KanbanColumn;
    }>(`/api/kanban/cards/${encodeURIComponent(cardId)}/move`, {
      method: "POST",
      body: JSON.stringify(input),
    }),
  kanbanAddCardNote: (cardId: string, note: string) =>
    json<{ board: KanbanBoard; card: KanbanCard }>(
      `/api/kanban/cards/${encodeURIComponent(cardId)}/notes`,
      { method: "POST", body: JSON.stringify({ note }) }
    ),
  kanbanDeleteCard: (cardId: string) =>
    json<{ ok: true; id: string; boardId: string; version: number }>(
      `/api/kanban/cards/${encodeURIComponent(cardId)}`,
      { method: "DELETE" }
    ),
  kanbanSpawnCard: (
    cardId: string,
    input?: { sessionId?: string; agentId?: string; mode?: string; model?: string }
  ) =>
    json<{
      kind: "subagent" | "session";
      sessionId: string;
      board: KanbanBoard;
      card: KanbanCard;
    }>(`/api/kanban/cards/${encodeURIComponent(cardId)}/spawn`, {
      method: "POST",
      body: JSON.stringify(input ?? {}),
    }),

  // --- Workspace Documents ---

  docs: (query = "") =>
    json<{ folders: DocFolder[] }>(
      `/api/docs${query.trim() ? `?q=${encodeURIComponent(query.trim())}` : ""}`
    ),
  doc: (id: string) => json<DocDetail>(`/api/docs/${encodeURIComponent(id)}`),
  createDoc: (body: { folder: string; title: string; markdown?: string; filename?: string }) =>
    json<DocDetail>("/api/docs", { method: "POST", body: JSON.stringify(body) }),
  saveDoc: (
    id: string,
    body: { markdown: string; base?: number; title?: string; note?: string; force?: boolean }
  ) =>
    json<DocDetail>(`/api/docs/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  renameDoc: (id: string, title: string, filename?: string) =>
    json<DocDetail>(`/api/docs/${encodeURIComponent(id)}/rename`, {
      method: "POST",
      body: JSON.stringify({ title, ...(filename ? { filename } : {}) }),
    }),
  deleteDoc: (id: string) =>
    json<{ ok: true }>(`/api/docs/${encodeURIComponent(id)}`, { method: "DELETE" }),
  docRevision: (id: string, rev: number) =>
    json<{
      docId: string;
      revision: number;
      title: string;
      markdown: string;
      author: string;
      note: string;
      createdAt: string;
    }>(`/api/docs/${encodeURIComponent(id)}/revisions/${rev}`),
  restoreDocRevision: (id: string, revision: number) =>
    json<DocDetail>(`/api/docs/${encodeURIComponent(id)}/restore`, {
      method: "POST",
      body: JSON.stringify({ revision }),
    }),
  createDocThread: (id: string, body: { body: string; quote?: string }) =>
    json<{ thread: DocThread; threads: DocThread[] }>(
      `/api/docs/${encodeURIComponent(id)}/threads`,
      { method: "POST", body: JSON.stringify(body) }
    ),
  replyDocThread: (id: string, threadId: string, body: string) =>
    json<{ thread: DocThread; threads: DocThread[] }>(
      `/api/docs/${encodeURIComponent(id)}/threads/${encodeURIComponent(threadId)}/comments`,
      { method: "POST", body: JSON.stringify({ body }) }
    ),
  resolveDocThread: (id: string, threadId: string, body?: string) =>
    json<{ thread: DocThread; threads: DocThread[] }>(
      `/api/docs/${encodeURIComponent(id)}/threads/${encodeURIComponent(threadId)}/resolve`,
      { method: "POST", body: JSON.stringify(body ? { body } : {}) }
    ),
  reopenDocThread: (id: string, threadId: string) =>
    json<{ thread: DocThread; threads: DocThread[] }>(
      `/api/docs/${encodeURIComponent(id)}/threads/${encodeURIComponent(threadId)}/reopen`,
      { method: "POST" }
    ),
  deleteDocThread: (id: string, threadId: string) =>
    json<{ ok: true; threads: DocThread[] }>(
      `/api/docs/${encodeURIComponent(id)}/threads/${encodeURIComponent(threadId)}`,
      { method: "DELETE" }
    ),

  // --- Media Studio & Generation ---

  mediaConfig: () => json<MediaConfig>("/api/media/config"),
  saveMediaConfig: (patch: Record<string, unknown>) =>
    json<MediaConfig>("/api/media/config", { method: "PUT", body: JSON.stringify(patch) }),
  media: (opts?: { kind?: "image" | "video"; q?: string; sessionId?: string }) => {
    const q = new URLSearchParams();
    if (opts?.kind) q.set("kind", opts.kind);
    if (opts?.q?.trim()) q.set("q", opts.q.trim());
    if (opts?.sessionId) q.set("sessionId", opts.sessionId);
    const qs = q.toString();
    return json<{ config: MediaConfig; items: MediaItem[]; jobs: MediaJob[] }>(
      `/api/media${qs ? `?${qs}` : ""}`
    );
  },
  uploadMediaImage: (dataUrl: string, filename?: string) =>
    json<{ item: MediaItem }>("/api/media/images/upload", {
      method: "POST",
      body: JSON.stringify({ dataUrl, filename }),
    }),
  uploadSessionMedia: (sessionId: string, dataUrl: string, filename?: string, title?: string) =>
    json<{ item: MediaItem }>(`/api/sessions/${encodeURIComponent(sessionId)}/media/upload`, {
      method: "POST",
      body: JSON.stringify({ dataUrl, filename, title }),
    }),
  generateImage: (body: Record<string, unknown>) =>
    json<{ job?: MediaJob; items?: MediaItem[] }>("/api/media/images/generate", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  editImage: (body: Record<string, unknown>) =>
    json<{ job?: MediaJob; items?: MediaItem[] }>("/api/media/images/edit", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  generateVideo: (body: Record<string, unknown>) =>
    json<{ job?: MediaJob; items?: MediaItem[] }>("/api/media/videos/generate", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  deleteMedia: (id: string) =>
    json<{ ok: true }>(`/api/media/${encodeURIComponent(id)}`, { method: "DELETE" }),

  // --- Experimental Semantic Context Framework ---

  semanticConfig: () => json<SemanticConfig>("/api/semantic/config"),
  saveSemanticConfig: (patch: Record<string, unknown>) =>
    json<SemanticConfig>("/api/semantic/config", { method: "PUT", body: JSON.stringify(patch) }),
  semanticTestEmbed: (override?: Record<string, unknown>) =>
    json<SemanticTestEmbedResult>("/api/semantic/test-embed", {
      method: "POST",
      body: JSON.stringify(override ?? {}),
    }),
  semanticStats: (workspace: string, sessionId?: string) =>
    json<SemanticStats>(
      `/api/semantic/stats?workspace=${encodeURIComponent(workspace)}` +
        (sessionId ? `&sessionId=${encodeURIComponent(sessionId)}` : "")
    ),
  semanticIndex: (workspace: string, force = false) =>
    json<SemanticStats>("/api/semantic/index", {
      method: "POST",
      body: JSON.stringify({ workspace, force }),
    }),
  semanticMap: (workspace: string, clusters = 8, sessionId?: string) =>
    json<SemanticMapResponse>("/api/semantic/map", {
      method: "POST",
      body: JSON.stringify({ workspace, clusters, ...(sessionId ? { sessionId } : {}) }),
    }),
  semanticSearch: (
    workspace: string,
    query: string,
    limit = 10,
    opts?: { sessionId?: string; kind?: string; includeMemory?: boolean }
  ) =>
    json<{ query: string; totalIndexed: number; embedProvider: string; hits: SemanticHit[] }>(
      "/api/semantic/search",
      {
        method: "POST",
        body: JSON.stringify({ workspace, query, limit, ...(opts ?? {}) }),
      }
    ),
  semanticNavigate: (workspace: string, opts: Record<string, unknown>) =>
    json<{
      mode: string;
      anchor?: SemanticHit;
      from?: SemanticHit;
      to?: SemanticHit;
      toward?: string[];
      away?: string[];
      hits?: SemanticHit[];
      outgoing?: SemanticHit[];
      incoming?: SemanticHit[];
    }>("/api/semantic/navigate", {
      method: "POST",
      body: JSON.stringify({ workspace, ...opts }),
    }),
  semanticExpand: (
    workspace: string,
    nodeIds: string[],
    level: "signature" | "skeleton" | "full" = "full",
    opts?: { sessionId?: string; startLine?: number; maxLines?: number }
  ) =>
    json<{
      level: string;
      nodes: SemanticExpandedNode[];
      missing: string[];
    }>("/api/semantic/expand", {
      method: "POST",
      body: JSON.stringify({ workspace, nodeIds, level, ...(opts ?? {}) }),
    }),
  semanticRecall: (workspace: string, sessionId: string, query = "", limit = 12) =>
    json<SemanticRecallResponse>("/api/semantic/recall", {
      method: "POST",
      body: JSON.stringify({ workspace, sessionId, query, limit }),
    }),
  semanticCompactions: (sessionId?: string) =>
    json<{ compactions: SemanticCompactionRecord[] }>(
      "/api/semantic/compactions" +
        (sessionId ? `?sessionId=${encodeURIComponent(sessionId)}` : "")
    ),

  // --- Workspace Files panel ---

  filesList: (sessionId: string, path = "") =>
    json<WorkspaceDirListing>(
      `/api/sessions/${encodeURIComponent(sessionId)}/files?path=${encodeURIComponent(path)}`
    ),
  fileRead: (sessionId: string, path: string) =>
    json<WorkspaceFileRead>(
      `/api/sessions/${encodeURIComponent(sessionId)}/file?path=${encodeURIComponent(path)}`
    ),
  fileWrite: (
    sessionId: string,
    path: string,
    content: string,
    opts?: { mtime?: number; create?: boolean }
  ) =>
    json<{ path: string; size: number; mtime: number }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/file?path=${encodeURIComponent(path)}`,
      { method: "PUT", body: JSON.stringify({ content, ...opts }) }
    ),
  folderCreate: (sessionId: string, parentPath: string, name: string) =>
    json<{ path: string }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/folder?path=${encodeURIComponent(parentPath)}`,
      { method: "POST", body: JSON.stringify({ name }) }
    ),
  fileRename: (sessionId: string, path: string, name: string) =>
    json<{ path: string }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/file?path=${encodeURIComponent(path)}`,
      { method: "PATCH", body: JSON.stringify({ name }) }
    ),
  fileUnsaved: (sessionId: string, path: string) =>
    json<{ unsaved: UnsavedGitWork | null }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/unsaved?path=${encodeURIComponent(path)}`
    ),
  fileDelete: (sessionId: string, path: string, discard = false) =>
    json<{ ok: true; path: string }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/file?path=${encodeURIComponent(path)}${discard ? "&discard=1" : ""}`,
      { method: "DELETE" }
    ),
  fileUploadRaw: async (sessionId: string, dirPath: string, relName: string, file: Blob) => {
    const res = await fetch(
      `/api/sessions/${encodeURIComponent(sessionId)}/upload?path=${encodeURIComponent(dirPath)}&name=${encodeURIComponent(relName)}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      }
    );
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as Record<string, any>;
      throw new ApiError(body.error || `HTTP ${res.status}`, res.status, body);
    }
    return res.json() as Promise<{ uploaded: string[]; errors: { path: string; error: string }[] }>;
  },
  fileUploadEmptyDirs: (sessionId: string, dirPath: string, emptyDirs: string[]) =>
    json<{ uploaded: string[]; errors: { path: string; error: string }[] }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/upload?path=${encodeURIComponent(dirPath)}`,
      { method: "POST", body: JSON.stringify({ files: [], emptyDirs }) }
    ),
  fileRawUrl: (sessionId: string, path: string, download = false) =>
    `/api/sessions/${encodeURIComponent(sessionId)}/file?path=${encodeURIComponent(path)}&${download ? "download=1" : "raw=1"}`,
  folderArchiveUrl: (sessionId: string, path = "") =>
    `/api/sessions/${encodeURIComponent(sessionId)}/archive?path=${encodeURIComponent(path)}`,

  // --- Git panel ---

  gitRepos: (sessionId: string) =>
    json<{ repos: GitRepoInfo[]; current: string }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/repos`
    ),
  gitInit: (sessionId: string, repo?: string) =>
    json<GitStatus>(`/api/sessions/${encodeURIComponent(sessionId)}/git/init`, {
      method: "POST",
      body: JSON.stringify({ repo }),
    }),
  gitStatus: (sessionId: string, repo?: string) =>
    json<GitStatus>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/status${repo ? `?repo=${encodeURIComponent(repo)}` : ""}`
    ),
  gitDiff: (
    sessionId: string,
    opts: { repo?: string; path?: string; staged?: boolean; commit?: string; base?: string; stash?: string }
  ) => {
    const q = new URLSearchParams();
    if (opts.repo) q.set("repo", opts.repo);
    if (opts.path) q.set("path", opts.path);
    if (opts.staged) q.set("staged", "1");
    if (opts.commit) q.set("commit", opts.commit);
    if (opts.base) q.set("base", opts.base);
    if (opts.stash) q.set("stash", opts.stash);
    return json<GitDiffResult>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/diff?${q.toString()}`
    );
  },
  gitStage: (sessionId: string, body: { repo?: string; paths?: string[]; all?: boolean }) =>
    json<GitStatus>(`/api/sessions/${encodeURIComponent(sessionId)}/git/stage`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  gitUnstage: (sessionId: string, body: { repo?: string; paths?: string[]; all?: boolean }) =>
    json<GitStatus>(`/api/sessions/${encodeURIComponent(sessionId)}/git/unstage`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  gitDiscard: (sessionId: string, body: { repo?: string; paths?: string[]; all?: boolean }) =>
    json<GitStatus>(`/api/sessions/${encodeURIComponent(sessionId)}/git/discard`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  gitCommit: (
    sessionId: string,
    body: { repo?: string; message: string; amend?: boolean; stageAll?: boolean }
  ) =>
    json<{ output: string; status: GitStatus }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/commit`,
      { method: "POST", body: JSON.stringify(body) }
    ),
  gitStash: (
    sessionId: string,
    body: { repo?: string; action: "push" | "apply" | "pop" | "drop"; ref?: string; message?: string }
  ) =>
    json<{ output: string; status: GitStatus }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/stash`,
      { method: "POST", body: JSON.stringify(body) }
    ),
  gitOperation: (sessionId: string, body: { repo?: string; action: "continue" | "abort" }) =>
    json<{ output: string; status: GitStatus }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/operation`,
      { method: "POST", body: JSON.stringify(body) }
    ),
  gitFetch: (sessionId: string, repo?: string) =>
    json<{ output: string; status: GitStatus }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/fetch`,
      { method: "POST", body: JSON.stringify({ repo }) }
    ),
  gitPull: (sessionId: string, repo?: string) =>
    json<{ output: string; status: GitStatus }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/pull`,
      { method: "POST", body: JSON.stringify({ repo }) }
    ),
  gitPush: (sessionId: string, repo?: string) =>
    json<{ output: string; status: GitStatus }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/push`,
      { method: "POST", body: JSON.stringify({ repo }) }
    ),
  gitLog: (sessionId: string, opts?: { repo?: string; limit?: number; skip?: number }) => {
    const q = new URLSearchParams();
    if (opts?.repo) q.set("repo", opts.repo);
    if (opts?.limit) q.set("limit", String(opts.limit));
    if (opts?.skip) q.set("skip", String(opts.skip));
    return json<{ commits: GitCommitSummary[]; more: boolean }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/log?${q.toString()}`
    );
  },
  gitCommitDetail: (sessionId: string, hash: string, repo?: string) =>
    json<GitCommitDetail>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/commit/${encodeURIComponent(hash)}${repo ? `?repo=${encodeURIComponent(repo)}` : ""}`
    ),
  gitCompare: (sessionId: string, opts?: { repo?: string; base?: string }) => {
    const q = new URLSearchParams();
    if (opts?.repo) q.set("repo", opts.repo);
    if (opts?.base) q.set("base", opts.base);
    return json<{ base: string; commits: GitCommitSummary[]; files: GitChangedFile[] }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/compare?${q.toString()}`
    );
  },
  gitBranches: (sessionId: string, repo?: string) =>
    json<GitBranchList>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/branches${repo ? `?repo=${encodeURIComponent(repo)}` : ""}`
    ),
  gitBranchAction: (
    sessionId: string,
    body: { repo?: string; action: "checkout" | "create" | "delete"; name: string; remote?: boolean; force?: boolean }
  ) =>
    json<{ branches: GitBranchList; status: GitStatus }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/branches`,
      { method: "POST", body: JSON.stringify(body) }
    ),
  gitPrs: (sessionId: string, opts?: { repo?: string; state?: string }) => {
    const q = new URLSearchParams();
    if (opts?.repo) q.set("repo", opts.repo);
    if (opts?.state) q.set("state", opts.state);
    return json<GitPrList>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/prs?${q.toString()}`
    );
  },
  gitPrDetail: (sessionId: string, number: number, repo?: string) =>
    json<{ pr: GitPrDetail }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/prs/${number}${repo ? `?repo=${encodeURIComponent(repo)}` : ""}`
    ),
  gitCreatePr: (
    sessionId: string,
    body: { repo?: string; title: string; body?: string; base?: string; draft?: boolean }
  ) =>
    json<{ url: string }>(`/api/sessions/${encodeURIComponent(sessionId)}/git/prs`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  gitPrAction: (
    sessionId: string,
    number: number,
    body: {
      repo?: string;
      action: "checkout" | "comment" | "approve" | "request-changes" | "merge";
      body?: string;
      method?: "squash" | "merge" | "rebase";
      deleteBranch?: boolean;
    }
  ) =>
    json<{ output: string; status: GitStatus }>(
      `/api/sessions/${encodeURIComponent(sessionId)}/git/prs/${number}/action`,
      { method: "POST", body: JSON.stringify(body) }
    ),

  abort: (id: string) => json<{ ok: true }>(`/api/sessions/${id}/abort`, { method: "POST" }),

  /** Cheap: never starts pi. Stats are null when the session is not live. */
  config: (id: string) => json<PiConfig>(`/api/sessions/${id}/config`),
  /** Starts pi if needed — only called when the model picker is opened. */
  models: (id: string) => json<PiConfig>(`/api/sessions/${id}/models`),
  modelsOverview: (opts?: { refresh?: boolean; sessionId?: string }) => {
    const qs = new URLSearchParams();
    if (opts?.refresh) qs.set("refresh", "1");
    if (opts?.sessionId) qs.set("sessionId", opts.sessionId);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return json<ModelsOverview>(`/api/models${suffix}`);
  },
  saveModelCredential: (provider: string, apiKey: string) =>
    json<{ ok: true; provider: string } & ModelsOverview>("/api/models/credentials", {
      method: "PUT",
      body: JSON.stringify({ provider, apiKey }),
    }),
  deleteModelCredential: (provider: string) =>
    json<{ ok: true; provider: string; removed: boolean } & ModelsOverview>(
      `/api/models/credentials?provider=${encodeURIComponent(provider)}`,
      { method: "DELETE" }
    ),
  saveCustomProvider: (
    provider: string,
    payload: {
      name?: string;
      baseUrl: string;
      api: string;
      apiKey?: string;
      clearApiKey?: boolean;
      authHeader?: boolean;
      models: CustomProviderModel[];
    }
  ) =>
    json<{ ok: true; provider: string } & ModelsOverview>("/api/models/providers", {
      method: "PUT",
      body: JSON.stringify({ provider, ...payload }),
    }),
  scanCustomProvider: (payload: {
    provider?: string;
    baseUrl: string;
    api: string;
    apiKey?: string;
    clearApiKey?: boolean;
    authHeader?: boolean;
  }) =>
    json<{ ok: true; models: CustomProviderModel[]; count: number; endpoint: string }>(
      "/api/models/providers/scan",
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),
  deleteCustomProvider: (provider: string) =>
    json<{ ok: true; provider: string; removed: boolean } & ModelsOverview>(
      `/api/models/providers?provider=${encodeURIComponent(provider)}`,
      { method: "DELETE" }
    ),
  setConfig: (id: string, patch: ConfigPatch) =>
    json<{ ok: true; applied: string[]; state: PiState }>(`/api/sessions/${id}/config`, {
      method: "POST",
      body: JSON.stringify(patch),
    }),
  compact: (id: string) =>
    json<{ ok: true }>(`/api/sessions/${id}/compact`, { method: "POST" }),

  commands: (id: string) => json<{ commands: PiCommand[] }>(`/api/sessions/${id}/commands`),
  piSettings: () => json<{ path: string; content: string }>("/api/pi-settings"),
  savePiSettings: (content: string) =>
    json<{ ok: true; path: string; note: string }>("/api/pi-settings", {
      method: "PUT",
      body: JSON.stringify({ content }),
    }),

  settings: () =>
    json<{
      /** What pi is launched with once every fallback is applied. */
      settings: GlobalSettings;
      /** Only the values the portal was explicitly given. */
      stored: Partial<GlobalSettings>;
      /** What an unset field falls back to: env, else pi's settings.json. */
      defaults: GlobalSettings;
      piSettingsPath: string;
      /** pi's own compaction tuning, which lives in its settings.json not ours. */
      compaction: CompactionSettings;
      compactionDefaults: CompactionSettings;
      leanContext?: boolean;
      leanStats?: LeanSkillsStats;
      contextWindows?: ContextWindowConfig;
      executor: string;
      workspaceRoot: string;
    }>("/api/settings"),
  saveSettings: (
    patch: Partial<GlobalSettings> & {
      keepRecentTokens?: number;
      leanContext?: boolean;
      defaultContextWindow?: number | null;
    }
  ) =>
    json<{
      settings: GlobalSettings;
      compaction: CompactionSettings;
      leanContext?: boolean;
      leanStats?: LeanSkillsStats;
      contextWindows?: ContextWindowConfig;
      /** How many open sessions took the new compaction settings. */
      refreshed: number;
      note: string;
    }>("/api/settings", {
      method: "PUT",
      body: JSON.stringify(patch),
    }),

  contextWindows: () => json<ContextWindowConfig>("/api/context-windows"),
  setModelContextWindow: (model: string, contextWindow: number) =>
    json<ContextWindowConfig>("/api/context-windows", {
      method: "PUT",
      body: JSON.stringify({ model, contextWindow }),
    }),
  deleteModelContextWindow: (model: string) =>
    json<ContextWindowConfig>(
      `/api/context-windows?model=${encodeURIComponent(model)}`,
      { method: "DELETE" }
    ),

  channels: () =>
    json<{
      channels: Channel[];
      kinds: ChannelKind[];
      broken: BrokenChannelPackage[];
      agentHome: string;
      channelsDir: string;
    }>("/api/channels"),
  installChannelPackage: (spec: string) =>
    json<{ ok: true; output: string }>("/api/channel-packages", {
      method: "POST",
      body: JSON.stringify({ spec }),
    }),
  removeChannelPackage: (name: string) =>
    json<{ ok: true }>(`/api/channel-packages/${encodeURIComponent(name)}`, {
      method: "DELETE",
    }),
  createChannel: (kind: string, name: string, config: Record<string, string>, agentId?: string) =>
    json<Channel>("/api/channels", {
      method: "POST",
      body: JSON.stringify({ kind, name, config, ...(agentId ? { agentId } : {}) }),
    }),
  updateChannel: (
    id: string,
    patch: {
      name?: string;
      enabled?: boolean;
      config?: Record<string, string>;
      instructions?: string;
      slug?: string;
      relayProgress?: boolean;
      relayTools?: boolean;
      agentId?: string;
    }
  ) =>
    json<Channel>(`/api/channels/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  deleteChannel: (id: string, alsoSessions = false) =>
    json<{ ok: true; stranded: number; deleted: number }>(
      `/api/channels/${id}${alsoSessions ? "?sessions=delete" : ""}`,
      { method: "DELETE" }
    ),

  extensions: () =>
    json<{ extensions: ExtensionInfo[]; settingsPath: string }>("/api/extensions"),
  setExtensionSetting: (key: string, value: unknown) =>
    json<{ ok: true }>("/api/extensions/settings", {
      method: "PUT",
      body: JSON.stringify({ key, value }),
    }),

  packages: () => json<{ output: string }>("/api/packages"),
  installPackage: (spec: string) =>
    json<{ ok: true; output: string }>("/api/packages", {
      method: "POST",
      body: JSON.stringify({ spec }),
    }),
  removePackage: (spec: string) =>
    json<{ ok: true; output: string }>("/api/packages", {
      method: "DELETE",
      body: JSON.stringify({ spec }),
    }),
  updatePackages: () =>
    json<{ ok: true; output: string }>("/api/packages/update", { method: "POST" }),

  updaterStatus: () => json<UpdaterStatus>("/api/updater/status"),
  checkUpdates: () => json<UpdaterStatus>("/api/updater/check", { method: "POST" }),
  saveUpdaterConfig: (patch: Partial<UpdaterConfig>) =>
    json<{ ok: true; config: UpdaterConfig; status: UpdaterStatus }>("/api/updater/config", {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  applyUpdate: (tag?: string) =>
    json<UpdaterStatus>("/api/updater/apply", {
      method: "POST",
      body: JSON.stringify(tag ? { tag } : {}),
    }),
  restartRunner: (force = false) =>
    json<{ ok: true; status: UpdaterStatus }>("/api/updater/restart-runner", {
      method: "POST",
      body: JSON.stringify({ force }),
    }),
};

export interface PiModel {
  id: string;
  name: string;
  provider: string;
  contextWindow?: number;
  maxTokens?: number;
  reasoning?: boolean;
  input?: string[];
  cost?: { input: number; output: number };
}

export interface CustomProviderModel {
  id: string;
  name?: string;
  reasoning?: boolean;
  contextWindow?: number;
  maxTokens?: number;
  input?: string[];
}

export interface CustomProviderConfig {
  name: string;
  baseUrl: string;
  api: string;
  authHeader: boolean;
  hasApiKey: boolean;
  apiKeyRef: string | null;
  models: CustomProviderModel[];
}

export interface ProviderOverview {
  id: string;
  name: string;
  source: "builtin" | "custom" | "extension";
  configured: boolean;
  authStatus: "oauth" | "api_key" | "env" | "adc" | "extension" | "no_auth" | "none";
  authDetail: string;
  envVars: string[];
  placeholder: string;
  hint: string;
  hasStoredCredential: boolean;
  storedCredentialType: string | null;
  oauthExpiresAt: number | null;
  oauthExpired: boolean;
  canSetApiKey: boolean;
  isDefault: boolean;
  modelCount: number;
  customConfig: CustomProviderConfig | null;
}

export interface ModelsOverview {
  providers: ProviderOverview[];
  models: PiModel[];
  liveDiscovered: boolean;
  discoveredFrom: string | null;
  discoveryError: string | null;
  defaults: {
    settings: GlobalSettings;
    stored: Partial<GlobalSettings>;
    defaults: GlobalSettings;
    piSettingsPath: string;
    piAuthPath: string;
    piModelsPath: string;
  };
}

export interface PiState {
  model: PiModel | null;
  thinkingLevel: string;
  autoCompactionEnabled?: boolean;
  messageCount?: number;
}

export interface PiConfig {
  /** False when pi is not running: model and effort are the stored ones. */
  live: boolean;
  error?: string;
  state: PiState;
  thinking: { levels: string[] };
  models: { models: PiModel[] };
  stats: null | {
    tokens: { input: number; output: number; total: number };
    cost: number;
    contextUsage?: { tokens: number; contextWindow: number; percent: number } | null;
    toolCalls: number;
    totalMessages: number;
  };
}

export interface ConfigPatch {
  provider?: string;
  modelId?: string;
  thinkingLevel?: string;
  autoCompaction?: boolean;
  autoRetry?: boolean;
}


export interface ChannelField {
  key: string;
  label: string;
  hint?: string;
  secret?: boolean;
  required?: boolean;
  placeholder?: string;
}

export interface ChannelKind {
  id: string;
  label: string;
  blurb: string;
  fields: ChannelField[];
  /** The package providing it — builtins ship with the portal. */
  packageName: string;
  version?: string;
  builtin: boolean;
  /** False if the package has no usable start(), so it can never run. */
  runnable: boolean;
}

/** A package that failed to load, reported rather than silently skipped. */
export interface BrokenChannelPackage {
  packageName: string;
  dir: string;
  builtin: boolean;
  error: string;
}

export interface Channel {
  id: string;
  /** Stable key the agent's conversations hang off. Survives delete + recreate. */
  slug: string;
  kind: string;
  name: string;
  enabled: boolean;
  /** Non-secret values only — secrets never leave the server. */
  config: Record<string, string>;
  /** Which secret fields have a value stored. */
  secretsSet: string[];
  /** Appended to the agent's system prompt for messages arriving here. */
  instructions: string;
  /** Relay what the agent says between tool calls, not just the final answer. */
  relayProgress: boolean;
  /** Relay the name of each tool as it runs. */
  relayTools: boolean;
  /** Which agent handles messages arriving on this channel. */
  agentId?: string;
  /** Conversations keyed to this channel's slug. */
  sessionCount: number;
  /** What the supervisor is doing with it right now. */
  state: "running" | "stopped" | "starting" | "error";
  error?: string;
  since?: string;
  log: { at: string; text: string }[];
  created_at: string;
  updated_at: string;
}

/** One setting an extension reads, recovered from its source by the server. */
export interface DetectedSetting {
  key: string;
  value: unknown;
  configured: boolean;
}

export interface ExtensionInfo {
  spec: string;
  name: string;
  path?: string;
  scope?: string;
  description?: string;
  homepage?: string;
  version?: string;
  settings: DetectedSetting[];
}

export interface GlobalSettings {
  provider: string;
  model: string;
  thinkingLevel: string;
}

export interface PiCommand {
  name: string;
  description?: string;
  source: "builtin" | "extension" | "prompt" | "skill" | string;
  /** Builtins only: "client" commands are handled here, not sent to pi. */
  where?: "server" | "client";
  sourceInfo?: { path?: string; scope?: string; origin?: string };
}

/** One MCP server as pi-mcp-adapter reads it. Unlisted keys are kept verbatim. */
export interface McpServerEntry {
  command?: string;
  args?: string[];
  env?: Record<string, string>;
  cwd?: string;
  url?: string;
  headers?: Record<string, string>;
  socket?: string;
  auth?: "oauth" | "bearer" | false;
  bearerToken?: string;
  bearerTokenEnv?: string;
  lifecycle?: "lazy" | "eager" | "keep-alive" | "lazy-keep-alive";
  idleTimeout?: number;
  requestTimeoutMs?: number;
  exposeResources?: boolean;
  directTools?: boolean | string[];
  includeTools?: string[];
  excludeTools?: string[];
  debug?: boolean;
  disabled?: boolean;
  [key: string]: unknown;
}

export type McpExposure = "deferred" | "codemode" | "direct" | "hidden";

export interface LazyToolConfig {
  limits: { tokens: number; tools: number };
  marks: Record<string, "lazy" | "direct">;
}

export interface LeanSkillsStats {
  skillsCount: number;
  fullChars: number;
  leanChars: number;
  savedTokens: number;
}

export interface ContextWindowConfig {
  defaultContextWindow: number | null;
  overrides: Record<string, number>;
}

export interface McpServerView {
  name: string;
  entry: McpServerEntry;
  transport: "stdio" | "http" | "socket" | "unknown";
  disabled: boolean;
  exposure?: McpExposure;
  description?: string;
}

export interface McpConfigView {
  path: string;
  exists: boolean;
  /** Without the adapter installed, nothing here is read by anything. */
  adapterInstalled: boolean;
  adapterSpec: string;
  servers: McpServerView[];
  settings: Record<string, unknown>;
  autoEnableCodemode?: boolean;
  lazy?: LazyToolConfig;
  raw: string;
  parseError: string | null;
}

/** A conversation a routine can report into. */
export interface ReportTarget {
  channel: string;
  target: string;
  label: string;
}

export interface ReportTo {
  channel: string;
  target: string;
}

/** Descending capability. "unknown" never reaches the agent at all. */
export type Role = "primary" | "colleague" | "guest" | "unknown";

export interface Person {
  key: string;
  name: string;
  role: Role;
  notes: string;
  first_seen: string;
  last_seen: string | null;
  announced_at: string | null;
}

/** An exception to what a non-primary role may run. */
export interface ToolRule {
  id: string;
  role: string;
  tool: string;
  pattern: string;
  /** Set when the rule is for one person rather than a whole role. */
  person_key: string | null;
  person_name: string | null;
  note: string;
  created_at: string;
}

/** One decision the guard made, for the audit view. */
export interface AuditEntry {
  id: number;
  at: string;
  kind: "refused" | "allowed-by-rule" | "allowed-by-approval" | "stranger" | "answered" | string;
  tool: string;
  subject: string;
  reason: string;
  person_key: string | null;
  person_name: string | null;
  session_id: string | null;
}

/** The agent's browser, and who may drive it. */
export interface BrowserStatus {
  running: boolean;
  /** Running with no password on its web UI. */
  unprotected: boolean;
  /** The MCP server wiring the agent to this browser, if any. */
  connectedAs: string | null;
  /** How and whether a browser can run here at all. */
  install: {
    available: boolean;
    mode?: "docker" | "local";
    image: boolean;
    container: "absent" | "stopped" | "running" | "unavailable";
    binary?: string | null;
    headless?: boolean;
    pulling: { active: boolean; line: string; error?: string };
  };
  config: { user: string; hasPassword: boolean };
  version: string | null;
  pages: { title: string; url: string }[];
  uiPort: string;
  allowlist: string;
  sessions: { id: string; title: string; kind: string }[];
  routines: { slug: string; name: string }[];
}

export interface UpdaterConfig {
  enabled: boolean;
  autoApply: boolean;
  intervalMinutes: number;
  includePrerelease: boolean;
  repo: string;
}

export interface UpdaterStatus {
  state: "idle" | "checking" | "updating" | "restarting" | "error";
  mode: "git" | "docker" | "notify";
  currentVersion: string;
  latestVersion: string | null;
  updateAvailable: boolean;
  availableTags: string[];
  runnerConnected: boolean;
  runnerVersion?: string | null;
  runnerOutdated?: boolean;
  liveUpdateSafe: boolean;
  activeSessions: number;
  busySessions?: number;
  lastCheckedAt: string | null;
  lastError: string | null;
  progress: string[];
  config: UpdaterConfig;
}

export type KanbanPriority = "" | "low" | "medium" | "high" | "urgent";

export type KanbanActor =
  | { kind: "person" }
  | { kind: "agent"; chat: { id: string; title: string; agentId?: string } };

export interface KanbanActivity {
  at: number;
  by: KanbanActor;
  did: "created" | "edited" | "moved" | "archived" | "restored" | "noted";
  column?: string;
  from?: string;
  to?: string;
  fields?: string[];
  note?: string;
}

export interface KanbanColumn {
  id: string;
  name: string;
}

export interface KanbanCard {
  id: string;
  boardId: string;
  title: string;
  description: string;
  labels: string[];
  assignee: string;
  priority: KanbanPriority;
  due: string | null;
  column: string;
  position: number;
  archived: boolean;
  sessionId: string | null;
  created: number;
  updated: number;
  activity: KanbanActivity[];
}

export interface KanbanBoard {
  id: string;
  name: string;
  description: string;
  workspace: string;
  version: number;
  created: number;
  updated: number;
  columns: KanbanColumn[];
  cards: KanbanCard[];
}

export interface KanbanBoardSummary {
  id: string;
  name: string;
  description: string;
  workspace: string;
  version: number;
  updated: number;
  columns: { id: string; name: string; cards: number }[];
  archived: number;
}

export interface KanbanBoardList {
  version: string;
  boards: KanbanBoardSummary[];
  chatBoardId?: string | null;
}

export interface WorkspaceEntry {
  name: string;
  type: "dir" | "file" | "link";
  link?: boolean;
  size: number;
  mtime: number;
}

export interface WorkspaceDirListing {
  path: string;
  root: string;
  entries: WorkspaceEntry[];
  truncated: boolean;
}

export interface WorkspaceFileRead {
  path: string;
  binary: boolean;
  tooLarge?: boolean;
  image?: boolean;
  size: number;
  mtime: number;
  content?: string;
}

export interface UnsavedGitWork {
  changed: number;
  unpushed: number;
  stashes: number;
}

export interface GitRepoInfo {
  path: string;
  name: string;
  branch: string;
  isRoot: boolean;
  uninitialized?: boolean;
}

export interface GitChangedFile {
  path: string;
  code: string;
  origPath?: string;
  untracked?: boolean;
}

export interface GitStash {
  ref: string;
  message: string;
  date: string;
}

export interface GitStatus {
  isRepo: boolean;
  repo: string;
  branch: string;
  detached: boolean;
  headShort: string;
  upstream: string;
  ahead: number;
  behind: number;
  hasRemote: boolean;
  state: "normal" | "merge" | "rebase" | "cherry-pick" | "revert";
  conflicts: GitChangedFile[];
  staged: GitChangedFile[];
  unstaged: GitChangedFile[];
  stashes: GitStash[];
  truncated?: boolean;
}

export interface GitDiffResult {
  diff: string;
  binary: boolean;
  truncated: boolean;
}

export interface GitCommitSummary {
  hash: string;
  short: string;
  subject: string;
  author: string;
  date: string;
  isMerge?: boolean;
}

export interface GitCommitDetail extends GitCommitSummary {
  body: string;
  email: string;
  files: GitChangedFile[];
}

export interface GitBranchList {
  local: {
    name: string;
    current: boolean;
    upstream: string;
    gone: boolean;
    track: string;
    short: string;
  }[];
  remote: { name: string; short: string }[];
}

export interface GitPrSummary {
  number: number;
  title: string;
  state: string;
  isDraft?: boolean;
  author?: { login?: string };
  headRefName: string;
  baseRefName: string;
  updatedAt?: string;
  url: string;
  reviewDecision?: string;
}

export interface GitPrList {
  available: boolean;
  reason?: string;
  prs: GitPrSummary[];
  currentPr?: GitPrSummary | null;
}

export interface GitPrDetail extends GitPrSummary {
  body?: string;
  mergeable?: string;
  comments?: { author?: { login?: string }; body: string; createdAt?: string }[];
  reviews?: { author?: { login?: string }; state: string; body?: string; submittedAt?: string }[];
  statusCheckRollup?: { name?: string; context?: string; status?: string; conclusion?: string; state?: string }[];
  files?: { path: string; additions: number; deletions: number }[];
}

export interface GuardRuleInfo {
  name: string;
  why: string;
}

export interface GuardState {
  running: boolean;
  sandbox: "on" | "off" | "unavailable";
  primary: boolean;
  approvalsTo: boolean;
  rules: GuardRuleInfo[];
  servers: { name: string; trusted: boolean; browser: boolean }[];
  routines: { id: string; name: string; exempt: string[] }[];
  allowlist: string;
  approvals: {
    id: string;
    sessionId: string;
    chat: string | null;
    tool: string;
    subject: string;
    expiresAt: string;
  }[];
  trusted: {
    sessionId: string;
    chat: string | null;
    results: {
      id: string;
      tool?: string;
      signals?: string[];
      excerpt?: string;
    }[];
  }[];
}

export interface QueuedPrompt {
  seq: number;
  message: string;
  deliver: "steer" | "followUp";
  voice?: boolean;
}

export interface SessionGuardState {
  tainted: boolean;
  trustedIds: string[];
}

export type SandboxAccess = "none" | "read" | "write";

export interface SandboxRule {
  path: string;
  access: SandboxAccess;
  note?: string;
}

export interface TrustedCommand {
  name: string;
  script: string;
}

export interface SandboxPolicy {
  enabled: boolean;
  rules: SandboxRule[];
  trusted: TrustedCommand[];
}

export interface SandboxReport {
  ok: boolean;
  done: string[];
  warnings: string[];
}

export interface AuthStatus {
  authRequired: boolean;
  authed: boolean;
  mode?: "none" | "password" | "setup";
  needsSetup?: boolean;
  passwordShort?: boolean;
  sso?: {
    enabled: boolean;
    only: boolean;
    name: string | null;
  };
}

export interface SsoInput {
  issuer: string;
  clientId: string;
  clientSecret?: string | null;
  redirectUrl: string;
  scopes: string;
  name: string;
  endSession: boolean;
}

export interface SsoState {
  enabled: boolean;
  only: boolean;
  mode: string;
  callbackPath: string;
  settings: {
    issuer: string;
    clientId: string;
    hasSecret: boolean;
    redirectUrl: string;
    scopes: string;
    name: string;
    endSession: boolean;
  } | null;
}

export type LogLevel = "debug" | "info" | "warn" | "error";

export interface LogLine {
  id: number;
  at: string;
  level: LogLevel;
  text: string;
}

export interface LogsResponse {
  boot: string;
  level: string;
  keep: number;
  chars: number;
  last: number;
  gap: boolean;
  lines: LogLine[];
}

export interface BackupInfo {
  name: string;
  size: number;
  createdAt: string;
}

export interface DocSummary {
  id: string;
  folder: string;
  filename: string;
  title: string;
  revision: number;
  updatedBy: string;
  openThreads: number;
  createdAt: string;
  updatedAt: string;
}

export interface DocFolder {
  path: string;
  name: string;
  kind: "agent" | "project" | string;
  documents: DocSummary[];
}

export interface DocRevisionSummary {
  revision: number;
  title: string;
  author: string;
  note: string;
  createdAt: string;
}

export interface DocComment {
  id: string;
  author: string;
  body: string;
  edited: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface DocThread {
  id: string;
  docId: string;
  quote: string;
  resolved: boolean;
  createdAt: string;
  updatedAt: string;
  comments: DocComment[];
}

export interface DocDetail {
  id: string;
  folder: string;
  filename: string;
  title: string;
  revision: number;
  updatedBy: string;
  createdAt: string;
  updatedAt: string;
  markdown: string;
  revisions: DocRevisionSummary[];
  threads: DocThread[];
}
export interface MediaConfig {
  imageReady: boolean;
  editReady: boolean;
  videoReady: boolean;
  image: {
    enabled: boolean;
    baseUrl: string;
    hasApiKey: boolean;
    model: string;
    defaultSize: string;
    outputFormat: "png" | "jpeg" | "webp";
    compression: number;
    sdCppExtra: boolean;
    timeoutSeconds: number;
    editBaseUrl: string;
    hasEditApiKey: boolean;
    editModel: string;
  };
  video: {
    enabled: boolean;
    baseUrl: string;
    hasApiKey: boolean;
    model: string;
    defaultSize: string;
    defaultFrames: number;
    defaultFps: number;
    timeoutSeconds: number;
  };
}

export interface PromptAttachment {
  id: string;
  kind: "image" | "video";
  filename: string;
  mime: string;
  url: string;
  relPath?: string | null;
  title?: string;
  sizeBytes?: number;
}

export interface MediaItem {
  id: string;
  kind: "image" | "video";
  filename: string;
  mime: string;
  sizeBytes: number;
  prompt: string;
  title: string;
  model: string;
  params: Record<string, unknown>;
  sessionId: string | null;
  workspace: string | null;
  relPath: string | null;
  url: string;
  createdAt: string;
}

export interface MediaJob {
  id: string;
  kind: "image" | "video";
  prompt: string;
  status: "running" | "done" | "error";
  startedAt: string;
  finishedAt?: string;
  error: string | null;
  itemIds: string[];
}

export interface SemanticConfig {
  embedBaseUrl: string;
  hasEmbedApiKey: boolean;
  embedModel: string;
  timeoutSeconds: number;
  localDim: number;
  semanticCompactionAllModes: boolean;
  autoIndexOnQuery: boolean;
  activeProvider: string;
}

export interface SemanticTestEmbedResult {
  ok: boolean;
  mode: "local" | "remote";
  provider: string;
  dim: number;
  latencyMs: number;
  endpoint?: string;
  model?: string;
  message?: string;
  error?: string;
}

export interface SemanticStats {
  workspace: string;
  files: number;
  nodes: number;
  byKind: Record<string, number>;
  edges: number;
  memoryNodes: number;
  embedProvider: string;
  embedDim: number;
  reindexedFiles?: number;
  deletedFiles?: number;
}

export interface SemanticHit {
  id: string;
  kind: string;
  name: string;
  filePath: string;
  lines: [number, number];
  tokensEst: number;
  score: number;
  signature: string;
  inEdges: number;
  outEdges: number;
  relation?: string;
  simFrom?: number;
  simTo?: number;
}

export interface SemanticPoint {
  id: string;
  kind: string;
  name: string;
  filePath: string;
  lines: [number, number];
  signature: string;
  cluster: string;
  x: number;
  y: number;
}

export interface SemanticGraphEdge {
  src: string;
  dst: string;
  relation: string;
}

export interface SemanticMapResponse {
  workspace: string;
  stats: SemanticStats;
  clusters: {
    cluster: string;
    label: string;
    primaryDir: string;
    nodeCount: number;
    cohesion: number;
    cx?: number;
    cy?: number;
    representatives: { id: string; kind: string; name: string; filePath: string; lines: [number, number]; signature: string }[];
  }[];
  memoryAnchors: { id: string; name: string; signature: string; tokensEst: number }[];
  points?: SemanticPoint[];
  graphEdges?: SemanticGraphEdge[];
}

export interface SemanticExpandedNode {
  id: string;
  kind: string;
  name: string;
  filePath: string;
  lines: [number, number];
  shownRange?: [number, number];
  totalLines?: number;
  hasMore?: boolean;
  nextStartLine?: number;
  level: string;
  text: string;
  tokensEst: number;
}

export interface SemanticCompactionRecord {
  id: string;
  session_id: string;
  workspace: string;
  seq: number;
  summary_md: string;
  working_set_json: string;
  turn_node_ids_json: string;
  workingSet?: { id: string; kind: string; name: string; filePath: string; lines: [number, number]; signature: string }[];
  turnNodeIds?: string[];
  tokens_before: number;
  created_at: string;
}

export interface SemanticRecallResponse {
  sessionId: string;
  query: string;
  compactions: { id: string; seq: number; tokens_before: number; created_at: string }[];
  turns: {
    id: string;
    name: string;
    compactionSeq: number;
    score: number;
    signature: string;
    skeleton: string;
    tokensEst: number;
    linkedSymbols: { id: string; kind: string; name: string; filePath: string; lines: [number, number] }[];
  }[];
}

export interface SandboxState {
  policy: SandboxPolicy;
  defaults: SandboxPolicy;
  available: boolean;
  reason: string | null;
  trustedDir: string;
  secretsDir: string;
  binDir: string;
  lastReport: SandboxReport | null;
}


