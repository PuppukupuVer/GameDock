using System;
using System.Collections.Generic;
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
using System.Web.Script.Serialization;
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
    static string InstallRoot;
    const string EntryPoint = "app/game_tasks/desktop/worker.py";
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
            string restart;
            using (var activate = new EventWaitHandle(false, EventResetMode.AutoReset, Single + ".show"))
            using (var instance = new Mutex(true, Single, out first))
            {
                if (!first) { activate.Set(); return 0; }
                try
                {
                    Initialize();
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    restart = RunWindow(activate);
                }
                finally { instance.ReleaseMutex(); }
            }
            // 旧窗口、worker 和单实例句柄均已释放，避免新版仅唤醒旧窗口就退出。
            if (restart != null)
            {
                var start = new ProcessStartInfo {
                    FileName = CheckedUpdateHost(restart), WorkingDirectory = restart, UseShellExecute = false
                };
                using (Process next = Process.Start(start))
                    if (next == null) throw new InvalidOperationException("无法启动新版 GameDock，原目录已保留。");
            }
            return 0;
        }
        catch (Exception ex)
        {
            Log(ex.ToString());
            if (check)
            {
                byte[] error = Encoding.UTF8.GetBytes(ex.ToString() + Environment.NewLine);
                using (Stream stderr = Console.OpenStandardError())
                    stderr.Write(error, 0, error.Length);
            }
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
    static string RunWindow(EventWaitHandle activation)
    {
        using (var window = new LauncherWindow(activation))
        {
            Application.Run(window);
            return window.RestartDirectory;
        }
    }

    internal static string CheckedUpdateHost(string directory)
    {
        string parent = Path.GetDirectoryName(InstallRoot);
        if (Self.GetManifestResourceInfo("bundle") != null || parent == null
            || String.IsNullOrEmpty(directory) || Path.GetFullPath(directory) != directory
            || !String.Equals(Path.GetDirectoryName(directory), parent, StringComparison.OrdinalIgnoreCase)
            || String.Equals(directory, InstallRoot, StringComparison.OrdinalIgnoreCase)
            || !System.Text.RegularExpressions.Regex.IsMatch(Path.GetFileName(directory), @"\AGameDock-[a-zA-Z0-9_-]+\z"))
            throw new InvalidDataException("新版必须位于当前安装目录旁的独立 GameDock 目录。");
        CheckedAttributes(directory);
        string host = Path.Combine(directory, "GameDock.exe");
        CheckedAttributes(host);
        if (!Matches(host, FileDigest(Self.Location)))
            throw new InvalidDataException("新版 GameDock.exe 与当前宿主不一致，已取消切换。");
        return host;
    }

    static void Initialize()
    {
        // 由编译时资源决定发行方式。分层版校验失败时不回退到本机旧缓存。
        if (Self.GetManifestResourceInfo("bundle") != null)
        {
            ExtractBundle();
            InstallRoot = Runtime;
        }
        else
        {
            InstallRoot = Path.GetDirectoryName(Self.Location);
            VerifyInstallation(InstallRoot);
            Runtime = Path.Combine(InstallRoot, "runtime");
            // CLR 会先探测 EXE 目录，再触发 AssemblyResolve。预先加载校验过的程序集。
            foreach (string name in new[] { "Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll" })
            {
                string path = Path.Combine(Runtime, name);
                if (!String.Equals(Assembly.LoadFrom(path).Location, path, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("WebView2 程序集路径异常 " + name);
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

    static FileAttributes CheckedAttributes(string path)
    {
        FileAttributes attributes = File.GetAttributes(path);
        if ((attributes & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException("安装目录中不允许重解析点 " + path);
        return attributes;
    }

    static void VerifyInstallation(string root)
    {
        CheckedAttributes(root);
        string path = Path.Combine(root, "GameDock.manifest.json");
        CheckedAttributes(path);
        var manifest = new JavaScriptSerializer().DeserializeObject(
            File.ReadAllText(path, new UTF8Encoding(false, true))) as Dictionary<string, object>;
        object schema, runtime, app, resources, entry, files;
        if (manifest == null || !manifest.TryGetValue("schema", out schema) || !Object.Equals(schema, 1)
            || !manifest.TryGetValue("runtime", out runtime) || !Object.Equals(runtime, "runtime")
            || !manifest.TryGetValue("app", out app) || !Object.Equals(app, "app")
            || !manifest.TryGetValue("resources", out resources) || !Object.Equals(resources, "resources")
            || !manifest.TryGetValue("entrypoint", out entry) || !Object.Equals(entry, EntryPoint)
            || !manifest.TryGetValue("files", out files) || !(files is Dictionary<string, object>))
            throw new InvalidDataException("GameDock.manifest.json 格式或路径不兼容");

        var remaining = (Dictionary<string, object>)files;
        foreach (string required in new[] {
            EntryPoint, "runtime/python.exe", "runtime/WebView2Loader.dll",
            "runtime/Microsoft.Web.WebView2.Core.dll", "runtime/Microsoft.Web.WebView2.WinForms.dll"
        })
            if (!remaining.ContainsKey(required))
                throw new InvalidDataException("清单缺少必要文件 " + required);

        // 只枚举固定目录，不将清单提供的路径传给文件系统。路径必须与实际文件逐字匹配。
        foreach (string layer in new[] { "runtime", "app", "resources" })
        {
            string directory = Path.Combine(root, layer);
            CheckedAttributes(directory);
            VerifyDirectory(directory, layer, remaining);
        }
        foreach (string missing in remaining.Keys)
            throw new InvalidDataException("清单路径无效或文件缺失 " + missing);
    }

    static void VerifyDirectory(string directory, string prefix, Dictionary<string, object> remaining)
    {
        foreach (string path in Directory.EnumerateFileSystemEntries(directory))
        {
            string relative = prefix + "/" + Path.GetFileName(path);
            if ((CheckedAttributes(path) & FileAttributes.Directory) != 0)
            {
                VerifyDirectory(path, relative, remaining);
                continue;
            }
            object expected;
            if (!remaining.TryGetValue(relative, out expected))
                throw new InvalidDataException("文件未列入清单 " + relative);
            if (!(expected is string) || !Matches(path, (string)expected))
                throw new InvalidDataException("安装文件校验失败 " + relative);
            remaining.Remove(relative);
        }
    }

    static void ExtractBundle()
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
    }

    static bool Matches(string path, string expected)
    {
        return FileDigest(path) == expected;
    }

    static string FileDigest(string path)
    {
        using (var sha = SHA256.Create())
        using (var file = File.OpenRead(path))
            return BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "");
    }

    public static Process Worker(bool check)
    {
        var start = new ProcessStartInfo {
            FileName = Path.Combine(Runtime, "python.exe"),
            WorkingDirectory = InstallRoot,
            Arguments = "-B -u " + EntryPoint + (check ? " --check" : ""),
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
