import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { invoke } from "@tauri-apps/api/core";
import "./style.css";
import { RecoveryLog, type Recovery } from "./recovery";
import { Compatibility, gib } from "./compatibility";

const blank = {
  Id: "",
  Name: "",
  File: "",
  Folder: "",
  Arguments: "",
  Rank: "2",
  Adapter: "cuda",
  Variables: "",
  BudgetMiB: "0",
  Standalone: "false",
  AutoPin: "false",
  Url: "",
  CopyUrl: "false",
};
type Preset = typeof blank & { LinuxPreempt?: string; Exclusive?: string };
type Row = {
  app: Preset;
  status: string;
  port: number;
  owner: boolean;
  instance?: {
    token: string;
    gpu_uuids?: string[];
    pid: number;
    tracked?: number;
    snapshot?: number;
    adapter: string;
  };
};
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
  basaltHost?: string;
  gpu_check?: GpuCheck | null;
  lab?: { state: string };
  revision: string;
  platform: string;
  rows: Row[];
  warning: string;
  recovery?: Recovery;
  adaptive?: { mode: "concurrent" | "draining" | "exclusive" };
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
const priority = ["", "Low", "Normal", "High"];
function operation<T>(op: string, args: object = {}) {
  return invoke<T>("operation", { request: { op, ...args } });
}

const maskLine = /^\s*CUDA_VISIBLE_DEVICES\s*=/i;
const managedFlag = "VRAMSHIFT_CHECKPOINT=managed";
const directFlag = "GGML_CUDA_ENABLE_UNIFIED_MEMORY=1";
const memoryFlag = (app: Preset) =>
  app.Standalone === "true" ? directFlag : managedFlag;

function memoryVariables(app: Preset, enabled: boolean) {
  const lines = app.Variables.split(/\r?\n/).filter(
    (v) => v.trim() !== managedFlag && v.trim() !== directFlag,
  );
  if (enabled) lines.push(memoryFlag(app));
  return lines.join("\n").replace(/^\n+/, "");
}

function GpuOrder({
  cards,
  variables,
  update,
}: {
  cards: Card[];
  variables: string;
  update: (v: string) => void;
}) {
  const lines = variables.split(/\r?\n/);
  const raw = lines
    .find((s) => maskLine.test(s))
    ?.split("=")[1]
    ?.trim();
  const order = raw ? raw.split(",") : [];
  const manual = order.some((id) => !cards.some((card) => card.uuid === id));
  function choose(ids: string[]) {
    const other = lines.filter((s) => !maskLine.test(s));
    if (ids.length) other.push("CUDA_VISIBLE_DEVICES=" + ids.join(","));
    update(other.join("\n").replace(/^\n+/, ""));
  }
  return (
    <fieldset className="gpu-order">
      <legend>GPU order</legend>
      <p>
        {manual
          ? "Custom device list in Environment variables. Reset to choose cards here."
          : order.length
            ? "The app sees these cards in the order you select them."
            : "Use all visible GPUs in CUDA order. Select cards to limit this app."}
      </p>
      {cards.map((card) => {
        const index = order.indexOf(card.uuid);
        return (
          <label key={card.uuid} title={card.uuid}>
            <input
              type="checkbox"
              disabled={manual}
              checked={index >= 0}
              onChange={() =>
                choose(
                  index < 0
                    ? [...order, card.uuid]
                    : order.filter((id) => id !== card.uuid),
                )
              }
            />
            <span>
              {card.device} · {gib(card.total)} · {card.uuid.slice(-6)}
            </span>
            {index >= 0 && <b>CUDA {index}</b>}
          </label>
        );
      })}
      {order.length > 0 && (
        <button type="button" className="link" onClick={() => choose([])}>
          Reset to CUDA order
        </button>
      )}
    </fieldset>
  );
}

