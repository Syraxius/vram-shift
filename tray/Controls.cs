using System;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace VRAMShift
{
    internal static class Style
    {
        internal static readonly Color Ink = Color.FromArgb(23, 39, 60);
        internal static readonly Color Accent = Color.FromArgb(0, 110, 102);
        internal static readonly Color Muted = Color.FromArgb(76, 95, 115);
        internal static readonly Color Canvas = Color.FromArgb(245, 248, 251);

        [DllImport("user32.dll")]
        static extern bool DestroyIcon(IntPtr icon);
        internal static Icon MakeIcon()
        {
            using (var stream = typeof(Style).Assembly.GetManifestResourceStream("VRAMShift.png"))
            using (var mark = new Bitmap(stream))
            using (var bitmap = new Bitmap(mark, 64, 64))
            {
                IntPtr native = bitmap.GetHicon();
                try { return (Icon)Icon.FromHandle(native).Clone(); }
                finally { DestroyIcon(native); }
            }
        }

        internal static Label Label(Control owner, string text, int x, int y, int width,
                                    int height, float size, bool bold, Color color)
        {
            var label = new Label { Text = text, AutoSize = false, UseMnemonic = false,
                Bounds = new Rectangle(x, y, width, height), AutoEllipsis = true,
                TextAlign = ContentAlignment.MiddleLeft, ForeColor = color,
                Font = new Font("Segoe UI", size, bold ? FontStyle.Bold : FontStyle.Regular) };
            owner.Controls.Add(label);
            return label;
        }

        internal static Button Button(Control owner, string title, int x, int y, int width,
                                      EventHandler handler, bool primary = false)
        {
            var button = new Button {
                Text = title, Bounds = new Rectangle(x, y, width, 34), Cursor = Cursors.Hand,
                BackColor = primary ? Accent : Color.White, ForeColor = primary ? Color.White : Ink,
                Font = new Font("Segoe UI", 9, FontStyle.Bold), FlatStyle = FlatStyle.Flat
            };
            button.FlatAppearance.BorderColor = primary ? Accent : Color.FromArgb(201, 211, 222);
            if (primary) button.EnabledChanged += delegate {
                button.BackColor = button.Enabled ? Accent : Color.FromArgb(213, 222, 230);
                button.FlatAppearance.BorderColor = button.BackColor;
            };
            button.Click += handler;
            owner.Controls.Add(button);
            return button;
        }
    }

    internal sealed class Editor : Form
    {
        readonly Preset original;
        readonly TextBox title, file, arguments, folder, variables, url;
        readonly CheckBox standalone = new CheckBox();
        readonly CheckBox autoPin = new CheckBox();
        readonly NumericUpDown budget = new NumericUpDown();
        readonly CheckBox copy = new CheckBox();
        readonly ComboBox adapter = new ComboBox();
        readonly string[] modes = { "cuda", "llama", "comfy", "basalt" };
        readonly ComboBox rank = new ComboBox();
        internal Preset Result;

        TextBox Field(string label, string text, int y, int width)
        {
            Style.Label(this, label, 24, y, 485, 20, 9, true, Style.Ink);
            var box = new TextBox { Text = text, Bounds = new Rectangle(24, y+24, width, 26) };
            Controls.Add(box);
            return box;
        }

        internal Editor(Preset app, bool adding)
        {
            original = app;
            SuspendLayout();
            AutoScaleDimensions = new SizeF(96, 96);
            AutoScaleMode = AutoScaleMode.Dpi;
            Font = new Font("Segoe UI", 10);
            Text = adding ? "Add an app" : "Edit app";
            BackColor = Style.Canvas;
            ClientSize = new Size(536, 664);
            StartPosition = FormStartPosition.CenterParent;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = MinimizeBox = false;
            ShowInTaskbar = false;
            title = Field("Application name", app.Name, 16, 488);
            title.MaxLength = 64;
            file = Field("Application (.exe)", app.File, 79, 390);
            Style.Button(this, "Browse...", 424, 98, 88, delegate { Browse(); });
            arguments = Field("Arguments (optional)", app.Arguments, 144, 488);
            folder = Field("Working folder", app.Folder, 207, 390);
            Style.Button(this, "Browse...", 424, 226, 88, delegate {
                using (var dialog = new FolderBrowserDialog { SelectedPath = folder.Text })
                    if (dialog.ShowDialog(this) == DialogResult.OK) folder.Text = dialog.SelectedPath;
            });
            Style.Label(this, "GPU priority", 24, 272, 170, 20, 9, true, Style.Ink);
            rank.DropDownStyle = ComboBoxStyle.DropDownList;
            rank.Items.AddRange(new[] { "Low", "Normal", "High" });
            rank.SelectedIndex = app.Rank - 1;
            rank.SetBounds(24, 297, 146, 28);
            Controls.Add(rank);
            Style.Label(this, "Server integration", 188, 272, 320, 20, 9, true, Style.Ink);
            adapter.DropDownStyle = ComboBoxStyle.DropDownList;
            adapter.Items.AddRange(new[] { "CUDA only", "llama.cpp", "ComfyUI", "Basalt" });
            adapter.SelectedIndex = Math.Max(0, Array.IndexOf(modes, app.Adapter));
            adapter.SetBounds(188, 297, 324, 28);
            Controls.Add(adapter);
            url = Field("URL (optional)", app.Url, 332, 364);
            copy.Text = "Copy URL";
            copy.Checked = app.CopyUrl;
            copy.SetBounds(402, 355, 110, 27);
            Controls.Add(copy);
            variables = Field("Environment (one NAME=value per line)", app.Variables.Replace("\r\n", "\n")
                .Replace("\n", Environment.NewLine), 394, 488);
            variables.Multiline = true;
            variables.ScrollBars = ScrollBars.Vertical;
            variables.Height = 63;
            Style.Label(this, "Saved in plain text. Keep secrets in files. Use a CUDA executable.",
                24, 482, 488, 25, 9, false, Style.Muted);
            standalone.Text = "Launch without GPU sharing";
            standalone.Checked = app.Standalone;
            standalone.SetBounds(24, 514, 228, 28);
            Controls.Add(standalone);
            Style.Label(this, "VRAM MiB (0 = auto)", 257, 514, 144, 26, 9, true, Style.Ink);
            budget.Maximum = 20480;
            budget.Value = app.BudgetMiB;
            budget.SetBounds(402, 515, 110, 28);
            autoPin.Text = "Pin snapshot RAM for faster transfers";
            autoPin.Checked = app.AutoPin;
            autoPin.SetBounds(24, 546, 488, 26);
            Controls.Add(autoPin);
            Style.Label(this, "Locks up to 12.5% of RAM per app. A manual pin limit takes priority.",
                43, 572, 469, 22, 9, false, Style.Muted);
            autoPin.Enabled = budget.Enabled = rank.Enabled = !standalone.Checked;
            standalone.CheckedChanged += delegate { autoPin.Enabled = budget.Enabled = rank.Enabled = !standalone.Checked; };
            Controls.Add(budget);
            var cancel = Style.Button(this, "Cancel", 302, 611, 96, delegate { DialogResult = DialogResult.Cancel; });
            CancelButton = cancel;
            AcceptButton = Style.Button(this, adding ? "Add app" : "Save", 408, 611, 104,
                delegate { Confirm(); }, true);
            ResumeLayout(false);
        }

        internal void Browse()
        {
            using (var dialog = new OpenFileDialog { Title = "Choose an application",
                     Filter = "Applications (*.exe)|*.exe", CheckFileExists = true })
            {
                if (dialog.ShowDialog(this) != DialogResult.OK) return;
                if (String.IsNullOrWhiteSpace(title.Text))
                    title.Text = Path.GetFileNameWithoutExtension(dialog.FileName);
                file.Text = dialog.FileName;
                folder.Text = Path.GetDirectoryName(dialog.FileName);
            }
        }

        void Confirm()
        {
            Result = new Preset { Id = original.Id, Name = title.Text.Trim(), File = file.Text.Trim().Trim('"'),
                Arguments = arguments.Text, Folder = folder.Text.Trim().Trim('"'), Rank = rank.SelectedIndex + 1,
                Adapter = modes[adapter.SelectedIndex], Variables = variables.Text, AutoPin = autoPin.Checked,
                Url = url.Text.Trim(), CopyUrl = copy.Checked, Standalone = standalone.Checked, BudgetMiB = (int)budget.Value };
            try
            {
                if (String.IsNullOrWhiteSpace(Result.Folder) && File.Exists(Result.File))
                    Result.Folder = Path.GetDirectoryName(Result.File);
                Result.CheckFiles();
                DialogResult = DialogResult.OK;
            }
            catch (Exception error) { MessageBox.Show(this, error.Message, "Check app details"); }
        }
    }
}
