using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Windows.Forms;

namespace VRAMShift
{
    internal static class Tests
    {
        static int checks;
        static void Check(bool condition, string description)
        {
            if (!condition) throw new Exception(description);
            checks++;
        }

        static void Snapshot(Form form, string path)
        {
            form.ShowInTaskbar = false;
            form.Opacity = 0;
            form.StartPosition = FormStartPosition.Manual;
            form.Location = new Point(-12000, -12000);
            form.Show();
            Application.DoEvents();
            using (var image = new Bitmap(form.Width, form.Height))
            {
                form.DrawToBitmap(image, new Rectangle(0, 0, form.Width, form.Height));
                image.Save(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, Path.GetFileName(path)),
                    System.Drawing.Imaging.ImageFormat.Png);
            }
        }

        const string Token = "0123456789abcdef0123456789abcdef";
        const string Empty = "{\"instances\":{},\"outside\":[],\"context\":0}";
        const string Pair = "{\"instances\":{\"port18093\":{\"row\":\"mrf\",\"pid\":24,\"token\":\"" +
            Token + "\"},\"port8188\":{\"row\":\"image\",\"pid\":42,\"token\":\"" + Token +
            "\"}},\"outside\":[],\"context\":131072,\"owner\":\"port18093\"}";

        static void Select(Tray tray, string id)
        {
            tray.BuildMenu();
            tray.AppMenu.Items.Cast<ToolStripItem>().First(item =>
                item.Tag is Preset && ((Preset)item.Tag).Id == id).PerformClick();
        }

        static void ShowTest(Form form)
        {
            form.ShowInTaskbar = false;
            form.Opacity = 0;
            form.StartPosition = FormStartPosition.Manual;
            form.Location = new Point(-12000, -12000);
            form.Show();
            Application.DoEvents();
        }

        static void CheckLayout(Tray tray)
        {
            var detail = tray.Controls.OfType<Panel>().Single(panel =>
                panel.Controls.OfType<Button>().Any(b => b.Text == "Edit"));
            foreach (var app in tray.Rows)
            {
                tray.SelectRow(app.App);
                Check(detail.Controls.OfType<Button>().Single(b => b.Text == "Edit").Enabled,
                      "every row can be edited, even while running");
                var buttons = detail.Controls.OfType<Button>().Where(b => b.Visible).ToArray();
                foreach (var button in buttons)
                {
                    Check(!detail.Controls.OfType<Label>().Any(l => l.Visible &&
                          l.Bounds.IntersectsWith(button.Bounds)), "button clear of labels " + button.Text);
                    Check(!buttons.Any(other => other != button && other.Bounds.IntersectsWith(button.Bounds)),
                          "button clear of buttons " + button.Text);
                }
            }
        }

        static void Wait(Tray tray)
        {
            for (int i = 0; i < 250 && tray.Pending != 0; i++)
            {
                Application.DoEvents();
                System.Threading.Thread.Sleep(10);
            }
            Check(tray.Pending == 0, "row action completed");
        }