function Editor({
  initial,
  cards,
  linux,
  save,
  remove,
  cancel,
  busy,
  error,
}: {
  initial: Preset;
  cards: Card[];
  linux: boolean;
  save: (p: Preset) => void;
  remove: () => void;
  cancel: () => void;
  busy: boolean;
  error: string;
}) {
  const [app, set] = useState(initial),
    [confirm, ask] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const peakKey = "VRAMSHIFT_WORKING_SET_MIB=";
  const envLines = (app.Variables || "").split(/\r?\n/);
  const peak =
    envLines.find((s) => s.startsWith(peakKey))?.slice(peakKey.length) ?? "";
  const canPage = linux && app.Adapter === "llama" && cards.length <= 1;
  const paging = app.Variables.split(/\r?\n/).some(
    (v) => v.trim() === memoryFlag(app),
  );
  const customMemory =
    /^\s*(VRAMSHIFT_CHECKPOINT|VRAMSHIFT_BACKING_FILE|GGML_CUDA_ENABLE_UNIFIED_MEMORY)\s*=/im.test(
      memoryVariables(app, false),
    );
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  const change = (key: keyof Preset, value: string) =>
    set((p) => {
      const next = { ...p, [key]: value };
      if (canPage && paging && (key === "Standalone" || key === "Adapter"))
        next.Variables = memoryVariables(next, next.Adapter === "llama");
      if (key === "Standalone" && next.Standalone === "true" && linux && peak) {
        next.Variables = next.Variables.split(/\r?\n/)
          .filter((v) => !v.startsWith(peakKey))
          .join("\n");
      }
      if (next.Adapter !== "comfy" || next.Standalone !== "false")
        delete next.LinuxPreempt;
      return next;
    });
  const field = (key: keyof Preset) => ({
    value: app[key],
    onChange: (e: { target: { value: string } }) => change(key, e.target.value),
  });
  const toggle = (key: keyof Preset) => ({
    type: "checkbox",
    checked: app[key] === "true",
    onChange: () => change(key, app[key] === "true" ? "false" : "true"),
  });
  async function browse(key: "File" | "Folder") {
    const path = await invoke<string | null>("browse", {
      folder: key === "Folder",
    });
    if (path)
      set((p) => ({
        ...p,
        [key]: path,
        Folder:
          key === "File" && !p.Folder
            ? path.replace(/[/\\][^/\\]*$/, "")
            : key === "Folder"
              ? path
              : p.Folder,
      }));
  }
  return (
    <dialog
      ref={dialog}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) cancel();
      }}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!busy) save(app);
        }}
      >
        <h2>{app.Id ? "Edit application" : "Add application"}</h2>
        {app.Id && <p>Changes take effect on the next launch.</p>}
        <div className="pair">
          <label>
            Application name
            <input required autoFocus maxLength={64} {...field("Name")} />
          </label>
          <label>
            Priority
            <select {...field("Rank")}>
              {priority.slice(1).map((r, i) => (
                <option key={r} value={i + 1}>
                  {r}
                </option>
              ))}
            </select>
          </label>
        </div>
        {(["File", "Folder"] as const).map((k) => (
          <label key={k}>
            {k === "File" ? "Executable" : "Working folder"}
            <span className="line">
              <input required {...field(k)} />
              <button type="button" onClick={() => browse(k)}>
                Browse
              </button>
            </span>
          </label>
        ))}
        <label>
          Arguments
          <input {...field("Arguments")} spellCheck={false} />
        </label>
        <div className="pair">
          <label>
            Integration
            <select {...field("Adapter")}>
              <option value="cuda">CUDA executable</option>
              <option value="llama">llama.cpp</option>
              <option value="comfy">ComfyUI</option>
              <option value="basalt">Basalt bridge</option>
            </select>
          </label>
          <label>
            Launch mode
            <select {...field("Standalone")}>
              <option value="false">Shared GPU</option>
              <option value="true">Standalone</option>
            </select>
          </label>
        </div>
        <p>
          {app.Standalone === "true"
            ? "Runs independently and manages its own GPU memory."
            : linux
              ? "Sharing requires a supported server process listening on 127.0.0.1 with --port. By default, switches wait for idle."
              : "Sharing requires a compatible CUDA executable. Server integrations use the --port argument."}
        </p>
        {canPage && (
          <>
            <label className="check">
              <input
                type="checkbox"
                checked={paging}
                disabled={customMemory && !paging}
                onChange={() =>
                  change("Variables", memoryVariables(app, !paging))
                }
              />
              Use CUDA Unified Memory (experimental)
            </label>
            {customMemory && !paging ? (
              <p>
                Review custom memory settings in Environment variables first.
              </p>
            ) : (
              paging && (
                <p>
                  {app.Standalone === "true"
                    ? "CUDA manages pages directly. Apps may run together without priority scheduling."
                    : "CUDA moves pages on demand. VRAMShift still schedules turns. Check both reply and render times."}
                </p>
              )
            )}
          </>
        )}
        {linux && app.Adapter === "comfy" && app.Standalone === "false" && (
          <label className="check">
            <input {...toggle("LinuxPreempt")} />
            Let higher-priority llama.cpp requests pause and resume this render
            (experimental)
          </label>
        )}
        {cards.length > 1 && app.Standalone === "false" && (
          <GpuOrder
            cards={cards}
            variables={app.Variables}
            update={(v) => change("Variables", v)}
          />
        )}
        <details>
          <summary>Memory, address and environment</summary>
          {cards.length <= 1 && app.Standalone === "false" && (
            <>
              <label className="check">
                <input {...toggle("Exclusive")} />
                Always take turns on this GPU
              </label>
              {app.Exclusive !== "true" && (
                <>
                  {linux && (
                    <label>
                      Measured peak VRAM in MiB (optional)
                      <input
                        type="number"
                        min="256"
                        max="20480"
                        value={peak}
                        onChange={(e) => {
                          const next = envLines.filter(
                            (s) => !s.startsWith(peakKey),
                          );
                          if (e.target.value)
                            next.push(peakKey + e.target.value);
                          change(
                            "Variables",
                            next.join("\n").replace(/^\n/, ""),
                          );
                        }}
                      />
                    </label>
                  )}
                  <p>
                    {linux
                      ? "Include startup and your largest workflow. Leave blank if unknown."
                      : "For standard llama.cpp and ComfyUI profiles, use a fixed budget to allow overlap."}{" "}
                    Apps take turns when memory is tight or either estimate is
                    missing.
                  </p>
                </>
              )}
            </>
          )}
          {!linux && (
            <>
              <label>
                {cards.length > 1
                  ? "Budget per GPU in MiB (0 for automatic)"
                  : "GPU budget in MiB (0 for automatic)"}
                <input
                  type="number"
                  min="0"
                  max="20480"
                  required
                  {...field("BudgetMiB")}
                />
              </label>
              <label className="check">
                <input {...toggle("AutoPin")} />
                Automatically budget pinned RAM
              </label>
            </>
          )}
          <label>
            Address
            <input
              type="url"
              {...field("Url")}
              placeholder="http://127.0.0.1:…"
            />
          </label>
          <label className="check">
            <input {...toggle("CopyUrl")} />
            Copy address instead of opening it
          </label>
          <label>
            Environment variables
            <textarea
              rows={3}
              {...field("Variables")}
              placeholder="One NAME=value per line. Use @file:path for secrets."
            />
          </label>
        </details>
        {error && <p role="alert">{error}</p>}
        <footer>
          {app.Id && (
            <button
              type="button"
              className="danger"
              disabled={busy}
              onClick={() => (confirm ? remove() : ask(true))}
            >
              {confirm ? "Confirm removal" : "Remove"}
            </button>
          )}
          <span />
          <button type="button" onClick={cancel} disabled={busy}>
            Cancel
          </button>
          <button className="primary" disabled={busy}>
            Save app
          </button>
        </footer>
      </form>
    </dialog>
  );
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
  add,
}: {
  board: Board;
  busy: boolean;
  blocked: string;
  retry: () => void;
  add: () => void;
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
            {board.device.device ?? "NVIDIA GPU"}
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
                ". Test your own apps next."
              : "Uses small local test buffers. No models, downloads or uploads.")}
        </p>
        <button
          className={passed ? "" : "primary"}
          disabled={busy || !!blocked}
          onClick={retry}
        >
          {busy ? "Checking…" : passed ? "Run again" : "Check GPU"}
        </button>
        {passed && !board.rows.length && (
          <button className="primary" onClick={add}>
            Add your first app
          </button>
        )}
      </div>
    </section>
  );
}

