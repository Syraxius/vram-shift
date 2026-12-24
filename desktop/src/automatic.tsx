import { useState } from "react";

export type AutoState = {
  error?: string;
  enabled: boolean;
  needs_setup?: boolean;
  login: boolean;
  this_install: boolean;
  live_swapping?: boolean;
  apps: {
    name: string;
    pid: number;
    state: string;
    priority: string;
    turns: number;
    tracked_mib: number | null;
  }[];
  rules: Record<string, string>;
};

export const states: Record<string, string> = {
  exited: "Exited",
  ready: "Ready",
  waiting: "Waiting for GPU",
  active: "Using GPU",
  parked: "In system RAM",
  saving: "Saving to RAM",
  restoring: "Restoring",
  retrying: "Waiting to restore",
  resident: "Stays resident",
  bypassed: "Native CUDA",
};
const choices: Record<string, string> = {
  exclude: "Exclude",
  high: "High priority",
  normal: "Normal priority",
  low: "Low priority",
};

export function Automatic({
  state,
  linux,
  busy,
  act,
}: {
  state: AutoState;
  linux: boolean;
  busy: boolean;
  act: (args: string[]) => Promise<boolean>;
}) {
  const [name, setName] = useState("");
  const [rule, setRule] = useState("exclude");
  if (state.error) return <aside role="alert">{state.error}</aside>;
  const { enabled, apps, rules } = state;
  const notice = !enabled
    ? "New apps run without VRAMShift. Apps already sharing keep going."
    : !state.this_install
      ? "Another installed version is handling new apps."
      : !state.login
        ? "Sharing is on for this session only."
        : null;
  const saved = Object.entries(rules);
  const excluded = (name: string) =>
    saved.some(
      ([program, kind]) =>
        kind === "exclude" &&
        (linux
          ? program === name
          : program.toLowerCase() === name.toLowerCase()),
    );
  return (
    <div className="automatic">
      <section>
        <div className="auto-line">
          <h2>Automatic GPU sharing</h2>
          <button
            type="button"
            role="switch"
            aria-label="Automatic GPU sharing"
            aria-checked={enabled}
            disabled={busy}
            onClick={() => act([enabled ? "disable" : "enable"])}
          >
            {enabled ? "On" : "Off"}
            <span aria-hidden />
          </button>
        </div>
        <p>
          {linux && !state.live_swapping
            ? "Live switching is unavailable on this setup. Each app waits until the previous one exits."
            : linux
              ? "Keep your apps open. Supported CUDA workloads take turns and resume when they need the GPU."
              : "Automatically share GPU memory across CUDA applications. Restart existing apps to include them."}
          {linux &&
            !notice &&
            !apps.length &&
            " Sign out and back in once to apply the login settings."}
        </p>
        {notice && <div className="auto-note">{notice}</div>}
      </section>
      <section>
        <h2>CUDA processes · {apps.length}</h2>
        {!apps.length && (
          <p>
            {enabled
              ? "New CUDA apps will appear here."
              : "Turn on sharing, then open a CUDA app to see it here."}
          </p>
        )}
        {apps.map((app) => (
          <div className="auto-line auto-app" key={app.pid}>
            <div>
              <b>{app.name}</b>
              <small>
                PID {app.pid} · {app.priority} priority
              </small>
            </div>
            <div>
              <b>{states[app.state]}</b>
              <small>
                {app.turns} {app.turns === 1 ? "GPU turn" : "GPU turns"}
                {app.tracked_mib
                  ? " · " +
                    (app.tracked_mib >= 1024
                      ? (app.tracked_mib / 1024).toFixed(1) + " GiB"
                      : app.tracked_mib + " MiB") +
                    " tracked"
                  : ""}
              </small>
            </div>
            {excluded(app.name) ? (
              <small>Excluded next time</small>
            ) : (
              <button
                disabled={busy}
                onClick={() => act(["rule", app.name, "exclude"])}
              >
                Exclude next time
              </button>
            )}
          </div>
        ))}
        {apps.length > 0 && (
          <p>
            Turning sharing off leaves these processes running. Close them
            before starting a separate CLI session.
          </p>
        )}
        {apps.some((app) => app.state === "resident") && (
          <p>
            A process cannot safely pause. Other apps may wait until it closes.
          </p>
        )}
      </section>
      <section>
        <h2>Exclusions and priorities</h2>
        <p>
          Rules apply to every new process with the same executable name.
          Excluding {linux ? "python3" : "python.exe"} can affect several apps.
        </p>
        <form
          className="auto-line"
          onSubmit={async (e) => {
            e.preventDefault();
            if (await act(["rule", name.trim(), rule])) setName("");
          }}
        >
          <input
            aria-label="Executable name"
            value={name}
            required
            maxLength={255}
            placeholder={linux ? "e.g. llama-server" : "e.g. llama-server.exe"}
            onChange={(e) => setName(e.target.value)}
          />
          <select
            aria-label="Rule"
            value={rule}
            onChange={(e) => setRule(e.target.value)}
          >
            {Object.entries(choices).map(([value, title]) => (
              <option key={value} value={value}>
                {title}
              </option>
            ))}
          </select>
          <button className="primary" disabled={busy || !name.trim()}>
            Save rule
          </button>
        </form>
        {saved.map(([program, value]) => (
          <div className="auto-line auto-rule" key={program}>
            <b>{program}</b>
            <span>{choices[value]}</span>
            <button
              disabled={busy}
              aria-label={"Remove rule for " + program}
              onClick={() => act(["rule", program, "default"])}
            >
              Remove
            </button>
          </div>
        ))}
      </section>
    </div>
  );
}
