using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Threading;
using System.Windows.Forms;

namespace VRAMShift
{
    internal sealed class AppRow
    {
        internal Panel Panel;
        internal Preset App;
        internal Label Status, Priority, Gpu;
        internal Button Toggle;
        internal int Action;
    }

    internal sealed class Tray : Form
    {
        readonly List<Preset> apps;
        readonly string path;
        readonly NotifyIcon icon;
        readonly ContextMenuStrip menu = new ContextMenuStrip();
        readonly Panel table;
        readonly Label heading, detail, location, status;
        readonly Button access, edit, remove;
        readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
        readonly EventWaitHandle reopen;
        readonly Func<string, string> controller;
        readonly Dictionary<string, string> pending = new Dictionary<string, string>();
        readonly Dictionary<string, string> ports = new Dictionary<string, string>();
        readonly Dictionary<string, string> errors = new Dictionary<string, string>();
        internal readonly List<AppRow> Rows = new List<AppRow>();
        internal ContextMenuStrip AppMenu { get { return menu; } }
        internal int Pending { get { return pending.Count; } }
        internal Preset Selected { get; private set; }
        SessionStatus session;
        readonly Label meter, build;
        readonly string version = Lab.Version();
        Activity activity;
        readonly EventWaitHandle update;
        DateTime lastScan = DateTime.MinValue;
        bool closing, editing, probing;
        int revision;
        string probeError = "";

        internal Tray(List<Preset> presets, string config, EventWaitHandle activate, bool preview,
                      Func<string, string> control = null)
        {
            controller = control ?? Session.Run;
            apps = presets;
            path = config;
            reopen = activate;
            SuspendLayout();
            AutoScaleDimensions = new SizeF(96, 96);
            AutoScaleMode = AutoScaleMode.Dpi;
            Text = "VRAMShift Unified Memory";
            Icon = Style.MakeIcon();
            ClientSize = new Size(780, 554);
            StartPosition = FormStartPosition.CenterScreen;
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            BackColor = Style.Canvas;
            Font = new Font("Segoe UI", 10);
            var header = new Panel { Bounds = new Rectangle(0, 0, 780, 76), BackColor = Style.Ink };
            Controls.Add(header);
            header.Controls.Add(new PictureBox { Image = Icon.ToBitmap(), SizeMode = PictureBoxSizeMode.Zoom,
                Bounds = new Rectangle(23, 17, 42, 42) });
            Style.Label(header, "VRAMShift Unified Memory", 78, 8, 405, 34, 15, true, Color.White);
            heading = Style.Label(header, "Checking apps...", 80, 41, 400, 23, 9, false,
                Color.FromArgb(194, 223, 234));
            Style.Button(header, "Diagnostics", 494, 21, 125, delegate {
                Background("diagnostics", delegate(string output, string error) {
                    Tell(error != "" ? error : "Saved a local report. Review it before sharing." + Environment.NewLine + output);
                });
            });
            Style.Button(header, "+ Add app", 631, 21, 125, delegate { EditApp(null); });
            Style.Label(this, "Application", 40, 82, 247, 28, 9, true, Style.Muted);
            Style.Label(this, "Status", 289, 82, 103, 28, 9, true, Style.Muted);
            Style.Label(this, "GPU", 402, 82, 120, 28, 9, true, Style.Muted);
            Style.Label(this, "Priority", 539, 82, 80, 28, 9, true, Style.Muted);
            table = new Panel { Bounds = new Rectangle(24, 115, 732, 260), AutoScroll = true };
            Controls.Add(table);
            var panel = new Panel { Bounds = new Rectangle(24, 389, 732, 96), BackColor = Color.White };
            Controls.Add(panel);
            detail = Style.Label(panel, "", 16, 6, 392, 28, 10, true, Style.Ink);
            location = Style.Label(panel, "", 16, 42, 700, 22, 9, false, Style.Muted);
            status = Style.Label(panel, "", 16, 65, 700, 25, 9, false, Style.Muted);
            access = Style.Button(panel, "", 414, 5, 126, delegate { Access(); });
            edit = Style.Button(panel, "Edit", 550, 5, 74, delegate { EditApp(Selected); });
            remove = Style.Button(panel, "Remove", 632, 5, 88, delegate { RemoveApp(); });
            meter = Style.Label(this, "", 27, 490, 582, 26, 10, true, Style.Ink);
            build = Style.Label(this, "", 27, 516, 590, 23, 9, false, Style.Muted);
            Style.Button(this, "Activity", 627, 497, 129, delegate {
                if (activity == null || activity.IsDisposed) {
                    activity = new Activity();
                    activity.RefreshData(session, apps, Lab.Read());
                    activity.Show(this);
                } else activity.Activate();
                Probe();
            });
            ResumeLayout(false);
            if (!preview)
            {
                icon = new NotifyIcon { Text = Text, Icon = Icon, ContextMenuStrip = menu, Visible = true };
                menu.Opening += delegate { BuildMenu(); };
                menu.Items.Add("VRAMShift Unified Memory");
                icon.MouseClick += delegate(object sender, MouseEventArgs e) {
                    if (e.Button == MouseButtons.Left) Reveal();
                };
                update = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\NVSwitchboard.Upgrade.v1");
                timer.Interval = 500;
                timer.Tick += delegate {
                    if (!editing && pending.Count == 0 && update.WaitOne(0)) {
                        closing = true;
                        Close();
                        Application.ExitThread();
                        return;
                    }
                    if (reopen != null && reopen.WaitOne(0)) Reveal();
                    if ((DateTime.UtcNow - lastScan).TotalSeconds >= (Visible ? 4 : 16)) Probe();
                };
                timer.Start();
            }
            var handle = Handle;
            if (preview) session = SessionStatus.Parse(controller("rows"));
            Reload(null);
            if (!preview) Probe();
        }