        static void Run(string work, bool preview)
        {
            for (int mask = 0; mask < 8; mask++)
                Check(Session.Action((mask & 1) != 0, (mask & 2) != 0, (mask & 4) != 0) ==
                      ((mask & 1) != 0 ? 0 : (mask & 2) != 0 ? 2 : (mask & 4) != 0 ? 0 : 1), "row action " + mask);
            var high = new Preset { Name = "Launch probe", Rank = 3, File = Application.ExecutablePath,
                Arguments = "--test \"args with spaces\"", Folder = work };
            using (var form = new Editor(new Preset(), true))
            {
                ShowTest(form);
                var fields = form.Controls.OfType<TextBox>().OrderBy(t => t.Top).ToArray();
                fields[0].Text = high.Name;
                fields[1].Text = high.File;
                fields[2].Text = high.Arguments;
                fields[3].Text = work;
                form.Controls.OfType<ComboBox>().OrderBy(b => b.Left).First().SelectedIndex = 2;
                form.AcceptButton.PerformClick();
                Check(form.DialogResult == DialogResult.OK && form.Result.Rank == 3
                    && form.Result.Name == high.Name && form.Result.Adapter == "cuda", "Add CUDA app form");
                high = form.Result;
            }
            var path = Path.Combine(work, "apps.xml");
            var apps = new List<Preset>();
            foreach (var id in new[] { "mrf", "base", "image", "deepseek", "unbound" })
            {
                var app = high.Copy();
                app.Name = app.Id = id;
                app.Adapter = id == "image" ? "comfy" : id == "mrf" || id == "base" ? "llama" : "basalt";
                app.Arguments = "--port " + (app.Adapter == "llama" ? "18093" : app.Adapter == "comfy" ? "8188" : "8090");
                app.Url = "http://127.0.0.1:8188/";
                apps.Add(app);
            }
            Catalog.Save(path, apps);
            apps.Add(high);
            Catalog.Save(path, apps);
            var loaded = Catalog.Read(path);
            Check(loaded.Count == 6 && loaded[5].Arguments == high.Arguments && loaded[5].Id == high.Id &&
                  loaded[5].Rank == 3 && loaded[5].Folder == work, "persisted app details");
            bool rejected = false;
            try { Catalog.Save(path, new List<Preset> { high, high }); }
            catch (InvalidDataException) { rejected = true; }
            Check(rejected && Catalog.Load(path).Count == 6, "invalid edit leaves previous file intact");
            rejected = false;
            try { Session.Run("close-image-1234 --other"); } catch (ArgumentException) { rejected = true; }
            Check(rejected, "invalid action rejected");
            using (var tray = new Tray(loaded, path, null, true,
                   c => "{\"instances\":{},\"outside\":[\"port18093\",\"port8090\"]}"))
            {
                Check(!tray.Rows[0].Toggle.Enabled && !tray.Rows[1].Toggle.Enabled &&
                      !tray.Rows[3].Toggle.Enabled && !tray.Rows[4].Toggle.Enabled, "no adoption of external ports");
                Check(tray.Rows[2].Toggle.Enabled && tray.Rows[5].Toggle.Enabled, "unoccupied rows available");
            }
            foreach (var app in loaded)
            {
                var actions = new List<string>();
                using (var tray = new Tray(loaded, path, null, true, command => {
                    if (command != "rows") lock (actions) { actions.Add(command); }
                    return Empty;
                }))
                {
                    ShowTest(tray);
                    tray.Rows.First(r => r.App == app).Toggle.PerformClick();
                    Select(tray, app.Id);
                    Wait(tray);
                    Check(actions.SequenceEqual(new[] { "open-" + app.Id }), "single shared start " + app.Name);
                }
            }
            foreach (string first in new[] { "mrf", "image" })
            {
                var actions = new List<string>();
                using (var tray = new Tray(loaded, path, null, true, command => {
                    lock (actions)
                    {
                        if (command == "rows") return actions.Count == 2 ? Pair : Empty;
                        actions.Add(command);
                        return "ok";
                    }
                }))
                {
                    Select(tray, first);
                    Select(tray, first == "image" ? "mrf" : "image");
                    Select(tray, "base");
                    Check(tray.Pending == 2, "both can start without waiting, conflicting variant blocked");
                    Wait(tray);
                    Check(actions.OrderBy(a => a).SequenceEqual(new[] { "open-image", "open-mrf" }), "two distinct starts");
                    Check(tray.Rows[0].Toggle.Text == "Stop" && tray.Rows[2].Toggle.Text == "Stop", "two independent stops");
                    Check(!tray.Rows[1].Toggle.Enabled && tray.Rows[1].Status.Text == "Port in use",
                          "idle variant is never marked running");
                }
            }
            foreach (string selected in new[] { "mrf", "image" })
            {
                var actions = new List<string>();
                string other = selected == "mrf" ? "image" : "mrf";
                using (var tray = new Tray(loaded, path, null, true, command => {
                    if (command != "rows") actions.Add(command);
                    return Pair;
                }))
                {
                    ShowTest(tray);
                    CheckLayout(tray);
                    tray.SelectRow(loaded.First(app => app.Id == other));
                    tray.Rows.First(r => r.App.Id == selected).Toggle.PerformClick();
                    Check(tray.Rows.First(r => r.App.Id == other).Toggle.Enabled, "other app stays usable");
                    Wait(tray);
                    Check(actions.SequenceEqual(new[] { "close-" + selected + "-" + Token }), "only clicked instance stops");
                    tray.BuildMenu();
                    Check(!tray.AppMenu.Items.Cast<ToolStripItem>().Any(item => item.Text == "Stop session"), "no group shutdown");
                }
            }
            using (var tray = new Tray(loaded, path, null, true, command => Pair.Replace("mrf", "base")))
            {
                Check(tray.Rows[1].Toggle.Text == "Stop" && !tray.Rows[0].Toggle.Enabled, "base owns only its row");
                Check(tray.Rows.All(r => r.Panel.Controls.OfType<Label>().Count() == 4 &&
                    r.Panel.Controls.OfType<Label>().Select(l => l.Top).Distinct().Count() == 1),
                    "single-line app names, process states, GPU states and priorities");
            }
            var plain = loaded[0].Copy();
            plain.Standalone = true;
            plain.BudgetMiB = 4096;
            plain.AutoPin = true;
            Catalog.Save(path, new List<Preset> {plain});
            var persisted = Catalog.Load(path).Single();
            Check(persisted.AutoPin, "opt-in pin policy survives restart");
            Check(persisted.Standalone && persisted.BudgetMiB == 4096, "explicit mode and budget persist");
            persisted.BudgetMiB = 44;
            try { persisted.Validate(); Check(false, "invalid budget refused"); }
            catch (InvalidDataException) { Check(true, "invalid budget refused"); }
            using (var tray = new Tray(new List<Preset> {plain}, path, null, true, command => Empty))
            {
                Check(tray.Rows[0].Status.Text == "Stopped" && tray.Rows[0].Gpu.Text == "Standalone",
                      "standalone is separate from process state");
            }
            var changed = loaded[0].Copy();
            changed.Name = "Edited server";
            changed.Arguments = "--port 19999";
            Check(Activity.Memory(1536).Contains("GiB"), "activity memory units");
            Check(Activity.DeviceLine(new Device {total=8192, free=4096}).Contains("free"), "device capacity");
            using (var viewer = new Activity()) {
                viewer.RefreshData(SessionStatus.Parse(Pair), new List<Preset>(), new Lab { done=1, total=2, state="Running", run=Token });
                viewer.RefreshData(null, new List<Preset>(), null);
            }
            Check(SessionStatus.Parse(Pair).Live(changed).token == Token, "edit retains the active launch token");
            foreach (var app in loaded)
            using (var form = new Editor(app, false))
            {
                ShowTest(form);
                Check(form.Controls.OfType<TextBox>().All(t => t.Enabled && !t.ReadOnly),
                      "all saved fields can be edited for " + app.Name);
                Check(form.Controls.OfType<Button>().All(b => b.Enabled), "all editor buttons enabled");
                form.AcceptButton.PerformClick();
                Check(form.Result.Id == app.Id && form.Result.Arguments == app.Arguments &&
                      form.Result.Adapter == app.Adapter, "editor round trip");
            }
            Catalog.Save(path, new List<Preset> { high });
            Check(Catalog.Read(path).Single().Id == high.Id, "custom-only catalog remains custom-only");
            Catalog.Save(path, new List<Preset>());
            Check(Catalog.Read(path).Count == 0, "removed apps stay removed");
            if (preview)
            {
                var fresh = Path.Combine(work, "first.xml");
                var defaults = Catalog.Read(fresh);
                Check(File.Exists(fresh) && defaults.All(app => app.Id.Length == 32), "first run stores ordinary rows");
                var changedDefault = defaults[0].Copy();
                changedDefault.Name = "Another name";
                changedDefault.Adapter = "cuda";
                changedDefault.File = high.File;
                changedDefault.Folder = work;
                changedDefault.Arguments = "--custom";
                changedDefault.Rank = 1;
                changedDefault.Variables = "OPTION=value";
                Catalog.Save(fresh, new List<Preset> { changedDefault });
                var saved = Catalog.Read(fresh).Single();
                Check(saved.Id == changedDefault.Id && saved.Adapter == "cuda" &&
                      saved.Arguments == "--custom" && saved.File == high.File &&
                      saved.Variables == "OPTION=value" && saved.Rank == 1 &&
                      saved.Name == "Another name", "a modified first-run row is never reset");
                foreach (var app in defaults) app.CheckFiles();
                Check(defaults[0].Name == "Muse Glimmer 1.5 mrfakename" && defaults[1].Name == "Muse Glimmer 1.5",
                      "two Glimmer rows");
                Check(defaults[0].Arguments.Contains("131072") && defaults[1].Arguments.Contains("131072") &&
                      defaults[1].Arguments.Contains("--lora-init-without-apply"), "base and mrf settings");
                Check(defaults[2].Folder.EndsWith(@"\ComfyUI"), "local ComfyUI path");
                using (var live = new Tray(defaults, path, null, true, command => Pair.Replace("mrf", defaults[0].Id).Replace("image", defaults[2].Id)))
                    Snapshot(live, "TrayRunning.png");
                using (var tray = new Tray(defaults, path, null, true))
                    Snapshot(tray, "TrayPreview.png");
                var examples = defaults.Select(a => a.Copy()).ToList();
                foreach (var app in examples) app.Folder = @"C:\LocalAI\Models";
                string previewData = Pair.Replace("mrf", examples[0].Id).Replace("image", examples[2].Id)
                    .Insert(1, "\"device\":{\"total\":24564,\"free\":5240,\"ram\":67492},")
                    .Replace("\"pid\":24", "\"pid\":4412,\"gpu\":\"Resident\",\"budget\":20480,\"mib\":16544,\"tracked\":16544")
                    .Replace("\"pid\":42", "\"pid\":6308,\"gpu\":\"Parked\",\"budget\":20480,\"mib\":16336,\"tracked\":16336,\"snapshot\":16336");
                using (var example = new Tray(examples, path, null, true, command => previewData))
                {
                    Check(example.Rows[2].Gpu.Text == "Parked" && example.Rows[2].Status.Text == "Running",
                          "parked workers stay running");
                    example.Controls.OfType<Label>().Single(l => l.Top == 516).Text = "Development build    /    Example session";
                    Snapshot(example, "Example.png");
                }
                using (var view = new Activity())
                {
                    view.RefreshData(SessionStatus.Parse(previewData), examples, null);
                    Snapshot(view, "MemoryPreview.png");
                }
                using (var editor = new Editor(new Preset(), true))
                    Snapshot(editor, "EditorPreview.png");
            }
            Console.WriteLine("PASS {0} Windows launcher checks", checks);
        }
        [STAThread]
        static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (var icon = Style.MakeIcon())
            using (var mark = icon.ToBitmap())
            {
                Check(mark.GetPixel(0, 0).A == 0 && mark.GetPixel(16, 21).B > 240 &&
                    mark.GetPixel(49, 20).G > 220, "The tray loads the blue V and mint arrow.");
            }
            var dir = Directory.CreateDirectory(Path.Combine(Path.GetTempPath(), "nvsb-tests-" + Guid.NewGuid().ToString("N")));
            try { Run(dir.FullName, args.Contains("--preview")); return 0; }
            catch (Exception error) { Console.Error.WriteLine(error); return 1; }
            finally
            {
                foreach (var file in dir.GetFiles()) file.Delete();
                dir.Delete();
            }
        }
    }
}
