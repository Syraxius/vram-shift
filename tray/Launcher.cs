using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Xml;
using System.Xml.Serialization;

namespace VRAMShift
{
    public sealed class Preset
    {
        public string Id = Guid.NewGuid().ToString("N");
        public string Name = "";
        public string File = "";
        public string Arguments = "";
        public string Folder = "";
        public int Rank = 2;

        public string Adapter = "cuda";
        public string Variables = "";
        public string Url = "";
        public bool CopyUrl;
        public bool Standalone;
        public int BudgetMiB;
        public bool AutoPin;
        public string Priority { get { return new[] { "", "Low", "Normal", "High" }[Rank]; } }

        internal string Service
        {
            get
            {
                var match = Regex.Match(Arguments, @"(?:^|\s)--port(?:=|\s+)""?([0-9]{1,5})""?(?:\s|$)");
                return match.Success ? "port" + Int32.Parse(match.Groups[1].Value) : Id;
            }
        }

        public Preset Copy() { return (Preset)MemberwiseClone(); }

        public void Validate()
        {
            if (!Regex.IsMatch(Id ?? "", @"\A[a-z0-9_]{1,64}\z"))
                throw new InvalidDataException("Invalid app ID.");
            Uri address;
            if (!String.IsNullOrEmpty(Url) && (!Uri.TryCreate(Url, UriKind.Absolute, out address) ||
                (address.Scheme != Uri.UriSchemeHttp && address.Scheme != Uri.UriSchemeHttps)))
                throw new InvalidDataException("Use an HTTP or HTTPS address.");
            if (String.IsNullOrWhiteSpace(Name) || Name.Length > 64 ||
                Name.IndexOfAny(new[] { '\n', '\r' }) >= 0)
                throw new InvalidDataException("Enter a name of up to 64 characters.");
            if (BudgetMiB != 0 && (BudgetMiB < 256 || BudgetMiB > 20480))
                throw new InvalidDataException("Choose Auto (0) or a GPU budget between 256 and 20480 MiB.");
            if (Standalone && Adapter == "basalt")
                throw new InvalidDataException("The Basalt bridge requires sharing. Choose a direct executable for standalone use.");
            if (Rank < 1 || Rank > 3) throw new InvalidDataException("Invalid priority.");
            if (!Absolute(File) || !File.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Choose an executable using its full path.");
            if (!Absolute(Folder)) throw new InvalidDataException("Choose a working folder.");
            if (Arguments == null || Arguments.IndexOfAny(new[] { '\n', '\r', '\0' }) >= 0)
                throw new InvalidDataException("Use one line of arguments.");
        }

        static bool Absolute(string path)
        {
            return !String.IsNullOrEmpty(path) && Path.IsPathRooted(path)
                && Path.GetPathRoot(path).Length >= 3 && path.IndexOf('"') < 0;
        }

        public void CheckFiles()
        {
            Validate();
            if (!System.IO.File.Exists(File)) throw new FileNotFoundException("Missing executable: " + File);
            if (!Directory.Exists(Folder)) throw new DirectoryNotFoundException("Missing folder: " + Folder);
        }
    }

    internal static class Catalog
    {
        internal static List<Preset> Discover()
        {
            var apps = new JavaScriptSerializer().Deserialize<List<Preset>>(Session.Run("catalog"));
            Validate(apps);
            return apps;
        }

        public static List<Preset> Read(string path)
        {
            if (File.Exists(path)) return Load(path);
            var apps = Discover();
            Save(path, apps);
            return apps;
        }

        public static void Validate(List<Preset> apps)
        {
            var ids = new HashSet<string>();
            var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (Preset app in apps)
            {
                app.Validate();
                if (!ids.Add(app.Id)) throw new InvalidDataException("Duplicate app ID.");
                if (!names.Add(app.Name)) throw new InvalidDataException("Use a unique preset name.");
            }
        }

        public static List<Preset> Load(string path)
        {
            using (var input = XmlReader.Create(path, new XmlReaderSettings {
                DtdProcessing = DtdProcessing.Prohibit, XmlResolver = null, MaxCharactersInDocument = 1048576 }))
            {
                var apps = (List<Preset>)new XmlSerializer(typeof(List<Preset>)).Deserialize(input);
                Validate(apps);
                return apps;
            }
        }