        void Reload(Preset selected)
        {
            table.SuspendLayout();
            table.AutoScrollPosition = Point.Empty;
            foreach (var row in Rows) row.Panel.Dispose();
            Rows.Clear();
            float scale = table.Width / 732f;
            foreach (var app in apps)
            {
                var row = new AppRow { App = app };
                row.Panel = new Panel { Bounds = new Rectangle(0, Rows.Count * 52, apps.Count > 5 ? 712 : 732, 51) };
                var name = Style.Label(row.Panel, app.Name, 16, 9, 246, 32, 10, true, Style.Ink);
                row.Status = Style.Label(row.Panel, "", 265, 9, 111, 32, 9, true, Style.Muted);
                row.Gpu = Style.Label(row.Panel, "", 378, 9, 132, 32, 9, false, Style.Muted);
                row.Priority = Style.Label(row.Panel, app.Priority, 515, 9, 78, 32, 9, false, Style.Ink);
                row.Toggle = Style.Button(row.Panel, "Start", 598, 8, 103, delegate { Toggle(row); });
                row.Toggle.AccessibleName = "Start " + app.Name;
                foreach (Control c in new Control[] { row.Panel, name, row.Status, row.Gpu, row.Priority })
                {
                    c.Cursor = Cursors.Hand;
                    c.Click += delegate { SelectRow(row.App); };
                }
                if (scale != 1) row.Panel.Scale(new SizeF(scale, scale));
                table.Controls.Add(row.Panel);
                Rows.Add(row);
            }
            table.ResumeLayout(true);
            SelectRow(selected ?? apps.FirstOrDefault());
            if (selected != null) table.ScrollControlIntoView(Rows.First(r => r.App == selected).Panel);
        }

        internal void SelectRow(Preset app) { Selected = app; Redraw(); }

        Instance Live(Preset app) { return session == null ? null : session.Live(app); }

