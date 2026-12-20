using System;
using System.Text;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Drawing;
using System.Management;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyFileVersion("1.8.1")]

class FishSubLauncher : Form
{
    const string MUTEX = "FishSub_SingleInstance";
    string here;
    string pyw;
    string python;
    Label state;
    bool busy;

    // 设置控件
    TrackBar trkHold;
    Label lbHoldVal;
    Label[] chks;
    bool[] chkOn;
    string[] barColor;
    bool[] colorTouched;      // 只有用户动过才写回，别覆盖别处刚设的颜色
    Button[] swatch;
    Button[] alignBtn;
    string[] barAlign;
    System.Windows.Forms.Timer saveTimer;
    NotifyIcon tray;
    Label lbFollow;
    Label lbGate;
    static readonly string[] PACK_NAMES = { "歌词", "电台", "路人", "警情" };
    static readonly string[] PACK_KEYS = { "music", "radio", "npc", "policehud" };
    static readonly string[] PACK_ASSET = { "Music", "Radio", "NPC", "Police" };
    const string REL_API = "https://api.github.com/repos/liusihang/Veyra-LocalizationPlus/releases/latest";
    Label[] packLb = new Label[4];
    Button[] packDl = new Button[4];
    bool packBusy;
    bool unzipDone;      // 刚解压完：按钮留成「✓ 解压完成」，直到又出现新 zip
    DateTime statusHoldAt = DateTime.MinValue;   // 这条状态是「流程在说话」，定时器别抢
    Button btnUnzip;
    string btnUnzipMode = "unzip";
    bool btnMiss, btnNeedPrepare;    // unzip=有 zip 待解压 / download=缺资源要下整包 / prepare=只差展开
    int zipLogLeft = 12;
    int packIdx = -1;

    Label lbRepo;
    const string REPO_URL = "https://github.com/liusihang/Veyra-LocalizationPlus/releases";
    Dictionary<string, string> packs = new Dictionary<string, string>();
    bool autoFollow = true;
    bool gameOnly = true;          // 是否只在前台游戏时显示字幕（= config.json 的 game_only）
    TextBox tbGta;
    string gtaPath = "";
    // 游戏进程名单以 config.json 的 game_process 为准（跟字幕端同一份），
    // 硬编码只做兜底。原来只写死四个名字，跑 vodka / larpcity / lvegas 这类
    // 兼容层时启动器认不出「游戏在跑」，勾了自动跟随也不动。
    static readonly string[] _GAME_FALLBACK = new string[] {
        "game_scarlett_master", "PlayGTAVI", "GTA6", "Larp",
        "vodka", "larpcity", "lvegas", "moxya", "americas", "scarlett", "scarlettx",
        "xvalkyrie", "victory", "darner", "arclab", "vicecity", "grandtheftauto"
    };
    string[] gameNames = LoadGameNames();
    DateTime gameNamesAt = DateTime.MinValue;

    static string[] LoadGameNames()
    {
        var fb = _GAME_FALLBACK;
        try
        {
            string dir = AppDomain.CurrentDomain.BaseDirectory;
            string p = System.IO.Path.Combine(dir, "config.json");
            if (!System.IO.File.Exists(p)) p = System.IO.Path.Combine(dir, "config.default.json");
            if (!System.IO.File.Exists(p)) return fb;
            string t = System.IO.File.ReadAllText(p, System.Text.Encoding.UTF8);
            int i = t.IndexOf("\"game_process\"");
            if (i < 0) return fb;
            int q1 = t.IndexOf('"', i + 14);
            if (q1 < 0) return fb;
            int q2 = t.IndexOf('"', q1 + 1);
            if (q2 < 0) return fb;
            string csv = t.Substring(q1 + 1, q2 - q1 - 1);
            var list = new System.Collections.Generic.List<string>();
            foreach (string w0 in csv.Split(','))
            {
                string w = w0.Trim();
                if (w.Length > 0 && !list.Contains(w)) list.Add(w);
            }
            foreach (string f in fb) if (!list.Contains(f)) list.Add(f);
            return list.Count > 0 ? list.ToArray() : fb;
        }
        catch { return fb; }
    }
    bool gameWas = false;
    DateTime lastManualStop = DateTime.MinValue;   // 用户自己点了「关闭字幕」
    DateTime lastRevive = DateTime.MinValue;       // 上次自动拉起字幕

    System.Windows.Forms.Timer followTimer;
    volatile bool followBusy = false;
    static readonly string[] BAR_KEYS = { "music", "radio", "npc", "station", "policehud" };
    static readonly string[] BAR_NAMES = { "歌词", "电台", "路人", "电台名", "警情面板" };

    bool trayOnly;
    float K = 1f;                      // DPI 缩放（96dpi 基准）

    int S(int v) { return (int)Math.Round(v * K); }
    int S(float v) { return (int)Math.Round(v * K); }

