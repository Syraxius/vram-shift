using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Web.Script.Serialization;
using System.Windows.Forms;

// Each version is immutable. The per-user sharing preference lives outside it.
// The user catalog, logs and third-party programs live outside this tree.
class Setup
{
    public sealed class Package
    {
        public Dictionary<string,string> files { get; set; }
    }
#if !BUNDLED
    static readonly string Source = AppDomain.CurrentDomain.BaseDirectory;
#endif
    static readonly string Id = Identity.Hash.Substring(0, 16);

    static string Digest(string file)
    {
        using (var sha = SHA256.Create())
        using (var input = File.OpenRead(file))
            return BitConverter.ToString(sha.ComputeHash(input)).Replace("-", "").ToLowerInvariant();
    }

    static Dictionary<string,string> Inventory(string path)
    {
        var manifest = Path.Combine(path, "manifest.json");
        if (Digest(manifest) != Identity.Hash) throw new InvalidDataException("Unexpected package manifest.");
        var files = new JavaScriptSerializer().Deserialize<Package>(File.ReadAllText(manifest)).files;
        files.Add("manifest.json", Identity.Hash);
        foreach (var entry in files)
        {
            string file = Path.GetFullPath(Path.Combine(path, entry.Key));
            if (!file.StartsWith(path.TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase) ||
                Digest(file) != entry.Value) throw new InvalidDataException("Failed file check for " + entry.Key);
        }
        return files;
    }

#if BUNDLED
    // The installer carries the portable archive as data. Never run its Setup.exe.
    static void Extract(string stage)
    {
        using (var input = typeof(Setup).Assembly.GetManifestResourceStream("portable.zip"))
        using (var zip = new System.IO.Compression.ZipArchive(input))
        {
            foreach (var item in zip.Entries)
            {
                if (item.FullName == "Setup.exe") continue;
                var target = Path.GetFullPath(Path.Combine(stage, item.FullName));
                if (!target.StartsWith(stage + "\\", StringComparison.OrdinalIgnoreCase) ||
                    item.FullName.Contains(":") || item.Name.Length == 0)
                    throw new InvalidDataException("Unexpected archive path.");
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                using (var source = item.Open())
                using (var dest = new FileStream(target, FileMode.CreateNew, FileAccess.Write))
                    source.CopyTo(dest);
            }
            var files = Inventory(stage);
            if (files.Count != zip.Entries.Count - 1 || zip.GetEntry("Setup.exe") == null)
                throw new InvalidDataException("Unexpected archive contents.");
        }
    }
#endif

    static void Install(string folder)
    {
#if !BUNDLED
        var files = Inventory(Source);
#endif
        if (!Directory.Exists(folder))
        {
            string stage = folder + "." + Guid.NewGuid().ToString("N");
            Directory.CreateDirectory(stage);
            try
            {
#if BUNDLED
                Extract(stage);
#else
                foreach (var file in files.Keys)
                {
                    string target = Path.Combine(stage, file);
                    Directory.CreateDirectory(Path.GetDirectoryName(target));
                    File.Copy(Path.Combine(Source, file), target);
                }
                Inventory(stage);
#endif
                Directory.Move(stage, folder);
            }
            finally
            {
                if (Directory.Exists(stage)) Directory.Delete(stage, true);
            }
        }
        Inventory(folder);
    }