        string Hint(Preset app)
        {
            if (session == null) return String.IsNullOrEmpty(probeError) ? "Checking the controller..." : probeError;
            if (session.legacy) return "The older controller cannot stop individual apps.";
            if (errors.ContainsKey(app.Id)) return errors[app.Id];
            if (pending.ContainsKey(app.Id)) return (pending[app.Id].StartsWith("open-") || pending[app.Id].StartsWith("direct-")) ?
                "Waiting for startup and the CUDA connection." : "Waiting for this app to stop.";
            if (Live(app) == null && session.outside.Contains(app.Service)) return "A server outside VRAMShift owns this port. Close it first.";
            if (Live(app) == null && session.instances.ContainsKey(app.Service))
                return "Stop the app using this port before starting another one on the same port.";
            var live = Live(app);
            if (live != null && live.gpu == "Standalone") return "This app manages its own GPU memory. Stopping it ends the process.";
            if (live != null && live.gpu == "Unsupported CUDA path")
                return "This app uses an unsupported CUDA operation. Finish its work before switching.";
            if (live != null && live.gpu == "Memory pressure")
                return "Waiting for VRAM. Close unused GPU workloads to allow an automatic retry.";
            if (live != null && live.budget > 0)
                return live.gpu + "    /    " + live.mib + " MiB movable    /    " + live.budget + " MiB budget" +
                    (live.age > 0 ? "    /    Waiting " + live.age + "s" : "") + "    /    Stop clears this app’s memory.";
            return app.Standalone ? "This app will manage its own GPU memory." :
                (app.BudgetMiB == 0 ? "Automatic GPU budget" : app.BudgetMiB + " MiB GPU budget") +
                "    /    " + app.Priority + " priority";
        }

        void Redraw()
        {
            int running = 0;
            foreach (var row in Rows)
            {
                Preset app = row.App;
                Instance live = Live(app);
                if (live != null) running++;
                bool occupied = session != null && (session.instances.ContainsKey(app.Service) ||
                                                     session.outside.Contains(app.Service));
                string operation;
                bool mine = pending.TryGetValue(app.Id, out operation);
                bool busy = mine || (live == null && ports.ContainsValue(app.Service));
                row.Action = Session.Action(session == null || session.legacy || busy, live != null, occupied);
                row.Panel.BackColor = Selected == app ? Color.FromArgb(224, 244, 241) : Color.White;
                row.Priority.Text = live != null && live.rank >= 1 && live.rank <= 3 ?
                    new[] { "", "Low", "Normal", "High" }[live.rank] : app.Priority;
                bool direct = live != null ? live.adapter == "standalone" : app.Standalone;
                row.Gpu.Text = direct ? "Standalone" : live == null ? "—" :
                    live.gpu ?? (session.owner != null && session.instances.ContainsKey(session.owner)
                        && session.instances[session.owner] == live ? "Resident" : "Idle");
                if (direct) row.Priority.Text = "—";
                row.Status.Text = mine ? (operation.StartsWith("open-") || operation.StartsWith("direct-") ? "Starting..." : "Stopping...") :
                    session == null ? (probeError == "" ? "Checking..." : "Unavailable") :
                    live != null ? "Running" :
                    busy || occupied ? "Port in use" : errors.ContainsKey(app.Id) ? "Start failed" : "Stopped";
                row.Status.ForeColor = live != null || mine ? Style.Accent :
                    errors.ContainsKey(app.Id) ? Color.Sienna : Style.Muted;
                var button = row.Toggle;
                button.Text = live != null || (mine && (operation.StartsWith("close-") || operation.StartsWith("terminate-"))) ? "Stop" : "Start";
                button.AccessibleName = button.Text + " " + app.Name;
                button.Enabled = row.Action != 0;
                button.BackColor = row.Action == 1 ? Style.Accent : row.Action == 2 ? Color.White : Style.Canvas;
                button.ForeColor = row.Action == 1 ? Color.White : Color.FromArgb(161, 48, 46);
                button.FlatAppearance.BorderColor = row.Action == 1 ? Style.Accent :
                    row.Action == 2 ? Color.FromArgb(221, 176, 176) : Color.FromArgb(216, 224, 232);
            }
            var owner = session == null || session.owner == null || !session.instances.ContainsKey(session.owner) ?
                null : apps.FirstOrDefault(a => a.Id == session.instances[session.owner].row);
            heading.Text = (session == null ? "Checking apps" : running + " of " + apps.Count + " running") +
                           (owner == null ? "" : "    /    GPU   " + owner.Name);
            var lab = Lab.Read();
            meter.Text = Activity.DeviceLine(session == null ? null : session.device);
            build.Text = version + (lab == null ? "" : "    /    " + lab.state + "   " + lab.done + "/" + lab.total + "   " + lab.label);
            if (activity != null && !activity.IsDisposed) activity.RefreshData(session, apps, lab);
            var selected = Selected;
            if (selected == null)
            {
                detail.Text = "Add an app to get started";
                location.Text = status.Text = "";
                edit.Enabled = remove.Enabled = access.Visible = false;
                return;
            }
            var instance = Live(selected);
            detail.Text = selected.Name + (instance == null ? "" : "    /    PID " + instance.pid);
            location.Text = selected.Folder;
            status.Text = Hint(selected);
            status.ForeColor = errors.ContainsKey(selected.Id) ? Color.Sienna : Style.Muted;
            edit.Enabled = true;
            remove.Enabled = instance == null && session != null && !pending.ContainsKey(selected.Id);
            access.Visible = instance != null && !String.IsNullOrEmpty(instance.url ?? selected.Url);
            access.Text = (instance != null && instance.url != null ? instance.copy : selected.CopyUrl)
                          ? "Copy API URL" : "Open UI";
            access.Enabled = !pending.ContainsKey(selected.Id);
        }

