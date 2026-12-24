import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import "./style.css";
import { Automatic, states, type AutoState } from "./automatic";
import { RecoveryLog, type Recovery } from "./recovery";
import { Hardware, gib } from "./hardware";

type GpuCheck = {
  status: "running" | "passed" | "failed" | "interrupted";
  completed: number;
  bytes: number;
  switches: number;
  workers: number;
  checked_at: number;
};
type Card = {
  uuid: string;
  device: string;
  total: number;
  free: number;
  usage: number;
};
export type Board = {
  automatic?: AutoState;
  gpu_check?: GpuCheck | null;
  lab?: { state: string };
  platform: string;
  active_pids: Record<string, number>;
  warning: string;
  recovery?: Recovery;
  device: {
    device?: string;
    cards?: Card[];
    driver?: string;
    free?: number;
    total?: number;
    ram?: number;
    usage?: number;
  };
  events: {
    row: string;
    kind?: string;
    action?: string;
    epoch: number;
    ms: number;
    mib?: number;
    at?: string;
  }[];
};
function operation<T>(op: string, args: object = {}) {
  return invoke<T>("operation", { request: { op, ...args } });
}

function Mark({ state }: { state: "done" | "current" | "missing" | "failed" }) {
  return (
    <span aria-hidden="true" className={"mark " + state}>
      {(state === "done" || state === "failed") && (
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.6"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path
            d={
              state === "done"
                ? "M5 12.5 10 17.5 19.5 7"
                : "M6 6 18 18 M18 6 6 18"
            }
          />
        </svg>
      )}
    </span>
  );
}

function Diagnostics({
  board,
  busy,
  blocked,
  retry,
  goHome,
}: {
  board: Board;
  busy: boolean;
  blocked: string;
  retry: () => void;
  goHome: () => void;
}) {
  const result = board.gpu_check;
  const passed = !busy && result?.status === "passed";
  const failed =
    !busy && (result?.status === "failed" || result?.status === "interrupted");
  const completed = result?.completed ?? 0;
  const steps = [
    "Verify the installed files and scheduling policy",
    "Check the NVIDIA driver and available memory",
    "Start three CUDA workers with separate test data",
    "Switch GPU ownership and restore each worker",
    board.platform === "Linux"
      ? "Compare GPU results with the CPU reference"
      : "Compare every restored byte with the original data",
  ];
  return (
    <section className="diagnostics" aria-label="GPU diagnostics">
      <div className="check-heading" aria-live="polite">
        <Mark
          state={
            busy ? "current" : passed ? "done" : failed ? "failed" : "missing"
          }
        />
        <div>
          <h2>
            {busy
              ? "Checking GPU sharing…"
              : passed
                ? "GPU sharing check passed"
                : failed
                  ? result?.status === "interrupted"
                    ? "Check interrupted"
                    : "Check didn’t finish"
                  : "Check GPU sharing"}
          </h2>
          <p>
            {(board.device.cards?.length ?? 0) > 1
              ? board.device.cards!.length + " NVIDIA GPUs"
              : (board.device.device ?? "NVIDIA GPU")}
            {board.device.driver && " · Driver " + board.device.driver}
          </p>
        </div>
        {passed && result && (
          <strong>
            {result.switches} switches · {Math.round(result.bytes / 1048576)}{" "}
            MiB verified
          </strong>
        )}
      </div>
      <Hardware board={board} checking={busy} />
      <ol>
        {steps.map((label, i) => {
          const state =
            i < completed
              ? "done"
              : i !== completed
                ? "missing"
                : busy
                  ? "current"
                  : failed
                    ? "failed"
                    : "missing";
          const caption = {
            done: "Passed",
            missing: "Waiting",
            current: "Checking",
            failed: "Stopped",
          }[state];
          return (
            <li key={label} className={state}>
              <Mark state={state} />
              {label}
              <small>{caption}</small>
            </li>
          );
        })}
      </ol>
      <div className="check-actions">
        <p>
          {blocked ||
            (passed && result
              ? "Checked " +
                new Date(result.checked_at * 1000).toLocaleString() +
                (board.automatic?.enabled ? ". Automatic sharing is on." : ".")
              : failed
                ? "Fix the issue and retry. The other tabs unlock when this check passes."
                : board.automatic?.needs_setup
                  ? "Automatic sharing turns on after this check passes. No models or downloads needed."
                  : "The other tabs unlock when this check passes.")}
        </p>
        <button
          className={passed ? "" : "primary"}
          disabled={busy || !!blocked}
          onClick={retry}
        >
          {busy
            ? "Checking…"
            : passed
              ? "Run again"
              : failed
                ? "Retry check"
                : "Check GPU"}
        </button>
        {passed && (
          <button className="primary" onClick={goHome}>
            View applications
          </button>
        )}
      </div>
    </section>
  );
}

