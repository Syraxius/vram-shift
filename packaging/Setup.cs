using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Web.Script.Serialization;
using System.Windows.Forms;

// A version is immutable. Switching versions only changes the Start shortcut.
// The user catalog, logs and third-party programs live outside this tree.
class Setup
{
    public sealed class Package
    {
        public Dictionary<string,string> files { get; set; }
    }
    static readonly string Source = AppDomain.CurrentDomain.BaseDirectory;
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

    static void Install(string folder)
    {
        var files = Inventory(Source);
        if (!Directory.Exists(folder))
        {
            string stage = folder + "." + Guid.NewGuid().ToString("N");
            foreach (var file in files.Keys)
            {
                string target = Path.Combine(stage, file);
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                File.Copy(Path.Combine(Source, file), target);
            }
            Inventory(stage);
            Directory.Move(stage, folder);
        }
        Inventory(folder);
    }

    static void Uninstall(string folder)
    {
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
            link.WorkingDirectory = folder;
            link.Arguments = "";
            link.Save();
        }
        return (string)link.TargetPath;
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
                Shortcut(preview, folder);
                Install(second);
                Shortcut(preview, second);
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
                MessageBox.Show("Install or activate this version for the current user?\n\n" +
                "Yes   Install and add a Start menu shortcut\nNo    Remove only this version\nCancel   Leave everything unchanged\n\n" +
                "Close the tray and its apps before changing versions. Your app list is kept.",
                "VRAMShift development build", MessageBoxButtons.YesNoCancel);
            if (choice == DialogResult.Cancel) return 0;
            var shortcut = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "VRAMShift Preview.lnk");
            if (choice == DialogResult.Yes)
            {
                Install(folder);
                Shortcut(shortcut, folder);
                if (!silent) MessageBox.Show("Open VRAMShift Preview from Start.");
            }
            else if (Directory.Exists(folder))
            {
                Remove(folder, shortcut);
                if (!silent) MessageBox.Show("Removed this version. Your app list was kept.");
            }
            return 0;
        }
        catch (Exception e)
        {
            if (!silent) MessageBox.Show(e.Message, "VRAMShift setup");
            return 1;
        }
    }
}
