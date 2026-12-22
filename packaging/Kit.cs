using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

class HardwareTest
{
    [STAThread]
    static int Main()
    {
#if STABILITY
        string question = "Start a 24-hour CUDA stability check on GPU 0? Two small workers will exchange the GPU every two minutes. " +
            "Keep the computer awake and plugged in. You can stop the check at any time.\n\n";
        string options = " --rounds 721 --duration-seconds 86400";
        string prefix = "stability-";
#else
        string question = "Run a small CUDA memory test on GPU 0? Keep the GPU free for the test. ";
        string options = "";
        string prefix = "hardware-";
#endif
        if (MessageBox.Show(question +
            "The local report contains the OS, GPU, driver and test counters. Nothing is uploaded.",
            "VRAMShift Unified Memory hardware check", MessageBoxButtons.OKCancel) != DialogResult.OK) return 0;
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string path = Path.Combine(local,
            Directory.Exists(Path.Combine(local, "NVSwitchboard")) ? "NVSwitchboard" : "VRAMShift", "diagnostics");
        Directory.CreateDirectory(path);
        string report = Path.Combine(path, prefix + DateTime.Now.ToString("yyyyMMdd-HHmmss-fff") + ".json");
        var info = new ProcessStartInfo(Path.Combine(root, "vramshiftctl.exe"),
            "check --gpu" + options + " --report \"" + report + "\"") {
            WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardError = true, RedirectStandardOutput = true
        };
        using (var test = Process.Start(info))
        {
            var error = test.StandardError.ReadToEndAsync();
            var output = test.StandardOutput.ReadToEndAsync();
#if STABILITY
            string stop = Path.ChangeExtension(report, "stop");
            using (var window = new Form { Text = "VRAMShift Unified Memory stability check", Width = 470, Height = 175,
                                            MaximizeBox = false, StartPosition = FormStartPosition.CenterScreen })
            using (var timer = new Timer { Interval = 1000 })
            {
                var label = new Label { Left = 18, Top = 16, Width = 412, Height = 55 };
                var cancel = new Button { Left = 18, Top = 80, Width = 135, Height = 30, Text = "Stop check" };
                window.Controls.AddRange(new Control[] { label, cancel });
                cancel.Click += delegate { window.Close(); };
                window.FormClosing += delegate(object sender, FormClosingEventArgs e) {
                    if (test.HasExited || e.CloseReason == CloseReason.WindowsShutDown) return;
                    e.Cancel = true;
                    File.WriteAllText(stop, "");
                    cancel.Enabled = false;
                    label.Text = "Stopping the test workers...";
                };
                timer.Tick += delegate {
                    if (test.HasExited) { window.Close(); return; }
                    if (cancel.Enabled)
                        label.Text = "Running for " + (DateTime.Now - test.StartTime).ToString(@"d\.hh\:mm\:ss") +
                            " of 24 hours.\nYou can minimize this window. Keep the computer awake.";
                };
                timer.Start();
                Application.Run(window);
            }
#endif
            test.WaitForExit();
            string result = test.ExitCode == 0 ? "Passed." : "Check failed.\n" + error.Result + output.Result;
#if STABILITY
            if (File.Exists(stop)) result = "Stopped. This check is incomplete.";
            else if (test.ExitCode == 0) result = "24-hour run finished. Review memory and handle counts before qualifying this build.";
#endif
            MessageBox.Show(result +
                "\nReview your report locally before sharing.\n" + report, "VRAMShift Unified Memory");
            return test.ExitCode;
        }
    }
}
