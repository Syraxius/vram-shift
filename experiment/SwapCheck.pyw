"""Interactive test runner for the locally built, bounded Windows experiment."""
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

ROOT = Path(__file__).resolve().parents[1]


def command(reverse, pressure):
    drive = ROOT.drive.lower()
    if not drive.startswith(("\\\\wsl.localhost\\", "\\\\wsl$\\")):
        raise RuntimeError("Open this runner from its WSL project folder.")
    path = "/" + "/".join(ROOT.parts[1:]) + "/.lake/build/bin/vramshift-policy"
    return [str(Path(sys.executable).with_name("python.exe")), "-B", "-u",
            str(ROOT / "experiment/live.py"), "--lean", path,
            "--distro", ROOT.drive.split("\\")[-1], "--rounds", "3"] + (
                ["--image-first"] if reverse else []) + (["--test-pressure"] if pressure else [])


class Window:
    def __init__(self, parent):
        self.window = parent
        parent.title("VRAMShift   /   Swap check")
        parent.minsize(660, 470)
        parent.protocol("WM_DELETE_WINDOW", self.close)
        frame = ttk.Frame(parent, padding=20)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Test GPU swapping", font=("Segoe UI", 16, "bold")).pack(anchor="w")
        ttk.Label(frame, wraplength=640, justify="left", text=(
            "Runs a small llama.cpp model and a PyTorch test in new local processes. "
            "This uses the GPU. Your open apps and tray presets stay unchanged.")).pack(anchor="w", pady=(6, 12))
        self.reverse = tk.BooleanVar()
        self.pressure = tk.BooleanVar()
        self.options = [ttk.Checkbutton(frame, text="Start PyTorch first", variable=self.reverse),
                        ttk.Checkbutton(frame, text="Simulate a partial restore failure", variable=self.pressure)]
        for widget in self.options:
            widget.pack(anchor="w")
        bar = ttk.Frame(frame)
        bar.pack(fill="x", pady=14)
        self.button = ttk.Button(bar, text="Run check", command=self.start)
        self.button.pack(side="left")
        self.status = ttk.Label(bar, text="Ready")
        self.status.pack(side="left", padx=16)
        self.log = ScrolledText(frame, width=90, height=16, font=("Consolas", 9), state="disabled")
        self.log.pack(expand=True, fill="both")
        self.messages = queue.Queue()
        self.active = False

    def close(self):
        if self.active:
            messagebox.showinfo("Check in progress", "Let the check finish so it can close its test processes.")
        else:
            self.window.destroy()

    def start(self):
        if self.active:
            return
        try:
            args = command(self.reverse.get(), self.pressure.get())
        except RuntimeError as exc:
            messagebox.showerror("Unable to start", str(exc))
            return
        self.active = True
        for control in self.options + [self.button]:
            control.state(["disabled"])
        self.status.config(text="Checking GPU and running inference...")
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")
        threading.Thread(target=self.run, args=(args,), daemon=True).start()
        self.window.after(100, self.refresh)

    def run(self, args):
        try:
            with subprocess.Popen(args, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW) as proc:
                for line in proc.stdout:
                    self.messages.put(line)
                self.messages.put(proc.wait())
        except Exception as exc:
            self.messages.put(str(exc) + "\n")
            self.messages.put(1)

    def refresh(self):
        while not self.messages.empty():
            item = self.messages.get_nowait()
            if isinstance(item, int):
                self.active = False
                self.status.config(text="Passed" if item == 0 else "Check failed or GPU busy. See details below.")
                for control in self.options + [self.button]:
                    control.state(["!disabled"])
                return
            self.log.config(state="normal")
            self.log.insert("end", item)
            self.log.see("end")
            self.log.config(state="disabled")
        self.window.after(100, self.refresh)


if __name__ == "__main__":
    window = tk.Tk()
    Window(window)
    window.mainloop()
