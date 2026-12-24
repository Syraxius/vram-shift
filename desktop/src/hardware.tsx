import type { Board } from "./main";

export function gib(n?: number) {
  return n == null ? "—" : (n / 1024).toFixed(1) + " GiB";
}

// Show current counters separately from the result of the last completed check.
export function Hardware({
  board,
  checking,
}: {
  board: Board;
  checking: boolean;
}) {
  const d = board.device;
  if (!d.device || !d.driver || !d.total || d.free == null) {
    return (
      <div className="hardware">
        GPU details unavailable. Check the NVIDIA driver and nvidia-smi.
      </div>
    );
  }
  const cards = d.cards?.length ? d.cards : [d];
  const busy = cards.some((c) => (c.free ?? 0) < 1500 || (c.usage ?? 0) > 20);
  const lowRam =
    board.platform === "Linux" && d.ram != null && d.ram <= d.total + 2048;
  return (
    <div className="hardware" role="group" aria-label="Current hardware">
      {cards.map((card, index) => (
        <div className="hardware-line" key={index}>
          {cards.length > 1 && (
            <b>
              GPU {index} · {card.device}
            </b>
          )}
          <span>
            VRAM <b>{gib(card.free)}</b> free of {gib(card.total)}
          </span>
          {card.usage != null && (
            <span>
              GPU usage <b>{card.usage}%</b>
            </span>
          )}
          {index === 0 && (
            <span>
              System RAM <b>{gib(d.ram)}</b> free
            </span>
          )}
        </div>
      ))}
      {cards.length > 1 && (
        <p className="hardware-tip">
          Use one visible GPU per application for automatic sharing.
        </p>
      )}
      {lowRam && (
        <p className="hardware-tip">
          Free more system RAM before using Linux checkpoints. Allow the GPU’s
          capacity plus 2 GiB.
        </p>
      )}
      {busy && !checking && board.gpu_check?.status !== "passed" && (
        <p className="hardware-tip">
          Retry with at least 1,500 MiB of VRAM free and GPU usage at or below
          20%.
        </p>
      )}
    </div>
  );
}