    public FishSubLauncher(bool startInTray)
    {
        trayOnly = startInTray;
        here = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        // 优先用包里自带的 runtime：玩家自己装的 Python 常常缺 numpy / tkinter，
        // 用它启动会在 import 阶段直接崩，连 fishsub.log 都来不及建。
        pyw = Path.Combine(here, @"runtime\pythonw.exe");
        if (!File.Exists(pyw))
            pyw = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData)
                  + @"\Programs\Python\Python312\pythonw.exe";
        python = Path.Combine(here, @"runtime\python.exe");
        if (!File.Exists(python))
            python = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData)
                  + @"\Programs\Python\Python312\python.exe";

        Text = "FishSub 启动器 v1.8.1";
        AutoScaleMode = AutoScaleMode.None;   // 坐标我们自己按 K 乘，不让 WinForms 再算一遍
        try
        {
            using (Graphics g = Graphics.FromHwnd(IntPtr.Zero))
                K = Math.Max(1f, g.DpiX / 96f);
        }
        catch { K = 1f; }
        ClientSize = new Size(S(474), S(588));
        BackColor = Color.FromArgb(21, 23, 27);
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        TopMost = true;          // 面板要能压在编辑布局之上
        // Tk 的全屏遮罩也是 TOPMOST，谁最后抬谁在上面；隔一会儿重钉一次就压得住，且不抢焦点
        var keepTop = new System.Windows.Forms.Timer { Interval = 700 };
        keepTop.Tick += delegate
        {
            if (!Visible) return;
            SetWindowPos(Handle, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
        };
        keepTop.Start();
        Font = new Font("Microsoft YaHei UI", 9f);

        Add(20, 6, "FishSub", 22f, true, Color.FromArgb(127, 214, 255));
        Add(24, 48, "GTA6 电台 / 歌词 / 路人 / 警情 中文字幕", 9f, false, Color.FromArgb(127, 138, 153));
        state = Add(24, 72, "检测中…", 10f, false, Color.FromArgb(154, 167, 182));
        state.AutoSize = true;

        Btn("▶  启动", 24, 100, true, 116, delegate { Go(false, "启动中…"); });
        Btn("⏻  关闭字幕", 148, 100, false, 116, delegate { StopAll(true, "关闭中…"); });
        Btn("▁  收进托盘", 272, 100, false, 116, delegate { HideToTray(); });

        var lbHold = Add(24, 158, "一句字幕在屏幕上停留多久（秒）", 9f, false, Color.FromArgb(160, 172, 186));
        lbHold.AutoSize = true;
        trkHold = MakeTrack(24, 180, 300, 10, 100);
        var tipHold = new ToolTip { AutoPopDelay = 12000, InitialDelay = 300 };
        const string HOLD_TIP =
            "字幕显示多久之后自动消失。\r\n" +
            "· 有新的一句进来：立刻换成新的，不等这个时间走完；\r\n" +
            "· 同一句反复被识别到：每来一次续期（至少再留 1.4 秒）；\r\n" +
            "· 听不懂/没识别到：时间一到就收掉，不会挂着旧字幕；\r\n" +
            "· 歌词按歌曲自己的时间轴走，基本不受这个值影响。";
        tipHold.SetToolTip(lbHold, HOLD_TIP);
        tipHold.SetToolTip(trkHold, HOLD_TIP);
        trkHold.ValueChanged += delegate
        {
            lbHoldVal.Text = HoldVal().ToString("0.0");
            if (saveTimer == null)
            {
                saveTimer = new System.Windows.Forms.Timer { Interval = 600 };
                saveTimer.Tick += delegate { saveTimer.Stop(); SaveConf(); };
            }
            saveTimer.Stop();
            saveTimer.Start();
        };
        lbHoldVal = Add(334, 184, "3.4", 10f, true, Color.FromArgb(255, 158, 199));
        tipHold.SetToolTip(lbHoldVal, HOLD_TIP);

        Add(24, 236, "显示哪几条 · 右边小方块改字体颜色（右键复原）", 9f, false, Color.FromArgb(160, 172, 186));
        chks = new Label[BAR_KEYS.Length];
        chkOn = new bool[BAR_KEYS.Length];
        for (int i = 0; i < BAR_KEYS.Length; i++)
        {
            int idx = i;
            int col = i % 3, row = i / 3;
            chkOn[i] = true;
            var c = new Label
            {
                Text = "",
                Location = new Point(S(24 + col * 150), S(258 + row * 24)),
                Size = new Size(S(114), S(22)),
                ForeColor = Color.FromArgb(216, 222, 233),
                BackColor = Color.Transparent,
                Cursor = Cursors.Hand
            };
            c.Click += delegate
            {
                chkOn[idx] = !chkOn[idx];
                PaintChk(idx);
                Log("chk " + BAR_KEYS[idx] + " = " + chkOn[idx]);
                SaveConf();
            };
            Controls.Add(c);
            c.BringToFront();
            chks[i] = c;
            PaintChk(i);
        }

        // 每条字幕自己的字体颜色：点小方块选色，右键恢复默认
        barColor = new string[BAR_KEYS.Length];
        colorTouched = new bool[BAR_KEYS.Length];
        swatch = new Button[BAR_KEYS.Length];
        alignBtn = new Button[BAR_KEYS.Length];
        barAlign = new string[BAR_KEYS.Length];
        for (int i = 0; i < BAR_KEYS.Length; i++)
        {
            int idx = i;
            int col = i % 3, row = i / 3;
            var sw = new Button
            {
                Location = new Point(S(24 + col * 150 + 118), S(261 + row * 24)),
                Size = new Size(S(20), S(18)),
                FlatStyle = FlatStyle.Flat,
                Text = "",
                TabStop = false,
                Cursor = Cursors.Hand
            };
            sw.FlatAppearance.BorderColor = Color.FromArgb(96, 108, 124);
            sw.FlatAppearance.BorderSize = 1;
            sw.Click += delegate { PickColor(idx); };
            sw.MouseUp += delegate (object o, MouseEventArgs me)
            {
                if (me.Button == MouseButtons.Right)
                {
                    barColor[idx] = "";
                    colorTouched[idx] = true;
                    PaintSwatch(idx);
                    SaveConf();
                }
            };
            Controls.Add(sw);
            sw.BringToFront();
            swatch[i] = sw;
            barColor[i] = "";
            PaintSwatch(i);

            // 对齐：点一下在 左 → 中 → 右 之间循环
            var ab = new Button
            {
                Location = new Point(S(24 + col * 150 + 86), S(261 + row * 24)),
                Size = new Size(S(28), S(18)),
                FlatStyle = FlatStyle.Flat,
                Text = "",
                TabStop = false,
                Cursor = Cursors.Hand,
                Font = new Font("Microsoft YaHei UI", 8f)
            };
            ab.FlatAppearance.BorderColor = Color.FromArgb(96, 108, 124);
            ab.FlatAppearance.BorderSize = 1;
            ab.ForeColor = Color.FromArgb(200, 210, 222);
            ab.Click += delegate { CycleAlign(idx); };
            Controls.Add(ab);
            ab.BringToFront();
            alignBtn[i] = ab;
            barAlign[i] = (BAR_KEYS[i] == "music") ? "e" : "c";
            PaintAlign(i);
        }


        // 用户把 zip 拖进 GameSub 之后切回面板，一眼就该看见「一键解压」
        Activated += delegate { RefreshZipButton(); };

        Shown += delegate
        {
            if (trayOnly)
            {
                Hide();
                EnsureWatchdog();
                Log("started in tray");
            }
            // 等一次 CheckPacks 跑完（.distribution 形态会被判成 needs-prepare），
            // 再自动就地展开：用户把包解压进来就完事，不用自己去找按钮。
            var t0 = new System.Windows.Forms.Timer();
            t0.Interval = 2500;
            t0.Tick += delegate (object s2, EventArgs e)
            {
                t0.Stop(); t0.Dispose();
                AutoPrepareIfNeeded();
            };
            t0.Start();
        };


        lbFollow = Add(24, 316, "☑  自动跟随游戏（开游戏出字幕 · 退游戏关字幕）", 9f, false, Color.FromArgb(216, 222, 233));
        lbFollow.AutoSize = true;
        lbFollow.Cursor = Cursors.Hand;
        lbFollow.Click += delegate { autoFollow = !autoFollow; PaintFollow(); SaveConf(); };

        lbGate = Add(24, 340, "\u2611  仅前台游戏显示字幕（显示异常就取消勾选）", 8.5f, false, Color.FromArgb(154, 167, 182));
        lbGate.AutoSize = true;
        lbGate.Cursor = Cursors.Hand;
        lbGate.Click += delegate { gameOnly = !gameOnly; PaintGate(); SaveConf(); };

        for (int i = 0; i < 4; i++)
        {
            int idx = i;
            packLb[i] = Add(24 + i * 84, 366, PACK_NAMES[i] + " …", 8.5f, false, Color.FromArgb(154, 167, 182));
            packLb[i].AutoSize = true;
            // 「警情 ✗」比「警情」宽一个字符，按钮要再往右让一格，否则会被标签压住
            packDl[i] = null;      // 上游 2026-12 起四库并成一个整包，四个下载按钮并成一个
        }

        Add(24, 396, "GTA 启动程序（exe / bat / cmd / lnk）", 9f, false, Color.FromArgb(160, 172, 186));
        tbGta = new TextBox
        {
            Location = new Point(S(24), S(418)), Size = new Size(S(248), S(26)),
            BorderStyle = BorderStyle.FixedSingle,
            BackColor = Color.FromArgb(28, 32, 38),
            ForeColor = Color.FromArgb(216, 222, 233),
            Font = new Font("Microsoft YaHei UI", 8.5f),
            ReadOnly = true,
        };
        Controls.Add(tbGta);
        var bSel = Btn("选择…", 280, 396, false, 56, delegate { PickGta(); });
        bSel.Height = S(26); bSel.Font = new Font("Microsoft YaHei UI", 8.5f);
        var bGta = Btn("▶  启动 GTA", 344, 396, true, 104, delegate { LaunchGta(); });
        bGta.Height = S(26); bGta.Font = new Font("Microsoft YaHei UI", 8.5f);

        Btn("⛶  编辑布局 (Ctrl+F1)", 24, 462, true, 236, delegate { FullscreenConfig(); });
        btnUnzip = Btn("📦  一键解压", 272, 440, false, 124, delegate { BtnUnzipClick(); });
        btnUnzip.Visible = false;
        btnUnzip.Font = new Font("Microsoft YaHei UI", 9f);

        Add(24, 516, "资源包 zip 丢进 GameSub → 点「一键解压」；缺资源就点【下载资源包】", 8f, false, Color.FromArgb(95, 107, 120));
        Add(24, 536, "Ctrl+F1 布局 / Ctrl+F2 启动器", 8f, false, Color.FromArgb(95, 107, 120));

        lbRepo = Add(24, 558, "资源包仓库：github.com/liusihang/Veyra-LocalizationPlus/releases", 8f, false, Color.FromArgb(110, 160, 220));
        lbRepo.AutoSize = true;
        lbRepo.Cursor = Cursors.Hand;
        lbRepo.Click += delegate { OpenRepo(); };
        var tip = new ToolTip();
        tip.SetToolTip(lbRepo, "点这里打开资源包下载页（Police / Radio / Music / NPC）");

        // 点右上角叉 = 退出启动器，也要把主程序一起停掉，别留隐形实例
        FormClosing += delegate
        {
            try { StopAll(false, null); } catch { }
            try { StopWatchdog(); } catch { }
        };

        // 右下角托盘图标：双击亮出启动器，右键四个功能
        Icon appIcon = null;
        try
        {
            string icoPath = System.IO.Path.Combine(here, "fishsub.ico");
            if (System.IO.File.Exists(icoPath)) appIcon = new Icon(icoPath);
            else appIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);   // 兜底：用 exe 自带的图标
        }
        catch { }
        if (appIcon != null) Icon = appIcon;
        tray = new NotifyIcon
        {
            Icon = appIcon ?? Icon,
            Text = "FishSub 字幕",
            Visible = true
        };
        var menu = new ContextMenuStrip();
        menu.Items.Add("显示启动器", null, delegate { ShowTray(); });
        menu.Items.Add("启动字幕", null, delegate { ShowTray(); Go(false, "启动中…"); });
        menu.Items.Add("关闭字幕", null, delegate { StopAll(true, "关闭中…"); });
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("退出启动器", null, delegate { QuitAll(); });
        tray.ContextMenuStrip = menu;
        tray.DoubleClick += delegate { Log("tray dblclick"); ShowTray(); };
        tray.MouseClick += delegate (object o, MouseEventArgs e) { Log("tray click " + e.Button); };

        LoadConf();
        PaintFollow();
        CheckPacks();
        Tick();

        // 自动跟随游戏：启动器自己在，就不需要 _watchdog.pyw 了，先把它收掉免得两边抢
        try { StopWatchdog(); } catch { }
        followTimer = new System.Windows.Forms.Timer { Interval = 3000 };
        followTimer.Tick += delegate { FollowGame(); RefreshZipButton(); };
        followTimer.Start();
    }

    // ---------- 自动跟随游戏

    void PaintGate()
    {
        lbGate.Text = (gameOnly ? "\u2611  " : "\u2610  ") + "仅前台游戏显示字幕（显示异常就取消勾选）";
        lbGate.ForeColor = gameOnly ? Color.FromArgb(154, 167, 182) : Color.FromArgb(120, 130, 143);
    }

    void PaintFollow()
    {
        if (lbFollow == null) return;
        lbFollow.Text = (autoFollow ? "\u2611  " : "\u2610  ") + "自动跟随游戏（开游戏出字幕 · 退游戏关字幕）";
        lbFollow.ForeColor = autoFollow ? Color.FromArgb(216, 222, 233) : Color.FromArgb(120, 130, 143);
    }

    void OpenRepo()
    {
        try
        {
            Log("open repo");
            System.Diagnostics.Process.Start(new ProcessStartInfo(REPO_URL) { UseShellExecute = true });
        }
        catch (Exception ex) { Log("open repo failed " + ex.Message); }
    }

    void CheckPacks()
    {
        packs.Clear();
        if (!System.IO.Directory.Exists(System.IO.Path.Combine(here, "GameSub")))
        {
            Log("packs: GameSub 目录不存在，全部按缺失处理");
            PaintPacks();
            return;
        }
        try
        {
            var psi = new ProcessStartInfo(python, "\"" + here + "\\_packs.py\"")
            {
                WorkingDirectory = here,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                StandardOutputEncoding = System.Text.Encoding.UTF8,
                CreateNoWindow = true
            };
            using (var p = Process.Start(psi))
            {
                var sb = new System.Text.StringBuilder();
                var rd = p.StandardOutput.ReadLineAsync();
                var deadline = DateTime.Now.AddSeconds(10);
                while (true)
                {
                    if (rd == null) break;
                    if (!rd.Wait(200)) { if (DateTime.Now > deadline) { try { p.Kill(); } catch { } break; } continue; }
                    if (rd.Result == null) break;
                    sb.AppendLine(rd.Result);
                    rd = p.StandardOutput.ReadLineAsync();
                }
                string outp = sb.ToString();
                p.WaitForExit(3000);
                foreach (var line in outp.Split('\n'))
                {
                    var t = line.Trim();
                    if (t.Length == 0 || t[0] == '#') continue;
                    int i = t.IndexOf('=');
                    if (i <= 0) continue;
                    packs[t.Substring(0, i)] = t.Substring(i + 1).Trim();
                }
            }
        }
        catch (Exception ex) { Log("packs failed " + ex.Message); }
        PaintPacks();
        RefreshZipButton();
    }

    // 便携形态在不在：.distribution 下有对应子目录且非空，就说明「包已经在本地、只差展开」。
    // _packs.py 万一挂掉/超时，靠这一条也不会把已经解压进来的包当成缺、再去下 2 GB。
    bool HasDistribution(string barKey)
    {
        string prefix = barKey == "policehud" ? "police" : (barKey == "npc" ? "npc" : null);
        if (prefix == null) return false;
        string d = System.IO.Path.Combine(here, "GameSub", ".distribution", prefix);
        try
        {
            return System.IO.Directory.Exists(d) && System.IO.Directory.GetFileSystemEntries(d).Length > 0;
        }
        catch { return false; }
    }

    // GameSub 里放着的资源包 zip（用户从上游 releases 自己下的那种）。
    // 启动器自己的 FishSub-vX.zip 不算，.part 之类的半成品也不算。
    string[] FindZips()
    {
        try
        {
            string gs = System.IO.Path.Combine(here, "GameSub");
            if (!System.IO.Directory.Exists(gs)) return new string[0];
            var list = new System.Collections.Generic.List<string>();
            foreach (var f in System.IO.Directory.GetFiles(gs))
            {
                string n = System.IO.Path.GetFileName(f).ToLowerInvariant();
                // 上游 2026-12 起把四库打成一个 2.2 GB 的分卷包（xxx.zip.001/.002），
                // 只收 .001，后面的分片靠 MergeSplit 顺序拼起来。
                bool split = n.EndsWith(".zip.001");
                bool plain = n.EndsWith(".zip") && !n.EndsWith(".merged.zip");
                if (!split && !plain) continue;
                if (n.StartsWith("fishsub")) continue;
                if (n.IndexOf(".part") >= 0) continue;
                list.Add(f);
            }
            list.Sort(StringComparer.OrdinalIgnoreCase);
            return list.ToArray();
        }
        catch { return new string[0]; }
    }

    void RefreshZipButton()
    {
        if (btnUnzip == null) return;
        // 解压 / 下载进行中：按钮文字由流程自己推，定时器和 Activated 不许来改，
        // 否则多包解压到第二个时会被刷回「一键解压 (1)」。
        if (packBusy) return;
        int n = FindZips().Length;
        if (n > 0)
        {
            unzipDone = false;
            btnUnzip.Enabled = true;
            btnUnzip.Text = "📦  一键解压 (" + n + ")";
            btnUnzip.Visible = true;
            return;
        }
        // 刚解压完：按钮留成结果，不要一闪就消失
        if (unzipDone) { btnUnzip.Visible = true; return; }
        // 一个按包现在只有一个整包：缺任何一条都把「一键解压」改成「下载资源包」
        if (btnMiss || btnNeedPrepare)
        {
            btnUnzipMode = btnNeedPrepare ? "prepare" : "download";
            btnUnzip.Enabled = true;
            btnUnzip.Text = btnNeedPrepare ? "⤢  展开字幕数据" : "⬇  下载资源包";
            btnUnzip.Visible = true;
            return;
        }
        btnUnzipMode = "unzip";
        btnUnzip.Visible = false;
    }

    void BtnUnzipClick()
    {
        if (btnUnzipMode == "download" || btnUnzipMode == "prepare") DownloadAll();
        else UnzipAll();
    }

    void UnzipAll()
    {
        if (packBusy) { Status("正在忙，等这次装完", Color.FromArgb(200, 190, 150)); return; }
        var zips = FindZips();
        if (zips.Length == 0) { CheckPacks(); return; }
        packBusy = true;
        btnUnzip.Enabled = false;
        btnUnzip.Visible = true;
        btnUnzip.Text = "📦  正在解压 (" + zips.Length + ")…";
        Status("正在解压 " + zips.Length + " 个资源包…", Color.FromArgb(200, 190, 150));
        var th = new Thread(delegate ()
        {
            int ok = 0;
            try
            {
                for (int i = 0; i < zips.Length; i++)
                {
                    string z = zips[i];
                    string nm = System.IO.Path.GetFileName(z);
                    int idx = i + 1, total = zips.Length;
                    BeginInvoke((Action)delegate
                    {
                        btnUnzip.Text = "📦  正在解压 " + idx + "/" + total + "…";
                        Status("解压 " + nm + "（" + idx + "/" + total + "）…", Color.FromArgb(200, 190, 150));
                    });
                    Log("unzip start " + nm);
                    InstallZip(z);
                    try { System.IO.File.Delete(z); } catch (Exception de) { Log("zip delete failed " + de.Message); }
                    ok++;
                    Log("unzip done " + nm);
                }
                BeginInvoke((Action)delegate
                {
                    btnUnzip.Text = "📦  正在展开字幕数据…";
                    Status("正在展开字幕数据（首次 1~3 分钟，别关窗口）…", Color.FromArgb(200, 190, 150));
                });
                RunPrepare();
                int cnt = ok;
                BeginInvoke((Action)delegate
                {
                    unzipDone = true;
                    btnUnzip.Text = "✓  解压完成";
                    btnUnzip.Enabled = false;
                    btnUnzip.Visible = true;
                    StatusHold("已解压 " + cnt + " 个包 · 资源就绪", Color.FromArgb(120, 190, 140));
                });
            }
            catch (Exception e)
            {
                Log("unzip fail: " + e);
                string m = e.Message;
                BeginInvoke((Action)delegate
                {
                    btnUnzip.Text = "📦  一键解压";
                    Status("解压失败：" + m, Color.FromArgb(240, 150, 150));
                });
            }
            finally
            {
                int done = ok;
                BeginInvoke((Action)delegate
                {
                    packBusy = false;
                    if (done <= 0) { btnUnzip.Enabled = true; btnUnzip.Text = "📦  一键解压"; }
                    DelayCheckPacks(600);
                });
            }
        });
        th.IsBackground = true;
        th.Start();
    }

    // 解压收尾：先把「解压完成 / 解压失败」留在按钮和状态栏上，过一会儿再刷新。
    // 之前是直接 CheckPacks()：zip 已经被删掉，RefreshZipButton 立刻 n=0 → 按钮隐藏，
    // 用户全程只看到按钮不见，不知道成没成。
    void DelayCheckPacks(int ms)
    {
        if (ms <= 0) { CheckPacks(); return; }
        var t = new System.Windows.Forms.Timer();
        t.Interval = ms;
        t.Tick += delegate (object s, EventArgs e)
        {
            t.Stop(); t.Dispose();
            CheckPacks();
        };
        t.Start();
    }

    // 四个分按钮已经并成一个，这里给残留的老调用兜个底（packDl[i] 是 null）
    void SafeDlText(int i, string t)
    {
        if (i < 0 || i >= packDl.Length) return;
        if (packDl[i] != null) packDl[i].Text = t;
    }

    bool PackOk(string k)
    {
        string st;
        return packs.TryGetValue(k, out st) && st == "ok";
    }

    void PaintPacks()
    {
        for (int i = 0; i < PACK_KEYS.Length; i++)
        {
            string st;
            packs.TryGetValue(PACK_KEYS[i], out st);
            bool ok = st == "ok";   // 没查到 = 缺
            if (packLb[i] != null)
            {
                packLb[i].Text = PACK_NAMES[i] + (ok ? " ✓" : " ✗");
                packLb[i].ForeColor = ok ? Color.FromArgb(120, 190, 140) : Color.FromArgb(240, 150, 150);
            }
        }
        // 一个总按钮：任一包缺就出现；缺的是「待展开」形态就写「展开」
        bool anyMissing = false, anyPrepare = false;
        for (int i = 0; i < PACK_KEYS.Length; i++)
        {
            string st2;
            packs.TryGetValue(PACK_KEYS[i], out st2);
            if (st2 == "ok") continue;
            anyMissing = true;
            if (st2 == "needs-prepare") anyPrepare = true;
        }
        btnMiss = anyMissing; btnNeedPrepare = anyPrepare;
        // 缺包的那一条直接禁用，点了也开不出来
        for (int i = 0; i < chkOn.Length; i++)
        {
            string k = BAR_KEYS[i];
            // 电台名的名字来自电台念白，也可能从音乐里反查，所以电台或歌词有一个就能用
            bool ok = (k == "station")
                ? (PackOk("radio") || PackOk("music"))
                : PackOk(k);
            if (!ok && chkOn[i])
            {
                chkOn[i] = false;
                PaintChk(i);
            }
            chks[i].Enabled = ok;
            chks[i].ForeColor = ok
                ? Color.FromArgb(216, 222, 233)
                : Color.FromArgb(90, 96, 106);
        }
    }

    // 便携形态（.distribution 还在、正式文件没展开）→ 启动后自己就地展开，不重下。
    void AutoPrepareIfNeeded()
    {
        if (packBusy) return;
        for (int i = 0; i < PACK_KEYS.Length; i++)
        {
            string st;
            if (packs.TryGetValue(PACK_KEYS[i], out st) && st == "needs-prepare")
            {
                Log("auto prepare " + PACK_KEYS[i]);
                StatusHold("检测到 " + PACK_NAMES[i] + " 还没展开，正在自动展开…", Color.FromArgb(200, 190, 150));
                DownloadPack(i);
                return;
            }
        }
    }

    // ---------- 资源包下载：拉上游 release，解压进 GameSub ----------
    void DownloadPack(int i)
    {
        if (packBusy) return;
        // 包已经解压进来了、只差展开（.distribution 还在）→ 别重下 2 GB，就地展开。
        string st;
        if ((packs.TryGetValue(PACK_KEYS[i], out st) && st == "needs-prepare")
            || HasDistribution(PACK_KEYS[i]))
        {
            packBusy = true;
            SafeDlText(i, "展开中");
            StatusHold("正在展开 " + PACK_NAMES[i] + " 的字幕数据（首次 1~3 分钟，别关窗口）…",
                   Color.FromArgb(200, 190, 150));
            System.Threading.Tasks.Task.Run(delegate
            {
                try
                {
                    RunPrepare();
                }
                catch (Exception e)
                {
                    Log("prepare fail: " + e);
                    BeginInvoke((Action)delegate { Status("展开失败：" + e.Message, Color.FromArgb(240, 150, 150)); });
                }
                finally
                {
                    packBusy = false;
                    BeginInvoke((Action)delegate { SafeDlText(i, "下载"); CheckPacks(); });
                }
            });
            return;
        }
        packBusy = true;
        packIdx = i;
        string kw = PACK_ASSET[i];
        if (packDl[i] != null) packDl[i].ForeColor = Color.White;
        SafeDlText(i, "0%");
        Status("正在获取 " + PACK_NAMES[i] + " 的下载地址…", Color.FromArgb(200, 190, 150));
        System.Threading.Tasks.Task.Run(delegate
        {
            try
            {
                DoDownload(kw);
            }
            catch (Exception e)
            {
                Log("download fail: " + e);
                BeginInvoke((Action)delegate { Status("下载失败：" + e.Message, Color.FromArgb(240, 150, 150)); });
            }
            finally
            {
                packBusy = false;
                BeginInvoke((Action)delegate
                {
                    for (int j = 0; j < packDl.Length; j++)
                    {
                        if (packDl[j] == null) continue;
                        string st2;
                        SafeDlText(j, (packs.TryGetValue(PACK_KEYS[j], out st2) && st2 == "needs-prepare")
                            ? "展开" : "下载");
                    }
                    packIdx = -1;
                    CheckPacks();
                    if (!busy)
                        Status(Running() ? "● 运行中" : "○ 未运行",
                               Running() ? Color.FromArgb(102, 209, 122) : Color.FromArgb(141, 151, 163));
                });
            }
        });
    }

    // GitHub release 资产在国内常被墙；系统代理不可用时依次试几个公共镜像。
    static readonly string[] MIRRORS = new string[]
    {
        "https://ghfast.top/",
        "https://gh-proxy.com/",
        "https://ghproxy.net/",
    };

    static string[] UrlVariants(string url)
    {
        var list = new System.Collections.Generic.List<string>();
        list.Add(url);
        foreach (var m in MIRRORS) list.Add(m + url);
        return list.ToArray();
    }

    // 把一个资产下到 dir，返回落盘路径。多镜像轮换、400 ms 刷一次状态。
    string DownloadTo(string name, string url, string dir)
    {
        System.IO.Directory.CreateDirectory(dir);
        string zip = System.IO.Path.Combine(dir, name);
        var handler = new System.Net.Http.HttpClientHandler();
        handler.AllowAutoRedirect = true;
        Exception lastErr = null;
        foreach (string cand in UrlVariants(url))
        {
            try
            {
                using (var http = new System.Net.Http.HttpClient(handler))
                {
                    http.Timeout = TimeSpan.FromMinutes(60);
                    using (var resp = http.GetAsync(cand, System.Net.Http.HttpCompletionOption.ResponseHeadersRead).Result)
                    {
                        resp.EnsureSuccessStatusCode();
                        long total = resp.Content.Headers.ContentLength ?? -1;
                        using (var src = resp.Content.ReadAsStreamAsync().Result)
                        using (var dst = System.IO.File.Create(zip))
                        {
                            var buf = new byte[1 << 20];
                            long done = 0;
                            int n;
                            var last = DateTime.Now;
                            while ((n = src.Read(buf, 0, buf.Length)) > 0)
                            {
                                dst.Write(buf, 0, n);
                                done += n;
                                if ((DateTime.Now - last).TotalMilliseconds > 400)
                                {
                                    last = DateTime.Now;
                                    string pct = total > 0
                                        ? (done * 100 / total).ToString() + "%  " + (done / 1048576) + "/" + (total / 1048576) + " MB"
                                        : (done / 1048576) + " MB";
                                    BeginInvoke((Action)delegate { Status("下载 " + name + "  " + pct, Color.FromArgb(200, 190, 150)); });
                                }
                            }
                        }
                    }
                }
                Log("pack source: " + cand);
                return zip;
            }
            catch (Exception ex)
            {
                lastErr = ex;
                Log("source failed: " + cand + " -> " + ex.Message);
                try { if (System.IO.File.Exists(zip)) System.IO.File.Delete(zip); } catch { }
            }
        }
        throw new Exception("所有下载地址都失败：" + (lastErr == null ? "unknown" : lastErr.Message));
    }

    // 拉最新 release 的资产清单。优先 GitHub API；API 被限流（403）/失败时改走网页：
    // releases/latest 的 302 跳转拿 tag → expanded_assets 页面抓下载链接 → 拼回同样的 JSON。
    string FetchReleaseJson()
    {
        try
        {
            using (var wc = new System.Net.WebClient())
            {
                wc.Encoding = System.Text.Encoding.UTF8;
                wc.Headers.Add("User-Agent", "FishSub-Launcher");
                string j = wc.DownloadString(REL_API);
                if (j != null && j.IndexOf("\"assets\"", StringComparison.Ordinal) >= 0) return j;
            }
        }
        catch (Exception ex) { Log("api fail: " + ex.Message); }

        string tag = null;
        var hreq = (System.Net.HttpWebRequest)System.Net.WebRequest.Create("https://github.com/liusihang/Veyra-LocalizationPlus/releases/latest");
        hreq.AllowAutoRedirect = false;
        hreq.UserAgent = "Mozilla/5.0";
        hreq.Timeout = 30000;
        using (var hresp = (System.Net.HttpWebResponse)hreq.GetResponse())
        {
            string loc = hresp.Headers["Location"] ?? "";
            int k = loc.LastIndexOf("/tag/", StringComparison.Ordinal);
            if (k >= 0) tag = loc.Substring(k + 5).Trim('/');
        }
        if (string.IsNullOrEmpty(tag)) throw new Exception("拿不到最新版本号");
        string html;
        using (var wc = new System.Net.WebClient())
        {
            wc.Encoding = System.Text.Encoding.UTF8;
            wc.Headers.Add("User-Agent", "Mozilla/5.0");
            html = wc.DownloadString("https://github.com/liusihang/Veyra-LocalizationPlus/releases/expanded_assets/" + tag);
        }
        var sb = new StringBuilder();
        sb.Append("{\"tag_name\":\"").Append(tag).Append("\",\"assets\":[");
        var rx = new System.Text.RegularExpressions.Regex("href=\"([^\"]*?/releases/download/[^\"]+)\"");
        int cnt = 0;
        foreach (System.Text.RegularExpressions.Match m in rx.Matches(html))
        {
            string href = m.Groups[1].Value;
            string name = System.Uri.UnescapeDataString(href.Substring(href.LastIndexOf('/') + 1));
            if (!name.EndsWith(".zip", StringComparison.OrdinalIgnoreCase) &&
                name.IndexOf(".zip.", StringComparison.OrdinalIgnoreCase) < 0) continue;
            if (href.StartsWith("/")) href = "https://github.com" + href;
            if (cnt > 0) sb.Append(",");
            cnt++;
            sb.Append("{\"name\":\"").Append(name).Append("\",\"browser_download_url\":\"")
              .Append(System.Uri.UnescapeDataString(href)).Append("\"}");
        }
        sb.Append("]}");
        Log("api fallback: " + tag + " assets=" + cnt);
        if (cnt == 0) throw new Exception("上游 release 里没找到资源包");
        return sb.ToString();
    }

    // 本机是不是只有 AMD 显卡（有 NVIDIA 时一律按 NVIDIA 包选）。
    static bool IsAmdGpu()
    {
        try
        {
            var s = new ManagementObjectSearcher("SELECT Name FROM Win32_VideoController");
            bool amd = false, nv = false;
            foreach (ManagementObject o in s.Get())
            {
                string n = Convert.ToString(o["Name"]) ?? "";
                if (n.IndexOf("NVIDIA", StringComparison.OrdinalIgnoreCase) >= 0) nv = true;
                if (n.IndexOf("AMD", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    n.IndexOf("Radeon", StringComparison.OrdinalIgnoreCase) >= 0) amd = true;
            }
            return amd && !nv;
        }
        catch { return false; }
    }

    // 单个包下载（老的四分包时代留下的入口；自动展开那条路还会走到这里）
    void DoDownload(string kw)
    {
        string json = FetchReleaseJson();
        string name, url;
        if (!FindAsset(json, kw, out name, out url))
            throw new Exception("上游 release 里没找到含 " + kw + " 的 zip");
        string gs = System.IO.Path.Combine(here, "GameSub");
        string zip = DownloadTo(name, url, gs);
        BeginInvoke((Action)delegate { Status("解压安装中…", Color.FromArgb(200, 190, 150)); });
        zipLogLeft = 12;
        InstallZip(zip);
        try { System.IO.File.Delete(zip); } catch { }
        RunPrepare();
        Log("pack installed: " + name);
    }

    // 拉上游 release，把整包（分卷 .zip.001/.002）或旧的四份分包全下到 GameSub
    void DoDownloadAll()
    {
        string json = FetchReleaseJson();
        var items = new System.Collections.Generic.List<string[]>();
        var rxSplit = new System.Text.RegularExpressions.Regex(
            "\"name\"\\s*:\\s*\"([^\"]+\\.zip\\.\\d{3})\"[\\s\\S]*?\"browser_download_url\"\\s*:\\s*\"([^\"]+)\"",
            System.Text.RegularExpressions.RegexOptions.Singleline);
        foreach (System.Text.RegularExpressions.Match m in rxSplit.Matches(json))
            items.Add(new string[] { m.Groups[1].Value, m.Groups[2].Value });
        if (items.Count == 0)
        {
            foreach (string kw in PACK_ASSET)
            {
                string n, u;
                if (FindAsset(json, kw, out n, out u)) items.Add(new string[] { n, u });
            }
        }
        if (items.Count == 0) throw new Exception("上游 release 里没找到资源包");
        // 2.2.6 起一个 release 同时放了 AMD / NVIDIA 两套 Full 三卷；只下本机显卡那套。
        bool amdGpu = IsAmdGpu();
        var gpuPref = new System.Collections.Generic.List<string[]>();
        foreach (var it in items)
        {
            string n = it[0];
            if (amdGpu && n.IndexOf("-AMD-", StringComparison.OrdinalIgnoreCase) >= 0) gpuPref.Add(it);
            if (!amdGpu && n.IndexOf("-NVIDIA-", StringComparison.OrdinalIgnoreCase) >= 0) gpuPref.Add(it);
        }
        if (gpuPref.Count > 0) items = gpuPref;
        string gs = System.IO.Path.Combine(here, "GameSub");
        for (int i = 0; i < items.Count; i++)
        {
            string nm = items[i][0], u = items[i][1];
            int idx = i + 1, total = items.Count;
            BeginInvoke((Action)delegate
            {
                if (btnUnzip != null) btnUnzip.Text = "⬇  " + idx + "/" + total + " …";
                Status("下载 " + nm + "（" + idx + "/" + total + "）…", Color.FromArgb(200, 190, 150));
            });
            DownloadTo(nm, u, gs);
        }
        Log("pack downloaded: " + items.Count + " file(s)");
    }

    // 一个总按钮：只差展开就跑 prepare，缺包就下（下完接着一键解压）
    void DownloadAll()
    {
        if (packBusy) { Status("正在忙，等这次装完", Color.FromArgb(200, 190, 150)); return; }
        string st;
        bool needPrepare = packs.TryGetValue("police", out st) && st == "needs-prepare";
        if (needPrepare && FindZips().Length == 0)
        {
            packBusy = true;
            if (btnUnzip != null) { btnUnzip.Enabled = false; btnUnzip.Text = "⤢  展开中…"; }
            Status("正在展开字幕数据（首次 1~3 分钟，别关窗口）…", Color.FromArgb(200, 190, 150));
            System.Threading.Tasks.Task.Run(delegate
            {
                try { RunPrepare(); }
                catch (Exception e) { Log("prepare fail: " + e); BeginInvoke((Action)delegate { Status("展开失败：" + e.Message, Color.FromArgb(240, 150, 150)); }); }
                finally
                {
                    packBusy = false;
                    BeginInvoke((Action)delegate { if (btnUnzip != null) btnUnzip.Enabled = true; CheckPacks(); });
                }
            });
            return;
        }
        packBusy = true;
        if (btnUnzip != null) { btnUnzip.Enabled = false; btnUnzip.Text = "⬇  准备中…"; }
        Status("正在获取资源包下载地址…", Color.FromArgb(200, 190, 150));
        System.Threading.Tasks.Task.Run(delegate
        {
            try
            {
                DoDownloadAll();
                packBusy = false;
                BeginInvoke((Action)delegate { btnUnzip.Enabled = true; UnzipAll(); });
            }
            catch (Exception e)
            {
                Log("download fail: " + e);
                packBusy = false;
                BeginInvoke((Action)delegate
                {
                    if (btnUnzip != null) btnUnzip.Enabled = true;
                    Status("下载失败：" + e.Message, Color.FromArgb(240, 150, 150));
                });
            }
        });
    }

    static bool FindAsset(string json, string kw, out string name, out string url)
    {
        name = null; url = null;
        var rx = new System.Text.RegularExpressions.Regex(
            "\"name\"\\s*:\\s*\"([^\"]+\\.zip)\"[\\s\\S]*?\"browser_download_url\"\\s*:\\s*\"([^\"]+)\"",
            System.Text.RegularExpressions.RegexOptions.Singleline);
        foreach (System.Text.RegularExpressions.Match m in rx.Matches(json))
        {
            string n = m.Groups[1].Value;
            if (n.IndexOf(kw, StringComparison.OrdinalIgnoreCase) < 0) continue;
            name = n;
            url = m.Groups[2].Value;
            return true;
        }
        return false;
    }

    // 解压到 GameSub：兼容「zip 里多套一层目录」和「顶层就是 radio/ music/ …」
    // 分卷包：xxx.zip.001 + .002 + …按序号拼回一个整 zip。
    // 拼完落在同目录的 xxx.merged.zip，解压成功后会删掉。
    string MergeSplit(string firstPart)
    {
        string baseName = firstPart.Substring(0, firstPart.Length - 4);   // 去掉 ".001"
        string merged = baseName + ".merged.zip";
        using (var outFs = System.IO.File.Create(merged))
        {
            for (int i = 1; ; i++)
            {
                string part = baseName + "." + i.ToString("000");
                if (!System.IO.File.Exists(part)) break;
                using (var inFs = System.IO.File.OpenRead(part)) inFs.CopyTo(outFs, 1 << 20);
            }
        }
        return merged;
    }

    void InstallZip(string zipPath)
    {
        string mergedFrom = null;
        if (zipPath.EndsWith(".001", StringComparison.OrdinalIgnoreCase))
        {
            Log("merge split " + System.IO.Path.GetFileName(zipPath));
            zipPath = MergeSplit(zipPath);
            mergedFrom = zipPath;
        }
        try { InstallZipCore(zipPath); }
        finally
        {
            if (mergedFrom != null)
            {
                try { System.IO.File.Delete(mergedFrom); } catch { }
                // 分片也一起清掉，别在 GameSub 里留 2 GB 垃圾
                string baseName = mergedFrom.Substring(0, mergedFrom.Length - ".merged.zip".Length);
                for (int i = 1; ; i++)
                {
                    string part = baseName + "." + i.ToString("000");
                    if (!System.IO.File.Exists(part)) break;
                    try { System.IO.File.Delete(part); } catch { }
                }
            }
        }
    }

    void InstallZipCore(string zipPath)
    {
        string gs = System.IO.Path.Combine(here, "GameSub");
        System.IO.Directory.CreateDirectory(gs);
        string tmp = System.IO.Path.Combine(gs, "_incoming", "x_" + Guid.NewGuid().ToString("N").Substring(0, 8));
        System.IO.Directory.CreateDirectory(tmp);
        System.IO.Compression.ZipFile.ExtractToDirectory(zipPath, tmp);

        // 2.2.6+ 的 Full 包顶层是 GameSub/ + app/ + Veyra.exe（Veyra 播放器整包）；
        // 只取四个资源目录和资源清单，别把播放器的 app/libs/runtime 倒进字幕目录。
        string fullSub = System.IO.Path.Combine(tmp, "GameSub");
        if (System.IO.Directory.Exists(fullSub) &&
            (System.IO.File.Exists(System.IO.Path.Combine(tmp, "Veyra.exe")) ||
             System.IO.Directory.Exists(System.IO.Path.Combine(tmp, "app"))))
        {
            foreach (string sub in new string[] { "music", "radio", "npc", "police" })
            {
                string sd = System.IO.Path.Combine(fullSub, sub);
                if (System.IO.Directory.Exists(sd)) MergeDir(sd, System.IO.Path.Combine(gs, sub));
            }
            foreach (string fn in new string[] { "resources.json", "resources.available.json" })
            {
                string ff = System.IO.Path.Combine(fullSub, fn);
                if (System.IO.File.Exists(ff))
                    System.IO.File.Copy(ff, System.IO.Path.Combine(gs, fn), true);
            }
            try { System.IO.Directory.Delete(tmp, true); } catch { }
            return;
        }

        // 剥壳：只剥「整包套的那层外壳」（GameSub / LocalizationPlus 之类）。
        // 注意 release 包里常在外壳同层带一个 使用说明.md，那是散文件，不能因此判定"没有外壳"。
        string root = tmp;
        var loose = new System.Collections.Generic.List<string>();
        var wrap = new System.Collections.Generic.HashSet<string>(
            new string[] { "gamesub", "game_sub", "localizationplus", "localizationplus-database" });
        for (int depth = 0; depth < 3; depth++)
        {
            string[] fs = System.IO.Directory.GetFiles(root);
            string[] ds = System.IO.Directory.GetDirectories(root);
            if (ds.Length != 1) break;
            if (!wrap.Contains(System.IO.Path.GetFileName(ds[0]).ToLowerInvariant())) break;
            loose.AddRange(fs);
            root = ds[0];
        }
        MergeDir(root, gs);
        foreach (var f in loose)
        {
            try { System.IO.File.Copy(f, System.IO.Path.Combine(gs, System.IO.Path.GetFileName(f)), true); }
            catch { }
        }
        try { System.IO.Directory.Delete(tmp, true); } catch { }
    }

    // 上游警察包是「便携下载形态」：.zst 压缩的 sqlite + .delta.zlib 增量，
    // 必须展开成 police/unified.tracks.sqlite 等成品，_packs.py 才认。
    // 另外三个包是直接可用形态，这里检测不到 .distribution 就直接跳过。
    void RunPrepare()
    {
        string gs = System.IO.Path.Combine(here, "GameSub");
        string dist = System.IO.Path.Combine(gs, ".distribution");
        string need = System.IO.Path.Combine(gs, "prepare-needed.txt");
        if (!System.IO.Directory.Exists(dist) || !System.IO.File.Exists(need)) return;
        string ready = System.IO.Path.Combine(gs, "prepare-ready.txt");
        try
        {
            if (System.IO.File.Exists(ready) &&
                System.IO.File.ReadAllText(ready).Trim() == System.IO.File.ReadAllText(need).Trim())
                return;
        }
        catch { }
        string py = System.IO.Path.Combine(here, "runtime", "python.exe");
        string script = System.IO.Path.Combine(here, "_prepare.py");
        if (!System.IO.File.Exists(py) || !System.IO.File.Exists(script))
        {
            Log("prepare skipped: runtime/_prepare.py missing");
            return;
        }
        BeginInvoke((Action)delegate { StatusHold("展开字幕资源（首次 1~3 分钟，别关窗口）…", Color.FromArgb(200, 190, 150)); });
        var psi = new System.Diagnostics.ProcessStartInfo(py, "\"" + script + "\" \"" + gs + "\"");
        psi.UseShellExecute = false;
        psi.CreateNoWindow = true;
        psi.RedirectStandardOutput = true;
        psi.RedirectStandardError = true;
        psi.WorkingDirectory = here;
        using (var p = System.Diagnostics.Process.Start(psi))
        {
            string line;
            while ((line = p.StandardOutput.ReadLine()) != null)
            {
                string m = line;
                Log("prepare: " + m);
                BeginInvoke((Action)delegate { StatusHold(m, Color.FromArgb(200, 190, 150)); });
            }
            string err = p.StandardError.ReadToEnd();
            p.WaitForExit();
            if (p.ExitCode != 0)
                throw new Exception(err.Trim().Length > 0 ? err.Trim() : "资源展开失败");
        }
        Log("prepare done");
    }
    static void MergeDir(string from, string to)
    {
        System.IO.Directory.CreateDirectory(to);
        foreach (var f in System.IO.Directory.GetFiles(from))
        {
            string target = System.IO.Path.Combine(to, System.IO.Path.GetFileName(f));
            if (System.IO.File.Exists(target))
            {
                try { System.IO.File.SetAttributes(target, System.IO.FileAttributes.Normal); } catch { }
            }
            System.IO.File.Copy(f, target, true);
        }
        foreach (var d in System.IO.Directory.GetDirectories(from))
            MergeDir(d, System.IO.Path.Combine(to, System.IO.Path.GetFileName(d)));
    }

    // Mutex 偶尔会误判（例如进程刚起、mutext 还没建好），这里用命令行再确认一次。
    bool PythonwAlive()
    {
        try
        {
            var q = new ManagementObjectSearcher(
                "SELECT ProcessId,CommandLine FROM Win32_Process WHERE Name='pythonw.exe'");
            foreach (ManagementObject o in q.Get())
            {
                try
                {
                    string cl = o["CommandLine"] as string;
                    if (cl != null && cl.IndexOf("FishSub.pyw", StringComparison.OrdinalIgnoreCase) >= 0)
                        return true;
                }
                catch { }
            }
        }
        catch { }
        return false;
    }

    bool GameRunning()
    {
        foreach (var n in gameNames)
        {
            try
            {
                if (System.Diagnostics.Process.GetProcessesByName(n).Length > 0) return true;
            }
            catch { }
        }
        return false;
    }

    void FollowGame()
    {
        if (!autoFollow || followBusy) return;
        // 用户改了 config 里的名单不用重开启动器
        if ((DateTime.Now - gameNamesAt).TotalSeconds > 30) { gameNamesAt = DateTime.Now; gameNames = LoadGameNames(); }
        bool g = GameRunning();
        bool r = Running();
        // 守护：游戏还在跑，但字幕进程掉了（自己崩了 / 被别的程序清了）→ 拉回来。
        // 用户自己点「关闭字幕」后 60 秒内不拉，免得按了又自动起来。
        if (g && !r && !PythonwAlive()
            && (DateTime.Now - lastManualStop).TotalSeconds > 60
            && (DateTime.Now - lastRevive).TotalSeconds > 45)
        {
            lastRevive = DateTime.Now;
            gameWas = true;
            Log("follow revive game=true running=false");
            StatusHold("字幕没在跑，正在重新拉起…", Color.FromArgb(255, 204, 102));
            // 这里不能走 Go()：Go 一进去就 StopAll（写 stop.flag + 杀进程），
            // 而字幕是冷启动（加载 runtime + 索引要十几秒），会被自己反复掐死。
            ThreadPool.QueueUserWorkItem(delegate { SpawnPyw(); });
            return;
        }
        if (g == gameWas) return;          // 只认"开/关游戏"这个跳变，手动点关闭不会被立刻拉起来
        gameWas = g;
        followBusy = true;
        Log("follow game=" + g + " running=" + r);
        var th = new Thread(delegate ()
        {
            try
            {
                if (g && !r) { Status("检测到游戏，启动字幕…", Color.FromArgb(255, 204, 102)); Go(false, "启动中…"); }
                else if (!g && r) { Status("游戏已退出，关闭字幕", Color.FromArgb(255, 158, 199)); StopAll(false, null); }
            }
            catch (Exception ex) { Log("follow failed " + ex.Message); }
            finally { followBusy = false; }
        });
        th.IsBackground = true;
        th.Start();
    }

    void EnsureWatchdog()
    {
        try
        {
            var procs = System.Diagnostics.Process.GetProcessesByName("pythonw");
            foreach (var p in procs)
            {
                string cl = "";
                try { cl = WmiCommandLine(p.Id); } catch { }
                if (cl.IndexOf("_watchdog.pyw", StringComparison.OrdinalIgnoreCase) >= 0) return;
            }
            var psi = new ProcessStartInfo(pyw, "\"" + here + "\\_watchdog.pyw\"")
            {
                WorkingDirectory = here,
                UseShellExecute = false,
                CreateNoWindow = true
            };
            Process.Start(psi);
            Log("watchdog started by launcher");
        }
        catch (Exception ex) { Log("watchdog start failed " + ex.Message); }
    }

    static string WmiCommandLine(int pid)
    {
        using (var q = new System.Management.ManagementObjectSearcher(
            "SELECT CommandLine FROM Win32_Process WHERE ProcessId=" + pid))
        {
            foreach (System.Management.ManagementObject o in q.Get())
                return (o["CommandLine"] ?? "").ToString();
        }
        return "";
    }

    // Ctrl+F2：任何时刻都能把启动器叫出来 / 收回去。
    // 以前这个热键是 FishSub.pyw 注册的，字幕没在跑时按 F2 就是死的 —— 收进托盘后找回不来。
    const int WM_HOTKEY = 0x0312;
    const uint MOD_CONTROL = 0x0002, MOD_NOREPEAT = 0x4000, VK_F2 = 0x71;
    const int HOTKEY_F2 = 0x4F32;
    [DllImport("user32.dll")] static extern bool RegisterHotKey(IntPtr h, int id, uint mod, uint vk);
    [DllImport("user32.dll")] static extern bool UnregisterHotKey(IntPtr h, int id);

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        try { RegisterHotKey(Handle, HOTKEY_F2, MOD_CONTROL | MOD_NOREPEAT, VK_F2); }
        catch { }
    }

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == WM_HOTKEY && m.WParam.ToInt32() == HOTKEY_F2)
        {
            if (Visible) HideToTray(); else ShowTray();
            return;
        }
        base.WndProc(ref m);
    }

    void HideToTray()
    {
        Log("hide to tray");
        Hide();
        if (tray != null)
        {
            try { tray.BalloonTipTitle = "FishSub"; tray.BalloonTipText = "已收进托盘，双击图标打开启动器"; tray.ShowBalloonTip(2000); }
            catch { }
        }
    }

    void ShowTray()
    {
        Log("tray show");
        Show();
        WindowState = FormWindowState.Normal;
        Activate();
        BringToFront();
    }

    void QuitAll()
    {
        try { StopAll(false, null); } catch { }
        try { StopWatchdog(); } catch { }
        if (tray != null) { tray.Visible = false; tray.Dispose(); }
        Close();
    }





    static Color ParseHex(string hex)
    {
        try
        {
            if (hex != null && hex.Length == 7 && hex[0] == '#')
                return Color.FromArgb(
                    Convert.ToInt32(hex.Substring(1, 2), 16),
                    Convert.ToInt32(hex.Substring(3, 2), 16),
                    Convert.ToInt32(hex.Substring(5, 2), 16));
        }
        catch { }
        return Color.Empty;
    }

    void PaintSwatch(int i)
    {
        Color c = ParseHex(barColor[i]);
        if (c.IsEmpty)
        {
            swatch[i].BackColor = Color.FromArgb(34, 39, 48);
            swatch[i].ForeColor = Color.FromArgb(120, 130, 143);
            swatch[i].Text = "·";
            swatch[i].FlatAppearance.BorderColor = Color.FromArgb(96, 108, 124);
        }
        else
        {
            swatch[i].BackColor = c;
            swatch[i].Text = "";
            bool light = (c.R * 299 + c.G * 587 + c.B * 114) > 140000;
            swatch[i].FlatAppearance.BorderColor = light
                ? Color.FromArgb(70, 76, 88) : Color.FromArgb(210, 218, 230);
        }
    }

    static string AlignText(string a)
    {
        if (a == "w") return "左";
        if (a == "e") return "右";
        return "中";
    }

    void PaintAlign(int i)
    {
        if (alignBtn[i] == null) return;
        alignBtn[i].Text = AlignText(barAlign[i]);
    }

    void CycleAlign(int i)
    {
        barAlign[i] = (barAlign[i] == "e") ? "c" : (barAlign[i] == "c" ? "w" : "e");
        PaintAlign(i);
        SaveConf();
    }

    void PickColor(int i)
    {
        using (var dlg = new ColorDialog())
        {
            Color cur = ParseHex(barColor[i]);
            dlg.Color = cur.IsEmpty ? Color.White : cur;
            dlg.FullOpen = true;
            if (dlg.ShowDialog(this) != DialogResult.OK) return;
            barColor[i] = string.Format("#{0:x2}{1:x2}{2:x2}", dlg.Color.R, dlg.Color.G, dlg.Color.B);
            colorTouched[i] = true;
            PaintSwatch(i);
            Log("color " + BAR_KEYS[i] + " = " + barColor[i]);
            SaveConf();
        }
    }

    void PaintChk(int i)
    {
        chks[i].Text = (chkOn[i] ? "☑  " : "☐  ") + BAR_NAMES[i];
        chks[i].ForeColor = chkOn[i]
            ? Color.FromArgb(216, 222, 233)
            : Color.FromArgb(120, 130, 143);
    }

    // ---------- 控件小工具

    Label Add(int x, int y, string text, float size, bool bold, Color fg)
    {
        var l = new Label
        {
            Text = text,
            Location = new Point(S(x), S(y)),
            AutoSize = true,
            ForeColor = fg,
            Font = new Font("Microsoft YaHei UI", size, bold ? FontStyle.Bold : FontStyle.Regular),
            BackColor = Color.Transparent
        };
        Controls.Add(l);
        return l;
    }

    Button Btn(string text, int x, int y, bool primary, int w, EventHandler click)
    {
        var b = new Button
        {
            Text = text,
            Location = new Point(S(x), S(y)),
            Size = new Size(S(w), S(40)),
            FlatStyle = FlatStyle.Flat,
            ForeColor = primary ? Color.White : Color.FromArgb(216, 222, 233),
            BackColor = primary ? Color.FromArgb(47, 125, 50) : Color.FromArgb(43, 45, 49),
            Cursor = Cursors.Hand,
            Font = new Font("Microsoft YaHei UI", 10f)
        };
        b.FlatAppearance.BorderSize = 0;
        b.Click += click;
        Controls.Add(b);
        return b;
    }

    TrackBar MakeTrack(int x, int y, int w, int min, int max)
    {
        var t = new TrackBar
        {
            Location = new Point(S(x), S(y)),
            Width = S(w),
            Height = S(45),
            Minimum = min,
            Maximum = max,
            TickStyle = TickStyle.None,
            SmallChange = 1,
            LargeChange = 5,
            BackColor = Color.FromArgb(21, 23, 27)
        };
        Controls.Add(t);
        return t;
    }

    double HoldVal() { return Math.Round(trkHold.Value / 10.0, 1); }

    // ---------- 进程

    bool Running()
    {
        // 先看进程：Mutex 那条路偶尔认不到（进程刚起 / 名字不同），
        // 只靠它会让守护把活着的实例当没在跑，反复拉起、互相顶掉。
        if (PythonwAlive()) return true;
        try
        {
            using (var m = Mutex.OpenExisting("FishSub_SingleInstance"))
                return true;
        }
        catch { }
        return false;
    }

    void StopWatchdog()
    {
        // 退出启动器要连看护一起收，否则游戏还开着时它 4 秒内又把字幕拉起来
        try
        {
            var q = new ManagementObjectSearcher(
                "SELECT ProcessId,CommandLine FROM Win32_Process WHERE Name='pythonw.exe' OR Name='python.exe'");
            foreach (ManagementObject o in q.Get())
            {
                try
                {
                    string cl = o["CommandLine"] as string;
                    if (cl == null) continue;
                    if (cl.IndexOf("_watchdog.pyw", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    uint pid = (uint)o["ProcessId"];
                    using (var p = Process.GetProcessById((int)pid)) { p.Kill(); }
                    Log("watchdog killed " + pid);
                }
                catch { }
            }
        }
        catch { }
    }

    void Log(string msg)
    {
        try
        {
            System.IO.File.AppendAllText(here + "\\launcher.log",
                DateTime.Now.ToString("HH:mm:ss") + " " + msg + Environment.NewLine);
        }
        catch { }
    }


    // 用带控制台的 python.exe 复跑一次，把 stderr 留在 fishsub.err.log。
    // 玩家报「没起来、又找不到日志」时，这一份才是能看的。
    string Probe(string args)
    {
        string exe = python;
        if (exe == null || !File.Exists(exe)) return "no python.exe at " + exe;
        string text = "";
        try
        {
            var psi = new ProcessStartInfo(exe, args)
            {
                WorkingDirectory = here,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardError = true,
                RedirectStandardOutput = true
            };
            using (var p = Process.Start(psi))
            {
                string err = p.StandardError.ReadToEnd();
                string o = p.StandardOutput.ReadToEnd();
                bool exited = p.WaitForExit(9000);
                text = "[" + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "] " + exe + " " + args + Environment.NewLine
                       + "exited=" + exited + " code=" + (exited ? p.ExitCode.ToString() : "n/a") + Environment.NewLine
                       + (err.Length > 0 ? err.Trim() + Environment.NewLine : "")
                       + (o.Length > 0 ? o.Trim() + Environment.NewLine : "");
                if (!exited) { try { p.Kill(); } catch { } }
            }
        }
        catch (Exception ex)
        {
            text = "[" + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "] probe failed: " + ex.Message + Environment.NewLine;
        }
        try { File.AppendAllText(Path.Combine(here, "fishsub.err.log"), text); } catch { }
        return text;
    }
    void StopAll(bool report, string hint)
    {
        if (report) lastManualStop = DateTime.Now;
        if (hint != null) Status(hint, Color.FromArgb(255, 204, 102));
        int n = 0;
        try
        {
            System.IO.File.WriteAllText(here + "\\stop.flag", "1");
            Thread.Sleep(1300);
        }
        catch { }
        if (!Running())
        {
            Log("stop by flag");
            try { System.IO.File.Delete(here + "\\stop.flag"); } catch { }
            if (report) Status("已关闭", Color.FromArgb(255, 158, 199));
            return;
        }
        try
        {
            var q = new ManagementObjectSearcher(
                "SELECT ProcessId,CommandLine FROM Win32_Process WHERE Name='pythonw.exe' OR Name='python.exe'");
            foreach (ManagementObject o in q.Get())
            {
                try
                {
                    string cl = o["CommandLine"] as string;
                    if (cl == null) continue;
                    if (cl.IndexOf("FishSub.pyw", StringComparison.OrdinalIgnoreCase) < 0
                        && cl.IndexOf("gamesub", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    uint pid = (uint)o["ProcessId"];
                    using (var p = Process.GetProcessById((int)pid)) { p.Kill(); n++; }
                }
                catch { }
            }
        }
        catch { }
        Log("stop " + n);
        if (report) Status(n > 0 ? "已关闭 " + n + " 个进程" : "本来就没在跑", Color.FromArgb(255, 158, 199));
    }

    // 只拉起、不先杀：给「守护式跟随」用。
    void SpawnPyw()
    {
        try
        {
            string args = "\"" + here + "\\FishSub.pyw\"";
            var psi = new ProcessStartInfo(pyw, args)
            {
                WorkingDirectory = here,
                UseShellExecute = false,
                CreateNoWindow = true
            };
            try
            {
                psi.EnvironmentVariables.Remove("PYTHONHOME");
                psi.EnvironmentVariables.Remove("PYTHONPATH");
                psi.EnvironmentVariables.Remove("PYTHONSTARTUP");
            }
            catch { }
            using (var p = Process.Start(psi))
            {
                Thread.Sleep(3000);
                if (p.HasExited) Log("spawn " + args + " -> exited立刻 code=" + p.ExitCode);
                else Log("spawn " + args + " -> alive");
            }
        }
        catch (Exception ex) { Log("spawn failed " + ex.Message); }
    }

    void Go(bool withSettings, string hint)
    {
        if (busy) return;
        busy = true;
        if (hint != null) Status(hint, Color.FromArgb(255, 204, 102));
        var th = new Thread(delegate ()
        {
            try
            {
                StopAll(false, null);
                Thread.Sleep(600);
                CheckPacks();
                string args = "\"" + here + "\\FishSub.pyw\"";
                if (withSettings) args += " --settings";
                try
                {
                    var psi = new ProcessStartInfo(pyw, args)
                    {
                        WorkingDirectory = here,
                        UseShellExecute = false,
                        CreateNoWindow = true
                    };
                    // 从别人的启动脚本（例如 LARP 的 .cmd）里被拉起时，
                    // 环境里可能带着别处设置的 PYTHONHOME / PYTHONPATH，
                    // 会把自带 runtime 指到错误的库目录，导致 pythonw 秒退、
                    // 连 fishsub.log 都建不出来。这三个变量一律清掉。
                    try
                    {
                        psi.EnvironmentVariables.Remove("PYTHONHOME");
                        psi.EnvironmentVariables.Remove("PYTHONPATH");
                        psi.EnvironmentVariables.Remove("PYTHONSTARTUP");
                    }
                    catch { }
                    using (var p = Process.Start(psi)) { }
                    Log("spawn " + args);
                }
                catch (Exception ex)
                {
                    Log("spawn failed " + ex.Message);
                    BeginInvoke((Action)delegate
                    {
                        busy = false;
                        Status("启动失败：" + ex.Message, Color.FromArgb(255, 120, 120));
                    });
                    return;
                }
                bool up = false;
                for (int i = 0; i < 14; i++)          // 最多等 7 秒
                {
                    Thread.Sleep(500);
                    if (Running()) { up = true; break; }
                }
                BeginInvoke((Action)delegate
                {
                    busy = false;
                    if (up) Tick();
                    else
                    {
                        string diag = Probe(args);
                        Status("没起来 · 已写 fishsub.err.log", Color.FromArgb(255, 120, 120));
                        Log("probe " + diag.Replace(Environment.NewLine, " | "));
                    }
                });
            }
            catch (Exception ex)
            {
                Log("go failed " + ex);
                BeginInvoke((Action)delegate
                {
                    busy = false;
                    Status("启动失败：" + ex.Message, Color.FromArgb(255, 120, 120));
                });
            }
        });
        th.IsBackground = true;
        th.Start();
    }

    void StatusHold(string text, Color fg)
    {
        statusHoldAt = DateTime.Now;
        Status(text, fg);
    }

    void Status(string text, Color fg)
    {
        state.Text = text;
        state.ForeColor = fg;
        if (Environment.GetEnvironmentVariable("FISHSUB_DBG") == "1")
            Log("dbg status='" + state.Text + "' bounds=" + state.Bounds +
                " vis=" + state.Visible + " fg=" + fg);
    }

    void Tick()
    {
        // 解压/展开/下载在跑的时候别抢状态栏；刚说完一句结果也留 6 秒
        if (!busy && !packBusy && (DateTime.Now - statusHoldAt).TotalSeconds > 6)
        {
            if (Running()) Status("● 运行中", Color.FromArgb(102, 209, 122));
            else Status("○ 未运行", Color.FromArgb(141, 151, 163));
        }
        var t = new System.Windows.Forms.Timer { Interval = 1200 };
        t.Tick += delegate { t.Stop(); t.Dispose(); Tick(); };
        t.Start();
    }

    // ---------- 设置读写（走 _conf.py，跟主程序同一份 JSON）

    Dictionary<string, string> ReadConf()
    {
        var d = new Dictionary<string, string>();
        try
        {
            var psi = new ProcessStartInfo(python, "\"" + here + "\\_conf.py\" dump")
            {
                WorkingDirectory = here,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                StandardOutputEncoding = System.Text.Encoding.UTF8,
                CreateNoWindow = true
            };
            using (var p = Process.Start(psi))
            {
                string outp = p.StandardOutput.ReadToEnd();
                p.WaitForExit(8000);
                foreach (var line in outp.Split('\n'))
                {
                    var s = line.Trim();
                    int i = s.IndexOf('=');
                    if (i > 0) d[s.Substring(0, i)] = s.Substring(i + 1);
                }
            }
        }
        catch (Exception ex) { Log("read conf failed " + ex.Message); }
        return d;
    }

    void LoadConf()
    {
        var d = ReadConf();
        string v;
        if (d.TryGetValue("hold", out v))
        {
            double h; double.TryParse(v, System.Globalization.NumberStyles.Float,
                System.Globalization.CultureInfo.InvariantCulture, out h);
            trkHold.Value = Math.Max(trkHold.Minimum, Math.Min(trkHold.Maximum, (int)Math.Round(h * 10)));
            lbHoldVal.Text = (trkHold.Value / 10.0).ToString("0.0");
        }
        if (d.TryGetValue("game_only", out v)) { gameOnly = v.Trim() != "0"; PaintGate(); }
        for (int i = 0; i < BAR_KEYS.Length; i++)
        {
            if (d.TryGetValue("on_" + BAR_KEYS[i], out v)) { chkOn[i] = v != "0"; PaintChk(i); }
            if (d.TryGetValue("color_" + BAR_KEYS[i], out v)) { barColor[i] = v.Trim(); PaintSwatch(i); }
            if (d.TryGetValue("align_" + BAR_KEYS[i], out v))
            {
                string a = v.Trim();
                if (a == "w" || a == "c" || a == "e") barAlign[i] = a;
                PaintAlign(i);
            }
        }
        // gta 路径带中文，stdout 走代码页会乱，单独从 UTF-8 文件读
        try
        {
            string tmp = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "fishsub_gta_read.txt");
            var psi = new ProcessStartInfo(python, "\"" + here + "\\_conf.py\" dumpgta \"" + tmp + "\"")
            {
                WorkingDirectory = here,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                CreateNoWindow = true
            };
            using (var pp = Process.Start(psi)) { pp.StandardOutput.ReadToEnd(); pp.WaitForExit(8000); }
            if (System.IO.File.Exists(tmp))
                SetGta(System.IO.File.ReadAllText(tmp, System.Text.Encoding.UTF8).Trim());
        }
        catch (Exception ex) { Log("gta load failed " + ex.Message); }
    }

    void SaveConf()
    {
        var sb = new System.Text.StringBuilder();
        sb.Append("set hold=").Append(HoldVal().ToString("0.0", System.Globalization.CultureInfo.InvariantCulture));
        sb.Append(" auto_follow=").Append(autoFollow ? 1 : 0);
        sb.Append(" game_only=").Append(gameOnly ? 1 : 0);
        for (int i = 0; i < BAR_KEYS.Length; i++)
        {
            sb.Append(" on_").Append(BAR_KEYS[i]).Append('=').Append(chkOn[i] ? 1 : 0);
            sb.Append(" align_").Append(BAR_KEYS[i]).Append('=').Append(barAlign[i]);
            if (colorTouched[i])
                sb.Append(" color_").Append(BAR_KEYS[i]).Append('=').Append(barColor[i] ?? "");
        }
        // gta 路径含中文，不走命令行参数（会被代码页吃掉），单独写 UTF-8 临时文件再导入
        string gtaTmp = null;
        if (!string.IsNullOrEmpty(gtaPath))
        {
            try
            {
                gtaTmp = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "fishsub_gta_path.txt");
                System.IO.File.WriteAllText(gtaTmp, gtaPath, new System.Text.UTF8Encoding(false));
            }
            catch (Exception ex) { Log("gta tmp failed " + ex.Message); }
        }
        try
        {
            var psi = new ProcessStartInfo(python, "\"" + here + "\\_conf.py\" " + sb)
            {
                WorkingDirectory = here,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                StandardOutputEncoding = System.Text.Encoding.UTF8,
                CreateNoWindow = true
            };
            using (var p = Process.Start(psi))
            {
                p.StandardOutput.ReadToEnd();
                p.WaitForExit(8000);
            }
            if (gtaTmp != null)
            {
                var psi2 = new ProcessStartInfo(python, "\"" + here + "\\_conf.py\" setgta \"" + gtaTmp + "\"")
                {
                    WorkingDirectory = here,
                    UseShellExecute = false,
                    RedirectStandardOutput = true,
                StandardOutputEncoding = System.Text.Encoding.UTF8,
                    CreateNoWindow = true
                };
                using (var p2 = Process.Start(psi2))
                {
                    p2.StandardOutput.ReadToEnd();
                    p2.WaitForExit(8000);
                }
            }
            Log("saved " + sb);
            Status("已保存 · 立即生效",
                   Color.FromArgb(255, 158, 199));
        }
        catch (Exception ex)
        {
            Status("保存失败：" + ex.Message, Color.FromArgb(255, 120, 120));
        }
    }

    // ---------- 全屏配置：拉起主程序后发 Ctrl+Alt+F9

    [DllImport("user32.dll")]
    static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);

    void SendKeysCtrlAltF9()
    {
        const byte VK_CONTROL = 0x11, VK_F9 = 0x70;   // 0x70 = F1
        const uint UP = 0x0002;
        keybd_event(VK_CONTROL, 0, 0, UIntPtr.Zero);
        keybd_event(VK_F9, 0, 0, UIntPtr.Zero);
        Thread.Sleep(60);
        keybd_event(VK_F9, 0, UP, UIntPtr.Zero);
        keybd_event(VK_CONTROL, 0, UP, UIntPtr.Zero);
    }


    // ---------- GTA 启动程序 ----------
    void SetGta(string path)
    {
        gtaPath = path ?? "";
        if (tbGta == null) return;
        tbGta.Text = gtaPath;
        if (gtaPath.Length > 0)
            tbGta.SelectionStart = gtaPath.Length;
        Log("gta path = " + gtaPath);
    }

    void PickGta()
    {
        using (var dlg = new OpenFileDialog())
        {
            dlg.Title = "选择 GTA 启动程序";
            dlg.Filter = "启动程序|*.exe;*.bat;*.cmd;*.lnk|所有文件|*.*";
            dlg.CheckFileExists = true;
            if (gtaPath.Length > 0)
            {
                try { dlg.InitialDirectory = System.IO.Path.GetDirectoryName(gtaPath); } catch { }
            }
            if (dlg.ShowDialog(this) != DialogResult.OK) return;
            SetGta(dlg.FileName);
            SaveConf();
            Status("已保存 GTA 路径", Color.FromArgb(126, 217, 87));
        }
    }

    void LaunchGta()
    {
        if (gtaPath.Length == 0 || !System.IO.File.Exists(gtaPath))
        {
            MessageBox.Show(this, "先在下面选好 GTA 的启动程序（exe / bat / cmd / lnk）。",
                            "FishSub", MessageBoxButtons.OK, MessageBoxIcon.Information);
            return;
        }
        try
        {
            string ext = System.IO.Path.GetExtension(gtaPath).ToLowerInvariant();
            string dir = System.IO.Path.GetDirectoryName(gtaPath);
            if (ext == ".bat" || ext == ".cmd")
            {
                var psi = new ProcessStartInfo("cmd.exe", "/c \"" + gtaPath + "\"")
                {
                    WorkingDirectory = dir,
                    UseShellExecute = true,
                    WindowStyle = ProcessWindowStyle.Minimized
                };
                Process.Start(psi);
            }
            else
            {
                var psi = new ProcessStartInfo(gtaPath)
                {
                    WorkingDirectory = dir,
                    UseShellExecute = true
                };
                Process.Start(psi);
            }
            Log("launch gta: " + gtaPath);
            Status("已启动 GTA · 等它起来", Color.FromArgb(126, 217, 87));
        }
        catch (Exception ex)
        {
            MessageBox.Show(this, "启动失败：" + ex.Message, "FishSub",
                            MessageBoxButtons.OK, MessageBoxIcon.Warning);
        }
    }

    void FullscreenConfig()
    {
        new Thread(delegate ()
        {
            try
            {
                if (!Running())
                {
                    Go(false, "先启动…");
                    Thread.Sleep(9000);
                }
                SendKeysCtrlAltF9();
                Log("sent ctrl+f1");
            }
            catch (Exception ex) { Log("f9 failed " + ex.Message); }
        }) { IsBackground = true }.Start();
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr FindWindow(string cls, string title);
    [DllImport("user32.dll")]
    static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")]
    static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")]
    static extern bool SetWindowPos(IntPtr hWnd, IntPtr after, int x, int y, int cx, int cy, uint flags);
    static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);
    const uint SWP_NOMOVE = 0x0002, SWP_NOSIZE = 0x0001, SWP_NOACTIVATE = 0x0010;

    delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumWindowsProc cb, IntPtr p);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowTextLengthW(IntPtr h);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowTextW(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);

    static int PidOf(IntPtr h)
    {
        uint pid = 0;
        GetWindowThreadProcessId(h, out pid);
        return (int)pid;
    }

    static string ExeOf(int pid)
    {
        try { return Process.GetProcessById(pid).MainModule.FileName; }
        catch { return null; }
    }

    // 标题带版本号（FishSub 启动器 v1.8.1），精确匹配会一个都找不到 → 拿前缀比。
    static IntPtr FindLauncherWindow()
    {
        IntPtr found = IntPtr.Zero;
        EnumWindows(delegate(IntPtr h, IntPtr l)
        {
            int n = GetWindowTextLengthW(h);
            if (n > 0)
            {
                var sb = new StringBuilder(n + 2);
                GetWindowTextW(h, sb, sb.Capacity);
                if (sb.ToString().StartsWith("FishSub 启动器")) { found = h; return false; }
            }
            return true;
        }, IntPtr.Zero);
        return found;
    }

    [STAThread]
    static void Main()
    {
        // .NET Framework 默认只肯谈 TLS 1.0，连 GitHub 会被掐（"未能创建 SSL/TLS 安全通道"）
        try
        {
            System.Net.ServicePointManager.SecurityProtocol |=
                System.Net.SecurityProtocolType.Tls12;
        }
        catch { }
        // 单实例：已经有启动器就把那个叫到前面，自己退出
        IntPtr old = FindLauncherWindow();
        if (old != IntPtr.Zero)
        {
            // 同一个 exe 的重复启动 → 把已有窗口叫到前面，自己退出。
            // 但若是「另一个目录里的旧版启动器」占着这个位置（典型：玩家装了两份），
            // 留着它就会一直顶着旧版本，新版本永远起不来 → 直接收掉它再继续。
            int oldPid = PidOf(old);
            string oldExe = ExeOf(oldPid);
            bool sameExe = false;
            try
            {
                sameExe = oldExe != null && string.Equals(
                    System.IO.Path.GetFullPath(oldExe),
                    System.IO.Path.GetFullPath(Application.ExecutablePath),
                    StringComparison.OrdinalIgnoreCase);
            }
            catch { }
            if (sameExe)
            {
                ShowWindow(old, 9);
                SetForegroundWindow(old);
                return;
            }
            try
            {
                Process.GetProcessById(oldPid).Kill();
                try { System.IO.File.AppendAllText(System.IO.Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "launcher.log"), DateTime.Now.ToString("HH:mm:ss") + " took over old launcher pid=" + oldPid + " exe=" + (oldExe ?? "?") + Environment.NewLine); } catch { }
                Thread.Sleep(500);
            }
            catch { }
        }
        Application.EnableVisualStyles();
        bool trayMode = false;
        foreach (string a in Environment.GetCommandLineArgs())
            if (a.Trim().ToLower() == "--tray") trayMode = true;
        Application.Run(new FishSubLauncher(trayMode));
    }
}
