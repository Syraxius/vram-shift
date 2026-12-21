// Build with the .NET Framework csc and pass two trusted extracted kits.
// Exercise each version's installer in its own application directory. The
// shortcut and profile are always below a unique temporary directory.
using System;
using System.IO;
using System.Reflection;

public class InstallerFixture : MarshalByRefObject
{
    public object Run(string method, params string[] args)
    {
        string file = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "Setup.exe");
        var setup = Assembly.LoadFile(file).GetType("Setup", true);
        return setup.GetMethod(method, BindingFlags.NonPublic | BindingFlags.Static).Invoke(null, args);
    }

    static InstallerFixture Open(string source)
    {
        var setup = new AppDomainSetup { ApplicationBase = Path.GetFullPath(source) };
        var domain = AppDomain.CreateDomain("Installer", null, setup);
        return (InstallerFixture)domain.CreateInstanceFromAndUnwrap(
            typeof(InstallerFixture).Assembly.Location, typeof(InstallerFixture).FullName);
    }

    static void Check(bool passed)
    {
        if (!passed) throw new InvalidDataException("Unexpected installation or shortcut state");
    }

    [STAThread]
    public static void Main(string[] args)
    {
        if (args.Length != 2) throw new ArgumentException("Supply the older and newer kit directories");
        var old = Open(args[0]);
        var next = Open(args[1]);
        string root = Path.Combine(Path.GetTempPath(), "nvsb-upgrade-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        string first = Path.Combine(root, "first"), second = Path.Combine(root, "second");
        string catalog = Path.Combine(root, "apps.xml"), link = Path.Combine(root, "preview.lnk");
        string exe = "VRAMShift.exe";
        string legacy = File.Exists(Path.Combine(args[0], exe)) ? exe : "NVSwitchboard.exe";
        old.Run("Install", first);
        old.Run("Shortcut", link, first);
        Check((string)next.Run("Shortcut", link, null) == Path.Combine(first, legacy));
        File.WriteAllText(catalog, "<ArrayOfPreset><Preset><Name>Preserve</Name></Preset></ArrayOfPreset>");
        string original = File.ReadAllText(catalog);
        next.Run("Install", second);
        Check(File.ReadAllText(Path.Combine(first, "manifest.json")) !=
              File.ReadAllText(Path.Combine(second, "manifest.json")));
        next.Run("Shortcut", link, second);
        Check((string)next.Run("Shortcut", link, null) == Path.Combine(second, exe));
        old.Run("Install", first);
        old.Run("Shortcut", link, first);
        next.Run("Remove", second, link);
        Check(!Directory.Exists(second) && (string)next.Run("Shortcut", link, null) == Path.Combine(first, legacy));
        old.Run("Uninstall", first);
        Check(!Directory.Exists(first) && File.ReadAllText(catalog) == original);
        File.Delete(link);
        File.Delete(catalog);
        Directory.Delete(root);
        Console.WriteLine("PASS install, change active version, roll back, uninstall and preserve catalog");
    }
}
