using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("GameDock")]
[assembly: AssemblyDescription("GameDock 游戏启动器")]
[assembly: AssemblyProduct("GameDock")]
[assembly: AssemblyCompany("GameDock")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

internal static class Program
{
    public static string Home;
    public static string Runtime;
    const string Single = @"Local\GameDock.Desktop.1";
    static readonly Assembly Self = Assembly.GetExecutingAssembly();

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr LoadLibraryW(string path);
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    static extern int SetCurrentProcessExplicitAppUserModelID(string id);

    [STAThread]
    static int Main(string[] args)
    {
        bool check = Array.IndexOf(args, "--self-test") >= 0;
        try
        {
            Home = ChooseHome(check);
            SetCurrentProcessExplicitAppUserModelID("GameDock.Desktop");
            if (check)
            {
                Initialize();
                using (Process child = Worker(true))
                {
                    var output = child.StandardOutput.ReadToEndAsync();
                    var error = child.StandardError.ReadToEndAsync();
                    if (!child.WaitForExit(180000)) throw new TimeoutException("桌面自检超时");
                    File.WriteAllText(Path.Combine(Home, "check.json"), output.Result, Encoding.UTF8);
                    if (child.ExitCode != 0) throw new InvalidOperationException(error.Result);
                    return 0;
                }
            }
            bool first;
            using (var activate = new EventWaitHandle(false, EventResetMode.AutoReset, Single + ".show"))
            using (var instance = new Mutex(true, Single, out first))
            {
                if (!first) { activate.Set(); return 0; }
                try
                {
                    Initialize();
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    RunWindow(activate);
                }
                finally { instance.ReleaseMutex(); }
            }
            return 0;
        }
        catch (Exception ex)
        {
            Log(ex.ToString());
            if (check) { Console.OutputEncoding = Encoding.UTF8; Console.Error.WriteLine(ex.ToString()); }
            if (!check) MessageBox.Show(ex.GetBaseException().Message + "\n\n诊断目录  " + Home,
                "GameDock 启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    static string ChooseHome(bool check)
    {
        if (check && Environment.GetEnvironmentVariable("GAMEDOCK_BUILD_CHECK") == "1")
        {
            string target = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "check");
            Directory.CreateDirectory(target);
            return target;
        }
        string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "GameDock");
        try
        {
            Directory.CreateDirectory(dir);
            string probe = Path.Combine(dir, Guid.NewGuid().ToString("N")+".tmp");
            using (File.Create(probe, 32, FileOptions.DeleteOnClose)) {}
            return dir;
        }
        catch (UnauthorizedAccessException) {}
        catch (IOException) {}
        throw new IOException("无法创建 GameDock 本地应用数据目录，请检查当前用户本地应用数据的写入权限。");
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static void RunWindow(EventWaitHandle activation)
    {
        using (var window = new LauncherWindow(activation)) Application.Run(window);
    }

    static void Initialize()
    {
        // 每一版内嵌文件都有独立目录。校验、修复程序文件，不触碰用户配置及游戏数据。
        string digest;
        using (var reader = new StreamReader(Self.GetManifestResourceStream("files")))
        {
            digest = reader.ReadLine();
            Runtime = Path.Combine(Home, "runtime", digest.Substring(0, 20));
            Directory.CreateDirectory(Runtime);
            using (var zip = new ZipArchive(Self.GetManifestResourceStream("bundle"), ZipArchiveMode.Read))
            {
                foreach (var item in zip.Entries)
                {
                    string expected = reader.ReadLine();
                    string path = Path.GetFullPath(Path.Combine(Runtime, item.FullName));
                    if (!path.StartsWith(Runtime + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                        throw new InvalidDataException("无效的程序文件名");
                    if (File.Exists(path) && Matches(path, expected)) continue;
                    Directory.CreateDirectory(Path.GetDirectoryName(path));
                    string tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
                    item.ExtractToFile(tmp);
                    if (!Matches(tmp, expected)) throw new InvalidDataException("安装包校验失败 " + item.Name);
                    if (File.Exists(path)) File.Replace(tmp, path, null);
                    else File.Move(tmp, path);
                }
            }
        }
        AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs e)
        {
            string name = new AssemblyName(e.Name).Name;
            if (name != "Microsoft.Web.WebView2.Core" && name != "Microsoft.Web.WebView2.WinForms") return null;
            return Assembly.LoadFrom(Path.Combine(Runtime, name + ".dll"));
        };
        if (LoadLibraryW(Path.Combine(Runtime, "WebView2Loader.dll")) == IntPtr.Zero)
            throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
    }

    static bool Matches(string path, string expected)
    {
        using (var sha = SHA256.Create())
        using (var file = File.OpenRead(path))
            return BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "") == expected;
    }

    public static Process Worker(bool check)
    {
        var start = new ProcessStartInfo {
            FileName = Path.Combine(Runtime, "python.exe"),
            WorkingDirectory = Runtime,
            Arguments = "-B -u app\\game_tasks\\desktop\\worker.py" + (check ? " --check" : ""),
            UseShellExecute = false, CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        start.EnvironmentVariables["GAMEDOCK_DATA_DIR"] = Path.Combine(Home, "data", "game_tasks");
        return Process.Start(start);
    }

    public static void Log(string message)
    {
        try
        {
            var path = Path.Combine(Home, "launcher.log");
            if (File.Exists(path) && new FileInfo(path).Length > 300000)
                File.WriteAllText(path, "", Encoding.UTF8);
            File.AppendAllText(path, DateTime.Now.ToString("s", CultureInfo.InvariantCulture)
                + "  " + message + Environment.NewLine, Encoding.UTF8);
        }
        catch (ArgumentException) {}
        catch (IOException) {}
        catch (UnauthorizedAccessException) {}
    }
}