    static void Uninstall(string folder)
    {
        var autoDll = Path.Combine(folder, "build", "nvsb-apps.dll");
        var autoHome = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "vramshift-auto");
        if (String.Equals(Environment.GetEnvironmentVariable("CUDA_INJECTION64_PATH", EnvironmentVariableTarget.User),
                          autoDll, StringComparison.OrdinalIgnoreCase) ||
            new[] { "enabled", "login" }.Any(name => File.Exists(Path.Combine(autoHome, name)) &&
                String.Equals(File.ReadAllText(Path.Combine(autoHome, name)), autoDll, StringComparison.OrdinalIgnoreCase)))
            throw new InvalidOperationException("Turn off Automatic in VRAMShift and close its CUDA apps before removing this version.");
        var files = Inventory(folder);
        var parents = new HashSet<string>();
        foreach (var file in files.Keys)
        {
            string path = Path.Combine(folder, file);
            File.Delete(path);
            for (var parent = Path.GetDirectoryName(path); parent != folder; parent = Path.GetDirectoryName(parent))
                parents.Add(parent);
        }
        foreach (string parent in parents.OrderByDescending(x => x.Length))
            if (!Directory.EnumerateFileSystemEntries(parent).Any()) Directory.Delete(parent);
        if (!Directory.EnumerateFileSystemEntries(folder).Any()) Directory.Delete(folder);
    }

    static string Shortcut(string path, string folder = null)
    {
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic link = shell.CreateShortcut(path);
        if (folder != null)
        {
            link.TargetPath = Path.Combine(folder, "VRAMShift.exe");
            link.Description = "VRAMShift Unified Memory";
            link.WorkingDirectory = folder;
            link.Arguments = "";
            link.Save();
        }
        return (string)link.TargetPath;
    }

    // Replace only an earlier installer shortcut pointing into our own versions directory.
    static void PublishShortcut(string folder, string shortcut, string legacy)
    {
        Shortcut(shortcut, folder);
        if (!File.Exists(legacy)) return;
        string target = Shortcut(legacy);
        if (String.IsNullOrEmpty(target) || !Path.IsPathRooted(target)) return;
        string oldFolder = Path.GetDirectoryName(target);
        if (String.Equals(Path.GetFileName(target), "VRAMShift.exe", StringComparison.OrdinalIgnoreCase)
            && String.Equals(Path.GetDirectoryName(oldFolder), Path.GetDirectoryName(folder), StringComparison.OrdinalIgnoreCase)
            && File.Exists(Path.Combine(oldFolder, "manifest.json")))
            File.Delete(legacy);
    }

    static void Remove(string folder, string shortcut)
    {
        Uninstall(folder);
        if (File.Exists(shortcut) && String.Equals(Shortcut(shortcut), Path.Combine(folder, "VRAMShift.exe"),
                StringComparison.OrdinalIgnoreCase))
            File.Delete(shortcut);
    }

    [STAThread]
    static int Main(string[] args)
    {
        bool test = args.SequenceEqual(new[] { "--test" });
        bool install = args.SequenceEqual(new[] { "--install" });
        bool remove = args.SequenceEqual(new[] { "--remove" });
        bool silent = test || install || remove;
        if (args.Length != 0 && !silent) return 2;
        try
        {
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string root = test ? Path.Combine(Path.GetTempPath(), "vramshift-" + Guid.NewGuid().ToString("N")) :
                Path.Combine(local, Directory.Exists(Path.Combine(local, "NVSwitchboard")) ? "NVSwitchboard" : "VRAMShift", "versions");
            string folder = Path.Combine(root, Id);
            if (test)
            {
                // Exercise both version slots with the same verified payload.
                string second = Path.Combine(root, "second");
                string preview = Path.Combine(root, "preview.lnk");
                string catalog = Path.Combine(root, "apps.xml");
                Install(folder);
                if (File.Exists(catalog)) return 1;
                File.WriteAllText(catalog, "test");
                string legacy = Path.Combine(root, "old.lnk");
                Shortcut(legacy, folder);
                Install(second);
                PublishShortcut(second, preview, legacy);
                if (File.Exists(legacy)) return 1;
                Shortcut(legacy, root);
                PublishShortcut(second, preview, legacy);
                if (!File.Exists(legacy)) return 1;
                File.Delete(legacy);
                if (Shortcut(preview) != Path.Combine(second, "VRAMShift.exe")) return 1;
                Install(folder);
                Shortcut(preview, folder);
                Remove(second, preview);
                if (Directory.Exists(second) || Shortcut(preview) != Path.Combine(folder, "VRAMShift.exe")) return 1;
                string extra = Path.Combine(folder, "local.txt");
                File.WriteAllText(extra, "preserve");
                Remove(folder, preview);
                if (File.Exists(preview) || File.ReadAllText(extra) != "preserve" || File.ReadAllText(catalog) != "test") return 1;
                File.Delete(extra);
                Directory.Delete(folder);
                File.Delete(catalog);
                Directory.Delete(root);
                return 0;
            }
            var choice = install ? DialogResult.Yes : remove ? DialogResult.No :
#if BUNDLED
                MessageBox.Show("Install and open VRAMShift Unified Memory for this user?\n\n" +
                "Finish GPU jobs and quit VRAMShift first. Your settings and models will be kept.\n\n" +
                "On first launch, VRAMShift checks your GPU before turning on sharing. If you turned sharing off, it stays off.",
                "Install VRAMShift Unified Memory", MessageBoxButtons.OKCancel, MessageBoxIcon.Information);
            if (choice == DialogResult.OK) choice = DialogResult.Yes;
#else
                MessageBox.Show("Install or activate this version for the current user?\n\n" +
                "Yes   Install and add a Start menu shortcut\nNo    Remove only this version\nCancel   Leave everything unchanged\n\n" +
                "On first launch, VRAMShift checks your GPU before turning on sharing. If you turned sharing off, it stays off.\n" +
                "Close the tray and its apps before changing versions. Your settings are kept.",
                "VRAMShift Unified Memory development build", MessageBoxButtons.YesNoCancel);
#endif
            if (choice == DialogResult.Cancel) return 0;
            var programs = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
            var shortcut = Path.Combine(programs, "VRAMShift Unified Memory Preview.lnk");
            if (choice == DialogResult.Yes)
            {
                Install(folder);
                PublishShortcut(folder, shortcut, Path.Combine(programs, "VRAMShift Preview.lnk"));
                if (!silent)
                {
                    // Launch only the installed, verified desktop. Automated installs
                    // stay silent so headless clients can run their own idle check.
                    try
                    {
                        System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo {
                            FileName = Path.Combine(folder, "VRAMShift.exe"),
                            WorkingDirectory = folder,
                            UseShellExecute = false
                        });
                    }
                    catch (Exception)
                    {
                        MessageBox.Show("Installation complete. Open VRAMShift Unified Memory Preview from Start to check your GPU.");
                    }
                }
            }
            else if (Directory.Exists(folder))
            {
                Remove(folder, shortcut);
                if (!silent) MessageBox.Show("Removed this version. Your settings were kept.");
            }
            return 0;
        }
        catch (Exception e)
        {
            if (!silent) MessageBox.Show(e.Message, "VRAMShift Unified Memory setup");
            return 1;
        }
    }
}
