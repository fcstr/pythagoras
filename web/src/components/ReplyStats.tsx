import type { ReplyStats } from "../transcript";

const fmtNum = (n: number, maxFrac = 0) =>
  n.toLocaleString(undefined, { maximumFractionDigits: maxFrac });

const fmtSpeed = (perSecond: number) => fmtNum(perSecond, perSecond < 100 ? 1 : 0);
const fmtSec = (ms: number) => fmtNum(ms / 1000, ms < 10_000 ? 2 : 1);

/**
 * Compact token/speed summary beside an assistant reply's Copy button,
 * with detailed breakdown in the tooltip.
 */
export function ReplyStatsLine({ stats }: { stats: ReplyStats }) {
  const parts: string[] = [];
  if (stats.outputPerSecond !== undefined) {
    parts.push(`${fmtSpeed(stats.outputPerSecond)} t/s`);
  }
  if (stats.promptPerSecond !== undefined) {
    parts.push(`prefill ${fmtSpeed(stats.promptPerSecond)} t/s`);
  }
  if (stats.input !== undefined) {
    parts.push(`${fmtNum(stats.input)} in`);
  }
  if (stats.output !== undefined) {
    parts.push(`${fmtNum(stats.output)} out`);
  }
  if (parts.length === 0) return null;

  const details = [
    stats.input !== undefined ? `Prompt: ${fmtNum(stats.input)} tokens` : "",
    stats.cached ? `${fmtNum(stats.cached)} of them from cache` : "",
    stats.read !== undefined && stats.promptMs !== undefined
      ? `${fmtNum(stats.read)} read in ${fmtSec(stats.promptMs)} s`
      : "",
    stats.output !== undefined
      ? stats.outputMs !== undefined
        ? `Answer: ${fmtNum(stats.output)} tokens in ${fmtSec(stats.outputMs)} s`
        : `Answer: ${fmtNum(stats.output)} tokens`
      : "",
    stats.draft
      ? `Draft: ${fmtNum(stats.draft.accepted)} of ${fmtNum(stats.draft.tokens)} tokens kept`
      : "",
  ]
    .filter(Boolean)
    .join("\n");

  return (
    <span
      className="select-none text-[11px] tabular-nums text-fg-faint"
      title={details || undefined}
    >
      {parts.join(" · ")}
    </span>
  );
}