function Dashboard() {
  const [board, update] = useState<Board>(),
    [selected, view] = useState("Applications");
  const [error, fail] = useState(""),
    [note, tell] = useState("");
  const [saving, setSaving] = useState(false);
  const [checking, setChecking] = useState(false);
  async function checkGpu(firstUse = false) {
    setChecking(true);
    fail("");
    tell("");
    update((current) => current && { ...current, gpu_check: null });
    try {
      await operation<GpuCheck>("check_gpu", { first_use: firstUse });
    } catch (e) {
      fail(String(e));
    } finally {
      await refresh();
      setChecking(false);
    }
  }
  const sequence = useRef(0),
    first = useRef(true),
    completing = useRef(false),
    attempted = useRef(false);
  const previous = useRef<AutoState["apps"]>([]);
  const [activity, record] = useState<
    { pid: number; name: string; state: string; turns: number; time: string }[]
  >([]);
  async function refresh() {
    if (completing.current) return;
    const id = ++sequence.current;
    try {
      const data = await operation<Board>("dashboard");
      if (id !== sequence.current) return;
      // A matching CLI check also counts. Avoid modifying preferences during
      // installation, read-only polling, a failed check or a scoped trial.
      if (
        data.gpu_check?.status === "passed" &&
        data.automatic?.needs_setup &&
        !attempted.current
      ) {
        completing.current = true;
        attempted.current = true;
        try {
          data.automatic = await operation<AutoState>("complete_setup");
        } catch (e) {
          fail("Automatic sharing is off. " + String(e));
        } finally {
          completing.current = false;
        }
      }
      update(data);
      if (data.automatic && !data.automatic.error) {
        const apps = data.automatic.apps;
        const before = previous.current;
        const changes = apps.filter(
          (a) =>
            !before.some(
              (b) =>
                a.pid === b.pid &&
                a.name === b.name &&
                a.state === b.state &&
                a.turns === b.turns,
            ),
        );
        const ended = before
          .filter(
            (a) => !apps.some((b) => a.pid === b.pid && a.name === b.name),
          )
          .map((a) => ({ ...a, state: "exited" }));
        if (changes.length || ended.length) {
          const time = new Date().toLocaleTimeString();
          const events = [...changes, ...ended].map((a) => ({ ...a, time }));
          record((old) => [...events, ...old].slice(0, 32));
        }
        previous.current = apps;
      }
      if (first.current) {
        first.current = false;
        void invoke("ready", { ok: true });
        if (data.gpu_check?.status !== "passed") {
          if (!document.hidden) view("Diagnostics");
          if (
            !data.gpu_check &&
            !labActive(data) &&
            !data.automatic?.apps?.length &&
            Object.keys(data.active_pids).length === 0
          )
            void checkGpu(true);
        }
      }
    } catch (e) {
      fail(String(e));
      if (first.current) {
        first.current = false;
        void invoke("ready", { ok: false });
      }
    }
  }
  function labActive(data?: Board) {
    return ["Running", "Waiting for GPU"].includes(data?.lab?.state ?? "");
  }
  const testing = checking || board?.gpu_check?.status === "running";
  const locked = testing || board?.gpu_check?.status !== "passed";
  const tab = board && locked ? "Diagnostics" : selected;
  useEffect(() => {
    const stop = listen("tray-open", () => {
      view("Applications");
      window.scrollTo(0, 0);
    });
    return () => {
      void stop.then((unlisten) => unlisten());
    };
  }, []);
  useEffect(() => {
    if (!checking) void refresh();
    const t = setInterval(refresh, checking ? 600 : 2600);
    return () => clearInterval(t);
  }, [checking]);
  const device = board?.device,
    linux = board?.platform === "Linux",
    active = Object.keys(board?.active_pids ?? {}).length;
  const blocked = labActive(board)
    ? "A GPU benchmark is active. Wait for it to finish."
    : board?.automatic?.apps?.length
      ? "Close automatic CUDA apps before checking GPU sharing."
      : active
        ? "Stop running apps before checking GPU sharing."
        : "";
  return (
    <>
      <header>
        <img width="40" height="40" alt="" src="/mark.svg" />
        <h1>
          VRAMShift <span className="product-name">Unified Memory</span>
        </h1>
        <small>ALPHA</small>
        <span />
        {device?.cards && device.cards.length > 1 ? (
          <div
            className="meter"
            title={device.cards
              .map((c) => c.device + " · " + gib(c.free) + " free")
              .join("\n")}
          >
            <div>
              {device.cards.length} GPUs <b>Free VRAM</b>
            </div>
            <div className="card-usage">
              {device.cards.slice(0, 3).map((c) => (
                <span key={c.uuid}>{gib(c.free)}</span>
              ))}
              {device.cards.length > 3 && "…"}
            </div>
          </div>
        ) : (
          <div className="meter">
            <div>
              Free VRAM <b>{gib(device?.free)}</b>
            </div>
            <progress
              aria-label="Available GPU memory"
              value={device?.free ?? 0}
              max={device?.total || 1}
            />
          </div>
        )}
      </header>
      <main>
        <nav>
          {["Applications", "Activity", "Diagnostics"].map((v) => (
            <button
              key={v}
              aria-pressed={tab === v}
              disabled={locked && v !== "Diagnostics"}
              onClick={() => view(v)}
            >
              {v}
            </button>
          ))}
          <span />
          {tab === "Diagnostics" && (
            <button
              disabled={!board || testing}
              onClick={() => {
                fail("");
                tell("");
                operation<string>("export")
                  .then((path) => tell("Local report saved to " + path))
                  .catch((e) => fail(String(e)));
              }}
            >
              Export diagnostics
            </button>
          )}
        </nav>
        {board && !locked && tab !== "Activity" && (
          <RecoveryLog board={board} show={view} />
        )}
        {(error || board?.warning || note) && (
          <aside role={error ? "alert" : "status"}>
            {error || board?.warning || note}
            <button
              aria-label="Dismiss"
              onClick={() => {
                fail("");
                tell("");
              }}
            >
              ×
            </button>
          </aside>
        )}
        {!board ? (
          <p>Connecting to the local controller…</p>
        ) : tab === "Applications" && board.automatic ? (
          <Automatic
            state={board.automatic}
            linux={linux}
            busy={testing || saving}
            act={async (args) => {
              setSaving(true);
              fail("");
              tell("");
              try {
                await operation("auto", { args });
                await refresh();
                return true;
              } catch (e) {
                fail(String(e));
                return false;
              } finally {
                setSaving(false);
              }
            }}
          />
        ) : tab === "Diagnostics" ? (
          <Diagnostics
            board={board}
            busy={testing}
            blocked={blocked}
            retry={() => checkGpu()}
            goHome={() => view("Applications")}
          />
        ) : tab === "Activity" ? (
          <>
            <RecoveryLog board={board} />
            <section className="history">
              <h2>Recent CUDA activity</h2>
              {!activity.length && (
                <p>Process changes will appear here while the tray is open.</p>
              )}
              {activity.map((a, i) => (
                <div className="auto-line auto-app" key={i}>
                  <div>
                    <b>{a.name}</b>
                    <small>PID {a.pid}</small>
                  </div>
                  <div>{states[a.state]}</div>
                  <time>{a.time}</time>
                </div>
              ))}
            </section>
            {board.events.length > 0 && (
              <section>
                <h2>CLI transfers</h2>
                {[...board.events].reverse().map((e, i) => (
                  <div key={i} className="event">
                    <small>{e.at || "Turn " + e.epoch}</small>
                    <b>
                      {board.active_pids[e.row]
                        ? "PID " + board.active_pids[e.row]
                        : "Closed app"}
                    </b>
                    <span>{e.action || e.kind}</span>
                    <span>{e.mib != null ? gib(e.mib) : ""}</span>
                    <b>{Math.round(e.ms)} ms</b>
                  </div>
                ))}
              </section>
            )}
          </>
        ) : (
          <aside role="alert">
            Automatic sharing requires the matching desktop controller.
          </aside>
        )}
        <footer>
          <span>
            {board?.automatic?.enabled
              ? "Automatic sharing on"
              : "Automatic sharing off"}
            {active > 0 && " · " + active + " running via CLI"}
          </span>
          <span>
            {linux ? "Linux" : "Windows"} · {gib(device?.ram)} RAM free
          </span>
        </footer>
      </main>
    </>
  );
}

createRoot(document.getElementById("root")!).render(<Dashboard />);
