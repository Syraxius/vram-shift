import type { Board } from "./main";

const phaseNames = {
  waiting: "Waiting",
  recovering: "Recovering",
  intervention: "Needs attention",
  recovered: "Recovered",
  notice: "Notice",
};
type RecoveryEvent = {
  scope: string;
  code: string;
  sequence: number;
  phase: keyof typeof phaseNames;
};
export type Recovery = {
  blocked: boolean;
  live_pids: number[];
  active?: Record<string, RecoveryEvent>;
  events?: RecoveryEvent[];
};

const messages: Record<string, string> = {
  scheduler_offline:
    "Reconnecting the scheduler. Existing GPU assignments stay in place.",
  scheduler_restarted: "Scheduler reconnected to the running apps.",
  safe_point: "Waiting for a safe point to pause this app.",
  memory_pressure: "Waiting for memory to become available.",
  restore_deferred: "Restore deferred. The app remains parked.",
  verification_repaired:
    "Copied the affected data again and verified it before resuming.",
  backing_unavailable:
    "Waiting for the original model file. Check the drive connection.",
  unsupported_path: "This CUDA operation needs to finish before switching.",
  restore_unconfirmed:
    "Restore could not be confirmed. This GPU group is reserved. Check the app before restarting.",
  checkpoint_unconfirmed:
    "Checkpoint could not be confirmed. Check the app before restarting.",
  transfer_failed:
    "Transfer stopped. Check saved outputs before restarting the app.",
  worker_exited:
    "App exited. Check its latest output before starting another job.",
  status_unavailable:
    "Waiting to save session status. Check the profile folder.",
  status_recovered: "Status updates resumed.",
  mailbox_unavailable:
    "Commands are delayed. Check app status before retrying.",
  mailbox_recovered: "Command channel restored.",
  invalid_request: "Ignored an unreadable command.",
  stopped: "App stopped.",
  resumed: "App resumed.",
  parked: "App parked safely.",
  restarted: "App started in a new process. Check any unfinished jobs.",
};

export function RecoveryLog({
  board,
  show,
}: {
  board: Board;
  show?: (tab: string) => void;
}) {
  const entries = show
    ? Object.values(board.recovery?.active ?? {}).sort(
        (a, b) =>
          Number(b.phase === "intervention") -
            Number(a.phase === "intervention") || b.sequence - a.sequence,
      )
    : [...(board.recovery?.events ?? [])].reverse();
  if (!entries.length) return null;
  function name(e: RecoveryEvent) {
    if (e.scope.startsWith("app:"))
      return (
        board.rows.find((r) => r.app.Id === e.scope.slice(4))?.app.Name ??
        "Closed app"
      );
    return e.scope === "scheduler" ? "Scheduler" : "Controller";
  }
  const current = entries[0];
  if (show)
    return (
      <aside
        className="recovery-summary"
        role={current.phase === "intervention" ? "alert" : "status"}
      >
        <span>
          <strong>{name(current)}</strong> ·{" "}
          {messages[current.code] ?? phaseNames[current.phase]}
        </span>
        <button onClick={() => show("Activity")}>
          View activity{entries.length > 1 ? " (" + entries.length + ")" : ""}
        </button>
      </aside>
    );
  return (
    <section className="recovery-log" aria-label="Recovery history">
      <h2>Recovery history</h2>
      {entries.map((e) => (
        <div key={e.sequence} className="recovery-item">
          <strong>{name(e)}</strong>
          <span>{messages[e.code] ?? "Check the app status."}</span>
          <b data-phase={e.phase}>{phaseNames[e.phase]}</b>
        </div>
      ))}
    </section>
  );
}