        public static void Save(string path, List<Preset> apps)
        {
            Validate(apps);
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            string tmp = path + "." + Guid.NewGuid().ToString("N");
            try
            {
                using (var stream = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    new XmlSerializer(typeof(List<Preset>)).Serialize(stream, apps);
                if (new FileInfo(tmp).Length > 1048576) throw new InvalidDataException("Preset file exceeds 1 MiB.");
                if (File.Exists(path)) File.Replace(tmp, path, null);
                else File.Move(tmp, path);
            }
            finally { if (File.Exists(tmp)) File.Delete(tmp); }
        }
    }

    internal sealed class Instance
    {
        public string row { get; set; }
        public string token { get; set; }
        public int pid { get; set; }
        public int rank { get; set; }
        public string gpu { get; set; }
        public int mib { get; set; }
        public int tracked { get; set; }
        public int pinned { get; set; }
        public int retained { get; set; }
        public int snapshot { get; set; }
        public int budget { get; set; }
        public int age { get; set; }
        public string adapter { get; set; }
        public string url { get; set; }
        public bool copy { get; set; }
    }

    internal sealed class SessionStatus
    {
        public Dictionary<string, Instance> instances { get; set; }
        public string[] outside { get; set; }
        public string owner { get; set; }
        public int context { get; set; }
        public bool legacy { get; set; }
        public Device device { get; set; }
        public Transfer[] transfers { get; set; }

        internal static SessionStatus Parse(string response)
        {
            var state = new JavaScriptSerializer().Deserialize<SessionStatus>(response);
            if (state == null || state.instances == null || state.outside == null ||
                state.instances.Values.Any(i => i == null || i.pid <= 0 ||
                    (!state.legacy && !Regex.IsMatch(i.token ?? "", @"\A[a-f0-9]{32}\z"))))
                throw new InvalidDataException("Invalid controller status.");
            return state;
        }

        internal Instance Live(Preset app)
        {
            return instances.Values.FirstOrDefault(i => i.row == app.Id);
        }
    }

    internal static class Session
    {
        internal static int Action(bool busy, bool owned, bool occupied)
        {
            return Policy.Actions[(busy ? 1 : 0) + (owned ? 2 : 0) + (occupied ? 4 : 0)] - '0';
        }

        internal static string Run(string action)
        {
            const string row = "[a-z0-9_]{1,64}";
            if (action != "catalog" && action != "rows" && action != "diagnostics" &&
                !Regex.IsMatch(action, @"\A((open|direct)-" + row + "|(close|terminate)-" + row + @"-[0-9a-f]{32})\z"))
                throw new ArgumentException("Unknown managed action.");
            string root = Environment.GetEnvironmentVariable("VRAMSHIFT_COMFY_ROOT") ??
                          Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), @"local-ai\image");
            var python = Path.Combine(root, @".venv\Scripts\python.exe");
            var packaged = AppDomain.CurrentDomain.BaseDirectory;
            if (File.Exists(Path.Combine(packaged, @"python\python.exe")))
            {
                root = packaged;
                python = Path.Combine(root, @"python\python.exe");
            }
            if (!File.Exists(python) || !File.Exists(Installation.Controller))
                throw new FileNotFoundException("Cannot find the VRAMShift runtime or controller.");
            var cmd = new ProcessStartInfo(python,
                "-B -u -X utf8 \"" + Installation.Controller + "\" " + action) {
                CreateNoWindow = true, UseShellExecute = false, WorkingDirectory = root,
                RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = System.Text.Encoding.UTF8,
                StandardErrorEncoding = System.Text.Encoding.UTF8
            };
            cmd.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            cmd.EnvironmentVariables.Remove("PYTHONPATH");
            using (var proc = Process.Start(cmd))
            {
                var error = new System.Text.StringBuilder();
                proc.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) {
                    if (e.Data != null) error.AppendLine(e.Data);
                };
                proc.BeginErrorReadLine();
                var response = proc.StandardOutput.ReadToEnd().Trim();
                proc.WaitForExit();
                if (proc.ExitCode != 0)
                    throw new InvalidOperationException(error.Length > 0 ? error.ToString().Trim() :
                        "Session command failed. Check the local broker log.");
                return response;
            }
        }
    }
}