        internal void BuildMenu()
        {
            var old = menu.Items.Cast<ToolStripItem>().ToArray();
            menu.Items.Clear();
            foreach (var item in old) item.Dispose();
            menu.Items.Add("Open VRAMShift Unified Memory", null, delegate { Reveal(); });
            menu.Items.Add(new ToolStripSeparator());
            foreach (var row in Rows)
            {
                var item = menu.Items.Add(row.Toggle.Text + "  " + row.App.Name.Replace("&", "&&"),
                                          null, delegate { Toggle(row); });
                item.Tag = row.App;
                item.ToolTipText = row.Status.Text;
                item.Enabled = row.Toggle.Enabled;
            }
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Add app...", null, delegate { EditApp(null); });
            menu.Items.Add("Exit VRAMShift Unified Memory", null, delegate {
                if (editing) return;
                closing = true;
                Close();
                Application.ExitThread();
            });
        }

        void Reveal()
        {
            if (editing) return;
            Show();
            WindowState = FormWindowState.Normal;
            Activate();
            Probe();
        }

        void Access()
        {
            if (Selected == null || Live(Selected) == null) return;
            try
            {
                var instance = Live(Selected);
                var url = instance.url ?? Selected.Url;
                Uri address;
                if (!Uri.TryCreate(url, UriKind.Absolute, out address) ||
                    (address.Scheme != Uri.UriSchemeHttp && address.Scheme != Uri.UriSchemeHttps)) return;
                if (!(instance.url != null ? instance.copy : Selected.CopyUrl)) Process.Start(url);
                else
                {
                    Clipboard.SetText(url);
                    status.Text = "Copied " + url;
                }
            }
            catch (Exception ex) { Tell(ex.Message); }
        }

        void Tell(string message)
        {
            if (Visible) MessageBox.Show(this, message, Text, MessageBoxButtons.OK, MessageBoxIcon.Information);
            else if (icon != null) icon.ShowBalloonTip(3500, Text, message, ToolTipIcon.Info);
        }

        void Background(string command, Action<string, string> done)
        {
            ThreadPool.QueueUserWorkItem(delegate {
                string result = "", failure = "";
                try { result = controller(command); }
                catch (Exception ex) { failure = ex.Message; }
                try
                {
                    BeginInvoke((Action)delegate {
                        if (!IsDisposed && !closing) done(result, failure);
                    });
                }
                catch (InvalidOperationException) { }
            });
        }

        readonly HashSet<string> completed = new HashSet<string>();

        void Probe()
        {
            if (probing) return;
            probing = true;
            lastScan = DateTime.UtcNow;
            int version = revision;
            Background("rows", delegate(string result, string failure) {
                probing = false;
                if (revision != version) { Probe(); return; }
                try
                {
                    if (failure != "") throw new InvalidDataException(failure);
                    session = SessionStatus.Parse(result);
                    probeError = "";
                }
                catch (Exception ex) { session = null; probeError = ex.Message; }
                foreach (var key in completed) { pending.Remove(key); ports.Remove(key); }
                completed.Clear();
                Redraw();
            });
        }

