using System;
using System.IO;
using System.Drawing;
using System.Windows.Forms;
using System.Linq;
using System.Web.Script.Serialization;
using System.Collections.Generic;

namespace VRAMShift
{
    internal sealed class Device
    {
        public int total { get; set; }
        public int free { get; set; }
        public int ram { get; set; }
    }

    internal sealed class Transfer
    {
        public string row { get; set; }
        public string kind { get; set; }
        public long epoch { get; set; }
        public string at { get; set; }
        public int mib { get; set; }
        public int ms { get; set; }
    }

    internal sealed class Lab
    {
        public string label { get; set; }
        public string state { get; set; }
        public string run { get; set; }
        public int done { get; set; }
        public int total { get; set; }
        public int failed { get; set; }
        static readonly string Local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        internal static readonly string Folder = Path.Combine(Local,
            Directory.Exists(Path.Combine(Local, "NVSwitchboard")) ? "NVSwitchboard" : "VRAMShift", "lab");
        internal static Lab Read()
        {
            try
            {
                var path = Path.Combine(Folder, "progress.json");
                if (File.Exists(path) && new FileInfo(path).Length < 32768)
                    return new JavaScriptSerializer().Deserialize<Lab>(File.ReadAllText(path));
            }
            catch (Exception) { }
            return null;
        }

        internal static string Version()
        {
            try
            {
                var file = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "manifest.json");
                return new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(file))["revision"].ToString();
            }
            catch (Exception) { return "Development"; }
        }
    }

    internal sealed class Activity : Form
    {
        readonly ListView history, memory;
        readonly Label state, task, result;
        readonly ProgressBar progress;
        readonly Button cancel;
        Lab current;
        static ListView Table(Control owner, params string[] columns)
        {
            var list = new ListView { Dock = DockStyle.Fill, View = View.Details, FullRowSelect = true,
                MultiSelect = false, BorderStyle = BorderStyle.None, HeaderStyle = ColumnHeaderStyle.Nonclickable };
            foreach (var name in columns) list.Columns.Add(name, name == "Application" ? 208 : 105);
            owner.Controls.Add(list);
            return list;
        }

        internal Activity()
        {
            SuspendLayout();
            AutoScaleDimensions = new SizeF(96,96);
            AutoScaleMode = AutoScaleMode.Dpi;
            Text = "VRAMShift Unified Memory   /   Activity";
            StartPosition = FormStartPosition.CenterParent;
            ClientSize = new Size(820, 410);
            Font = new Font("Segoe UI", 10);
            BackColor = Style.Canvas;
            Icon = Style.MakeIcon();
            state = Style.Label(this, "", 20, 10, 780, 30, 11, true, Style.Ink);
            var tabs = new TabControl { Bounds = new Rectangle(16, 55, 788, 336),
                Anchor = AnchorStyles.Top | AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right };
            Controls.Add(tabs);
            tabs.TabPages.Add("GPU memory");
            tabs.TabPages.Add("Handoffs");
            tabs.TabPages.Add("Development tests");
            memory = Table(tabs.TabPages[0], "Application", "Tracked", "Movable", "Retained", "Snapshot", "Pinned");
            history = Table(tabs.TabPages[1], "Application", "Time", "Transfer", "Size", "Duration", "Speed");
            var test = tabs.TabPages[2];
            task = Style.Label(test, "", 22, 18, 725, 36, 12, true, Style.Ink);
            progress = new ProgressBar { Bounds = new Rectangle(22, 68, 720, 16) };
            test.Controls.Add(progress);
            result = Style.Label(test, "", 22, 91, 725, 40, 10, false, Style.Muted);
            cancel = Style.Button(test, "Stop after trial", 22, 146, 154, delegate {
                if (current == null || !System.Text.RegularExpressions.Regex.IsMatch(current.run ?? "", "^[a-f0-9]{32}$")) return;
                try { File.WriteAllText(Path.Combine(Lab.Folder, current.run + ".stop"), "stop"); cancel.Enabled = false; }
                catch (IOException ex) { MessageBox.Show(this, ex.Message); }
            });
            Style.Button(test, "View results", 188, 146, 145, delegate {
                if (Directory.Exists(Lab.Folder)) System.Diagnostics.Process.Start(Lab.Folder);
                else MessageBox.Show(this, "No development results yet.");
            });
            Style.Label(test, "Build   " + Lab.Version(), 22, 204, 718, 32, 9, false, Style.Muted);
            ResumeLayout(false);
            MinimumSize = Size;
        }

        internal static string Memory(int mib)
        {
            return mib < 1024 ? mib + " MiB" : (mib / 1024.0).ToString("0.00") + " GiB";
        }

        internal static string DeviceLine(Device d)
        {
            return d == null || d.total <= 0 ? "GPU memory unavailable" :
                "VRAM   " + Memory(d.total - d.free) + " used of " + Memory(d.total) +
                "       /       " + Memory(d.free) + " free";
        }

        internal void RefreshData(SessionStatus data, List<Preset> apps, Lab lab)
        {
            var d = data == null ? null : data.device;
            state.Text = DeviceLine(d) + (d == null || d.ram == 0 ? "" : "       /       RAM   " + Memory(d.ram) + " free");
            memory.BeginUpdate(); history.BeginUpdate();
            memory.Items.Clear(); history.Items.Clear();
            if (data != null)
            {
                foreach (var app in apps)
                {
                    var i = data.Live(app);
                    if (i == null || i.adapter == "standalone") continue;
                    memory.Items.Add(new ListViewItem(new[] { app.Name, Memory(i.tracked), Memory(i.mib),
                        Memory(i.retained), Memory(i.snapshot), Memory(i.pinned) }));
                }
                foreach (var t in (data.transfers ?? new Transfer[0]).Reverse())
                {
                    var app = apps.FirstOrDefault(a => a.Id == t.row);
                    history.Items.Add(new ListViewItem(new[] { app == null ? "Closed app" : app.Name,
                        t.at, t.kind == "copied" ? "Save" : "Restore", Memory(t.mib),
                        (t.ms / 1000.0).ToString("0.000") + " s", t.ms > 0 ?
                        (t.mib / 1.024 / t.ms).ToString("0.00") + " GiB/s" : "—" }));
                }
            }
            memory.EndUpdate(); history.EndUpdate();
            current = lab;
            task.Text = lab == null ? "No active test" : lab.label;
            result.Text = lab == null ? "Test activity will appear here." : lab.state + "    /    " +
                lab.done + " of " + lab.total + " trials completed    /    " + lab.failed + " failed";
            progress.Maximum = lab == null ? 1 : Math.Max(1, lab.total);
            progress.Value = lab == null ? 0 : Math.Min(progress.Maximum, Math.Max(0, lab.done));
            cancel.Enabled = lab != null && (lab.state == "Running" || lab.state == "Waiting for GPU") &&
                !File.Exists(Path.Combine(Lab.Folder, lab.run + ".stop"));
        }
    }
}
