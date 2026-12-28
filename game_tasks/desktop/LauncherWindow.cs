using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class LauncherWindow : Form
{
    const string Address = "http://127.0.0.1:18765/desktop";
    const string Caption = "GameDock · 游戏启动器";
    readonly string layout = Path.Combine(Program.Home, "window.txt");
    readonly WebView2 view = new WebView2();
    readonly Label status = new Label();
    readonly JavaScriptSerializer json = new JavaScriptSerializer();
    readonly System.Windows.Forms.Timer activator = new System.Windows.Forms.Timer {Interval = 260};
    readonly TaskCompletionSource<bool> ready = new TaskCompletionSource<bool>();
    Process worker;
    StreamWriter input;
    bool exiting, busy;
    string selection;
    string importPath;

    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr handle, int attribute, ref int value, int size);
    [DllImport("user32.dll")]
    static extern bool SetForegroundWindow(IntPtr handle);

    public LauncherWindow(EventWaitHandle activate)
    {
        Text = Caption;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        BackColor = Color.FromArgb(237, 247, 250);
        ForeColor = Color.FromArgb(21, 54, 71);
        StartPosition = FormStartPosition.Manual;
        DoubleBuffered = true;
        AutoScaleMode = AutoScaleMode.None;
        float scale;
        using (var graphics = Graphics.FromHwnd(IntPtr.Zero)) scale = graphics.DpiX / 96f;
        var area = Screen.FromPoint(Cursor.Position).WorkingArea;
        MinimumSize = new Size(Math.Min(area.Width,(int)(805*scale)), Math.Min(area.Height,(int)(545*scale)));
        Size = new Size(Math.Min((int)(1460*scale), (int)(area.Width*.93)),
                        Math.Min((int)(895*scale), (int)(area.Height*.91)));
        Location = new Point(area.Left+(area.Width-Width)/2, area.Top+(area.Height-Height)/2);
        RestoreLayout();
        status.AutoSize = false;
        status.TextAlign = ContentAlignment.MiddleCenter;
        status.Text = "正在打开游戏库…";
        status.Font = new Font("Microsoft YaHei UI", 12);
        status.Dock = DockStyle.Fill;
        view.Dock = DockStyle.Fill;
        view.DefaultBackgroundColor = BackColor;
        view.AllowExternalDrop = false;
        Controls.Add(view);
        Controls.Add(status);
        status.BringToFront();
        activator.Tick += delegate {
            if (activate.WaitOne(0))
            {
                if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
                Show(); Activate(); SetForegroundWindow(Handle);
            }
        };
    }

    void RestoreLayout()
    {
        try
        {
            if (!File.Exists(layout)) return;
            string[] pieces = File.ReadAllText(layout).Trim().Split(',');
            if (pieces.Length != 5) return;
            int[] n = Array.ConvertAll(pieces, Int32.Parse);
            var rect = new Rectangle(n[0],n[1],n[2],n[3]);
            var area = Screen.FromRectangle(rect).WorkingArea;
            if (rect.Width < MinimumSize.Width || rect.Height < MinimumSize.Height ||
                rect.Width > area.Width || rect.Height > area.Height || !area.Contains(rect)) return;
            Bounds = rect;
            if (n[4] == 1) WindowState = FormWindowState.Maximized;
        }
        catch (Exception ex) { Program.Log(ex.Message); }
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        int dark = 0, caption = 0xfcfbf4, ink = 0x473615;
        DwmSetWindowAttribute(Handle, 20, ref dark, 4);
        DwmSetWindowAttribute(Handle, 35, ref caption, 4);
        DwmSetWindowAttribute(Handle, 36, ref ink, 4);
    }

    protected override async void OnShown(EventArgs e)
    {
        base.OnShown(e);
        activator.Start();
        try
        {
            worker = Program.Worker(false);
            input = new StreamWriter(worker.StandardInput.BaseStream, new UTF8Encoding(false)) {AutoFlush=true};
            worker.ErrorDataReceived += (s,ev)=>{ if(!String.IsNullOrEmpty(ev.Data)) Program.Log(ev.Data); };
            worker.OutputDataReceived += (s,ev)=>{
                if (exiting || !IsHandleCreated) return;
                try { BeginInvoke(new Action(()=>Receive(ev.Data))); }
                catch (InvalidOperationException) {}
            };
            worker.BeginErrorReadLine();
            worker.BeginOutputReadLine();
            var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Program.Home, "WebView"));
            if (exiting) return;
            await view.EnsureCoreWebView2Async(env);
            if (exiting) return;
            var web = view.CoreWebView2;
            web.Settings.AreDefaultContextMenusEnabled = false;
            web.Settings.IsStatusBarEnabled = false;
            web.Settings.AreDevToolsEnabled = false;
            web.Settings.IsZoomControlEnabled = true;
            web.Settings.IsWebMessageEnabled = true;
            web.NewWindowRequested += (s,ev)=>{ev.Handled=true;};
            web.NavigationStarting += (s,ev)=>{if (!Local(ev.Uri)) ev.Cancel=true;};
            web.WebMessageReceived += OnPageMessage;
            web.NavigationCompleted += (s,ev)=>{
                if (exiting) return;
                if (ev.IsSuccess) { status.Visible=false; view.Focus(); }
                else Fail("无法载入本地游戏库。" + ev.WebErrorStatus);
            };
            if (await Task.WhenAny(ready.Task, Task.Delay(20000)) != ready.Task)
                throw new TimeoutException("等待本地服务超时，请稍后重试。");
            if (await ready.Task && !exiting) web.Navigate(Address);
        }
        catch (Exception ex)
        {
            if (!exiting) { Program.Log(ex.ToString()); Fail(ex.GetBaseException().Message); }
        }
    }

    static bool Local(string uri)
    {
        return uri == Address || uri.StartsWith(Address + "#", StringComparison.Ordinal);
    }

    void Fail(string reason)
    {
        ready.TrySetResult(false);
        busy=false;
        status.Text = "GameDock 启动异常\n\n" + reason + "\n\n请关闭窗口后重新打开。\n诊断目录  " + Program.Home;
        status.Visible=true;
        status.BringToFront();
    }

    void Receive(string line)
    {
        if (exiting) return;
        if (line == null)
        {
            if (!ready.Task.IsCompleted || (ready.Task.Result && !status.Visible))
                Fail("本地服务已退出。");
            return;
        }
        try
        {
            var message = json.Deserialize<Dictionary<string,object>>(line);
            string op = (string)message["op"];
            if (op=="ready") ready.TrySetResult(true);
            else if (op=="error") Fail((string)message["text"]);
            else if ((op=="result" || op=="profiles-result") && view.CoreWebView2!=null) view.CoreWebView2.PostWebMessageAsJson(line);
        }
        catch (Exception ex) { Program.Log(ex.Message); }
    }

    void OnPageMessage(object sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (!Local(e.Source) || exiting) return;
        try
        {
            var msg = json.Deserialize<Dictionary<string,object>>(e.TryGetWebMessageAsString());
            string op = (string)msg["op"];
            if (op == "busy")
            {
                busy = (bool)msg["value"];
                Text = busy ? Caption+"   ·   任务运行中" : Caption;
            }
            else if (op == "pick")
            {
                selection=null;
                using (var pick=new OpenFileDialog { Title="选择游戏启动器", Filter="Windows 游戏启动器 (*.exe)|*.exe",
                    InitialDirectory=Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                    CheckFileExists=true, Multiselect=false, RestoreDirectory=true, DereferenceLinks=true })
                {
                    if (pick.ShowDialog(this)!=DialogResult.OK) return;
                    if (!String.Equals(Path.GetExtension(pick.FileName),".exe",StringComparison.OrdinalIgnoreCase)
                            || pick.FileName.StartsWith(@"\\") || !File.Exists(pick.FileName))
                        throw new InvalidOperationException("请选择本机上的 EXE 程序。");
                    selection=pick.FileName;
                    var picked=new { op="picked", path=selection, title=Path.GetFileNameWithoutExtension(selection) };
                    view.CoreWebView2.PostWebMessageAsJson(json.Serialize(picked));
                }
            }
            else if (op == "add" && selection!=null)
            {
                input.WriteLine(json.Serialize(new { op="add", path=selection, title=(string)msg["title"] }));
                selection=null;
            }
            else if (op == "forget")
                input.WriteLine(json.Serialize(new { op="forget", key=(string)msg["key"] }));
            else if (op == "pick-profile")
            {
                importPath=null;
                using (var pick=new OpenFileDialog { Title="选择 GameDock 清单 (profiles.json)", Filter="JSON 清单 (*.json)|*.json",
                    InitialDirectory=Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                    CheckFileExists=true, Multiselect=false, RestoreDirectory=true, DereferenceLinks=true })
                {
                    if (pick.ShowDialog(this)!=DialogResult.OK) return;
                    var info=new FileInfo(pick.FileName);
                    if (!String.Equals(info.Extension,".json",StringComparison.OrdinalIgnoreCase) || info.Length>512*1024)
                        throw new InvalidOperationException("请选择不超过 512 KiB 的 JSON 清单。");
                    importPath=info.FullName;
                    view.CoreWebView2.PostWebMessageAsJson(json.Serialize(new { op="profile-picked", path=importPath }));
                }
            }
            else if (op == "import-profile" && importPath!=null)
            {
                var info=new FileInfo(importPath);
                if (info.Length>512*1024) throw new InvalidOperationException("清单文件超过 512 KiB。");
                var document=json.DeserializeObject(File.ReadAllText(importPath, Encoding.UTF8));
                var root=document as Dictionary<string,object>;
                if (root==null || !root.ContainsKey("schema") || !root.ContainsKey("profiles"))
                    throw new InvalidOperationException("请选择 GameDock profiles.json 清单文件。");
                input.WriteLine(json.Serialize(new {
                    op="import_profiles",
                    document=root,
                    replace=(msg.ContainsKey("replace") && (bool)msg["replace"])
                }));
                importPath=null;
            }
        }
        catch (Exception ex)
        {
            view.CoreWebView2.PostWebMessageAsJson(json.Serialize(new {op="result", ok=false, text=ex.Message}));
        }
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (busy && e.CloseReason == CloseReason.UserClosing)
        {
            e.Cancel=true;
            WindowState=FormWindowState.Minimized;
            return;
        }
        exiting=true;
        var rect = WindowState==FormWindowState.Normal ? Bounds : RestoreBounds;
        try {
            File.WriteAllText(layout, String.Join(",",rect.Left,rect.Top,rect.Width,rect.Height,
                WindowState==FormWindowState.Maximized ? 1 : 0));
        }
        catch (Exception ex) { Program.Log(ex.Message); }
        activator.Dispose();
        if (input!=null) input.Dispose();
        if (worker!=null)
        {
            if (!worker.HasExited) worker.WaitForExit(850);
            worker.Dispose();
        }
        view.Dispose();
        base.OnFormClosing(e);
    }
}