        void Toggle(AppRow row)
        {
            var app = row.App;
            if (!Rows.Contains(row) || row.Action == 0 || pending.ContainsKey(app.Id)) return;
            SelectRow(app);
            bool direct = row.Action == 2 ? Live(app).adapter == "standalone" : app.Standalone;
            string action = row.Action == 2 ? (direct ? "terminate-" : "close-") + app.Id + "-" + Live(app).token :
                (direct ? "direct-" : "open-") + app.Id;
            if (row.Action == 2 && (direct || (Live(app).adapter ?? app.Adapter) == "cuda") &&
                MessageBox.Show(this, "End " + app.Name + "? Unsaved work in this process will be lost.",
                    Text, MessageBoxButtons.YesNo, MessageBoxIcon.Warning) != DialogResult.Yes) return;
            errors.Remove(app.Id);
            pending[app.Id] = action;
            ports[app.Id] = app.Service;
            revision++;
            Redraw();
            Background(action, delegate(string result, string failure) {
                if (failure != "") errors[app.Id] = failure;
                completed.Add(app.Id);
                revision++;
                Probe();
                if (failure != "") Tell(app.Name + Environment.NewLine + failure);
            });
        }

        void EditApp(Preset original)
        {
            if (editing) return;
            Reveal();
            editing = true;
            try
            {
                using (var dialog = new Editor(original ?? new Preset(), original == null))
                {
                    while (dialog.ShowDialog(this) == DialogResult.OK)
                    {
                        var proposed = new List<Preset>(apps);
                        var result = dialog.Result;
                        if (original == null) proposed.Add(result);
                        else proposed[apps.IndexOf(original)] = result;
                        try { Catalog.Save(path, proposed); }
                        catch (Exception ex) { MessageBox.Show(this, ex.Message, "Unable to save"); continue; }
                        apps.Clear();
                        apps.AddRange(proposed);
                        errors.Remove(result.Id);
                        Reload(result);
                        break;
                    }
                }
            }
            finally { editing = false; }
        }

        void RemoveApp()
        {
            var app = Selected;
            if (app == null || Live(app) != null || MessageBox.Show(this, "Remove " + app.Name + " from the tray menu?",
                Text, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
            try
            {
                var proposed = apps.Where(a => a != app).ToList();
                Catalog.Save(path, proposed);
                apps.Remove(app);
                Reload(null);
            }
            catch (Exception ex) { Tell(ex.Message); }
        }

        protected override void OnResize(EventArgs e)
        {
            base.OnResize(e);
            if (WindowState == FormWindowState.Minimized && icon != null) Hide();
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (!closing && e.CloseReason == CloseReason.UserClosing && icon != null)
            {
                e.Cancel = true;
                Hide();
            }
            base.OnFormClosing(e);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                timer.Dispose();
                if (icon != null) { icon.Visible = false; icon.Dispose(); }
                menu.Dispose();
            }
            base.Dispose(disposing);
        }
    }

    internal static class Program
    {
        [STAThread]
        static void Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            bool created;
            using (var single = new Mutex(true, @"Local\NVSwitchboard.Launcher.v1", out created))
            using (var signal = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\NVSwitchboard.Open.v1"))
            {
                if (!created) { signal.Set(); return; }
                try
                {
                    string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                    string path = Path.Combine(local, Directory.Exists(Path.Combine(local, "NVSwitchboard")) ? "NVSwitchboard" : "VRAMShift", "apps.xml");
                    var apps = Catalog.Read(path);
                    using (var main = new Tray(apps, path, signal, false))
                    {
                        if (args.Contains("--tray"))
                        {
                            main.FormClosed += delegate { Application.ExitThread(); };
                            Application.Run();
                        }
                        else Application.Run(main);
                    }
                }
                catch (Exception e) { MessageBox.Show(e.Message, "VRAMShift Unified Memory could not start"); }
            }
        }
    }
}
