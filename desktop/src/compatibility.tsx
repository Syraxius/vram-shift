import type { Board } from "./main";

export function gib(n?: number) {
  return n == null ? "—" : (n / 1024).toFixed(1) + " GiB";
}

type Row = Board["rows"][number];

function review(row: Row, board: Board) {
  const a = row.app;
  const linux = board.platform === "Linux";
  if (a.Standalone === "true")
    return "Standalone launch. GPU sharing is disabled.";
  if (row.status === "Port in use")
    return "Port in use. Close the other server when idle or choose another port.";
  if (a.Adapter === "cuda")
    return linux
      ? "Choose a supported Linux integration."
      : "Experimental CUDA app. Test this executable separately.";
  if (
    board.rows.some(
      (other) => other !== row && row.port > 0 && row.port === other.port,
    )
  )
    return "Shared port. Only one of these profiles can run at a time.";
  if (a.Adapter === "basalt")
    return "Confirm the installed Basalt engine and cache settings.";
  if (a.Adapter === "comfy" && linux && a.LinuxPreempt !== "true")
    return "Switches at idle. Enable interruption in Edit for mid-render replies.";
  if (a.Adapter === "comfy" && a.LinuxPreempt === "true" && linux)
    return "Render interruption enabled for higher-priority llama.cpp requests.";
  return a.Adapter === "llama" ? "llama.cpp server" : "ComfyUI workflow server";
}

function guide(board: Board) {
  if ((board.device.cards?.length ?? 0) > 1)
    return (
      <>
        Choose GPU order in Edit. Apps on separate cards can run together. To
        test a handoff, choose overlapping cards and verify both apps resume
        with the same process IDs.
      </>
    );
  const rows = board.rows.filter(
    (r) =>
      r.app.Standalone !== "true" && r.port > 0 && r.status !== "Port in use",
  );
  const llms = rows.filter((r) => r.app.Adapter === "llama");
  const renders = rows.filter((r) => r.app.Adapter === "comfy");
  for (const render of renders) {
    const llm = llms.find(
      (r) =>
        r.port !== render.port && Number(r.app.Rank) > Number(render.app.Rank),
    );
    if (
      llm &&
      (board.platform !== "Linux" || render.app.LinuxPreempt === "true")
    )
      return (
        <>
          Start <b>{llm.app.Name}</b> and <b>{render.app.Name}</b> when idle.
          Use an existing workflow. Ask a question during sampling and confirm a
          reply before the original job finishes. Check Activity for a save and
          restore.
        </>
      );
  }
  if (llms.length && renders.length)
    return "Try a render followed by a question. For mid-render replies use different ports, give llama.cpp higher priority and enable interruption on Linux.";
  return "Choose two supported apps with your own models. Test each alone first, alternate small requests and check Activity for a save and restore.";
}

export function Compatibility({
  board,
  show,
}: {
  board: Board;
  show: (tab: string) => void;
}) {
  const d = board.device;
  const check = board.gpu_check;
  const detected = !!(d.device && d.driver && d.total && d.free != null);
  const passed = detected && check?.status === "passed";
  const busy =
    d.cards?.some((c) => c.free < 1500 || c.usage > 20) ||
    (d.free ?? 0) < 1500 ||
    (d.usage ?? 0) > 20;
  const lowRam =
    board.platform === "Linux" &&
    d.total != null &&
    d.ram != null &&
    d.ram <= d.total + 2048;
  const state = !detected
    ? "GPU details unavailable"
    : check?.status === "running"
      ? "Checking GPU sharing…"
      : passed
        ? (d.cards?.length ?? 0) > 1
          ? "Basic GPU check passed"
          : "GPU sharing verified"
        : busy
          ? "Wait for an idle GPU"
          : check
            ? "Review the GPU check"
            : "GPU check needed";
  return (
    <section className="compat" aria-label="System compatibility">
      <div className="compat-head">
        <div>
          <h2>{state}</h2>
          <p>
            {detected
              ? d.device + " · Driver " + d.driver + " · " + board.platform
              : "Check the NVIDIA driver and nvidia-smi."}
          </p>
        </div>
        <button onClick={() => show("Diagnostics")}>View diagnostics</button>
      </div>
      <div className="compat-stats">
        <div>
          <span>GPU memory</span>
          <b>{gib(d.total)}</b>
          <small>{d.free == null ? "No reading" : gib(d.free) + " free"}</small>
        </div>
        <div>
          <span>Available RAM</span>
          <b>{gib(d.ram)}</b>
          <small>For parked workloads</small>
        </div>
        <div>
          <span>CUDA handoff</span>
          <b className={passed ? "verified" : ""}>
            {passed
              ? "Passed"
              : check?.status === "running"
                ? "Checking"
                : "Unverified"}
          </b>
          <small>
            {passed
              ? check?.switches + " switches verified"
              : "Three-worker GPU test"}
          </small>
        </div>
      </div>
      {d.cards &&
        d.cards.length > 1 &&
        d.cards.map((c) => (
          <div className="compat-app" key={c.uuid}>
            <b>
              {c.device} · {c.uuid.slice(-6)}
            </b>
            <span>
              {gib(c.free)} free of {gib(c.total)}
            </span>
          </div>
        ))}
      <div className="compat-advice">
        {lowRam
          ? "Free more system RAM before switching. Linux needs more than total GPU memory plus 2 GiB available."
          : !passed && detected && busy
            ? "For diagnostics, leave at least 1,500 MiB of VRAM free with GPU usage at or below 20%."
            : "Each workload must fit on its turn. The GPU check uses small buffers. Test your models separately."}
      </div>
      <h3>App settings</h3>
      {board.rows.length ? (
        board.rows.map((row) => (
          <div key={row.app.Id} className="compat-app">
            <b>{row.app.Name}</b>
            <span>{review(row, board)}</span>
          </div>
        ))
      ) : (
        <p>No apps yet. Use Add app to configure software you already have.</p>
      )}
      {passed && !lowRam && board.rows.length > 0 && (
        <div className="compat-guide">
          <b>Try a handoff</b>
          <p>{guide(board)}</p>
        </div>
      )}
    </section>
  );
}