function Dashboard() {
  const [board, update] = useState<Board>(),
    [editor, edit] = useState<Preset>(),
    [tab, view] = useState("Applications");
  const [error, fail] = useState(""),
    [note, tell] = useState(""),
    [pending, setPending] = useState<Record<string, string>>({});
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
    version = useRef("");
  async function refresh() {
    const id = ++sequence.current;
    try {
      const data = await operation<Board>("list");
      if (id === sequence.current) update(data);
      if (first.current) {
        first.current = false;
        void invoke("ready", { ok: true });
        if (!data.rows.length && data.gpu_check?.status !== "passed") {
          view("Diagnostics");
          if (!data.gpu_check && !labActive(data)) void checkGpu(true);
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
  useEffect(() => {
    if (!checking) void refresh();
    const t = setInterval(refresh, checking ? 600 : 2600);
    return () => clearInterval(t);
  }, [checking]);
  function begin(app: Preset) {
    fail("");
    version.current = board!.revision;
    edit(app);
  }
  async function write(op: string, app?: Preset) {
    setSaving(true);
    fail("");
    try {
      await operation(op, { app, id: editor!.Id, revision: version.current });
      edit(undefined);
      await refresh();
    } catch (e) {
      fail(String(e));
    } finally {
      setSaving(false);
    }
  }
  async function act(row: Row) {
    const id = row.app.Id,
      stop = !!row.instance;
    fail("");
    tell("");
    setPending((p) => ({ ...p, [id]: stop ? "Stopping…" : "Starting…" }));
    try {
      await operation(stop ? "stop" : "start", {
        id,
        token: row.instance?.token,
        revision: board!.revision,
      });
    } catch (e) {
      fail(row.app.Name + " · " + String(e));
    } finally {
      await refresh();
      setPending((p) => ({ ...p, [id]: "" }));
    }
  }
  async function address(app: Preset) {
    try {
      if (app.CopyUrl === "true") {
        await navigator.clipboard.writeText(app.Url);
        tell("Address copied");
      } else await invoke("visit", { address: app.Url });
    } catch (e) {
      fail(String(e));
    }
  }
  const device = board?.device,
    linux = board?.platform === "Linux",
    rows = board?.rows ?? [];
  const active = rows.filter((r) => r.instance).length;
  const blocked = labActive(board)
    ? "A GPU benchmark is active. Wait for it to finish."
    : active || Object.values(pending).some(Boolean)
      ? "Stop running apps before checking GPU sharing."
      : "";
  const add = () => begin({ ...blank, Adapter: linux ? "llama" : "cuda" });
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
          {["Applications", "Activity", "Compatibility", "Diagnostics"].map(
            (v) => (
              <button
                key={v}
                aria-pressed={tab === v}
                disabled={testing && v === "Applications" && !rows.length}
                onClick={() => view(v)}
              >
                {v}
              </button>
            ),
          )}
          <span />
          {tab === "Applications" && (
            <button
              className="primary"
              disabled={!board || testing}
              onClick={add}
            >
              + Add app
            </button>
          )}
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
        {board && !editor && tab !== "Activity" && (
          <RecoveryLog board={board} show={view} />
        )}
        {(error || board?.warning || note) && !editor && (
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
        ) : tab === "Compatibility" ? (
          <Compatibility board={board} show={view} />
        ) : tab === "Diagnostics" ? (
          <Diagnostics
            board={board}
            busy={testing}
            blocked={blocked}
            retry={() => checkGpu()}
            add={add}
          />
        ) : tab === "Activity" ? (
          <>
            <RecoveryLog board={board} />
            <section>
              <h2>Recent GPU transfers</h2>
              {!board.events.length ? (
                <p>Completed handoffs will appear here during a session.</p>
              ) : (
                [...board.events].reverse().map((e, i) => (
                  <div key={i} className="event">
                    <small>{e.at || "Turn " + e.epoch}</small>
                    <b>
                      {rows.find((r) => r.app.Id === e.row)?.app.Name ??
                        "Closed app"}
                    </b>
                    <span>{e.action || e.kind}</span>
                    <span>{e.mib != null ? gib(e.mib) : ""}</span>
                    <b>{Math.round(e.ms)} ms</b>
                  </div>
                ))
              )}
            </section>
          </>
        ) : !rows.length ? (
          <section>
            <h2>Add your first application</h2>
            <p>
              Select a template or use Add app for a blank entry. Every field is
              editable.
            </p>
            <div className="line">
              {[
                {
                  Name: "llama.cpp",
                  Adapter: "llama",
                  Rank: "3",
                  Arguments: "--host 127.0.0.1 --port 8080",
                  Url: "http://127.0.0.1:8080",
                  CopyUrl: "true",
                },
                {
                  Name: "ComfyUI",
                  Adapter: "comfy",
                  Arguments:
                    "main.py --listen 127.0.0.1 --port 8188 --disable-cuda-malloc --disable-all-custom-nodes",
                  Url: "http://127.0.0.1:8188",
                },
                {
                  Name: "Basalt",
                  Adapter: "basalt",
                  Arguments: linux
                    ? "serve/server.py --host 127.0.0.1 --port 8090"
                    : '-B -u "' +
                      board.basaltHost +
                      '" --loopback --port 8090 --model ',
                },
              ].map((p) => (
                <button
                  disabled={checking}
                  key={p.Adapter}
                  onClick={() => begin({ ...blank, ...p })}
                >
                  {p.Name}
                </button>
              ))}
            </div>
            <p>
              Choose your executable and working folder. Include the model and
              any required server flags in Arguments.
            </p>
          </section>
        ) : (
          <section className="table" aria-label="Applications">
            <div className="grid head">
              <div>Application</div>
              <div>Priority</div>
              <div>Status</div>
              <div>Actions</div>
            </div>
            {rows.map((row) => {
              const { app, instance } = row,
                busy = pending[app.Id],
                live = !!instance;
              const status =
                busy ||
                (row.status === "Standalone"
                  ? "Running independently"
                  : row.status);
              const detail = instance?.snapshot
                ? gib(instance.snapshot) + " in RAM"
                : instance?.tracked
                  ? gib(instance.tracked) + " tracked"
                  : "";
              return (
                <div key={app.Id} className="grid" aria-label={app.Name}>
                  <div className="name">
                    <strong title={app.File}>{app.Name}</strong>
                    {device?.cards &&
                      device.cards.length > 1 &&
                      instance?.gpu_uuids && (
                        <small title={instance.gpu_uuids.join("\n")}>
                          {instance.gpu_uuids
                            .map((id) => id.slice(-6))
                            .join(" → ")}
                        </small>
                      )}
                    {live && app.Url && (
                      <button className="link" onClick={() => address(app)}>
                        {app.CopyUrl === "true" ? "Copy URL" : "Open"}
                      </button>
                    )}
                  </div>
                  <div>{priority[Number(app.Rank)]}</div>
                  <div
                    title={
                      instance
                        ? "PID " + instance.pid
                        : row.port
                          ? "Port " + row.port
                          : app.File
                    }
                  >
                    <div
                      className={
                        "status " +
                        (busy
                          ? "busy"
                          : row.owner
                            ? "owner"
                            : live
                              ? "live"
                              : row.status === "Stopped"
                                ? ""
                                : "busy")
                      }
                    >
                      <i />
                      {status}
                    </div>
                    {detail && <small>{detail}</small>}
                  </div>
                  <div className="buttons">
                    <button
                      aria-label={"Edit " + app.Name}
                      title="Edit settings for the next launch"
                      disabled={testing || !!busy}
                      onClick={() => begin(app)}
                    >
                      Edit
                    </button>
                    <button
                      aria-label={(live ? "Stop " : "Start ") + app.Name}
                      className={live ? "danger" : "primary"}
                      disabled={
                        testing ||
                        !!busy ||
                        !!board?.recovery?.blocked ||
                        (!live && row.status !== "Stopped")
                      }
                      onClick={() => act(row)}
                    >
                      {live ? "Stop" : "Start"}
                    </button>
                  </div>
                </div>
              );
            })}
          </section>
        )}
        <footer>
          <span>
            {active} running · {rows.length} configured
            {board?.adaptive &&
              " · " +
                {
                  concurrent: "Sharing VRAM",
                  draining: "Waiting for a safe pause",
                  exclusive: "Taking turns",
                }[board.adaptive.mode]}
          </span>
          <span>
            {linux ? "Linux · idle switching by default" : "Windows"} ·{" "}
            {gib(device?.ram)} RAM free
          </span>
        </footer>
      </main>
      {editor && (
        <Editor
          initial={editor}
          cards={device?.cards ?? []}
          linux={linux}
          busy={saving}
          error={error}
          save={(app) => write("save", app)}
          remove={() => write("remove")}
          cancel={() => {
            edit(undefined);
            fail("");
          }}
        />
      )}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<Dashboard />);
