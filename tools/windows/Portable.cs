using System;
using System.IO;
using System.IO.Compression;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Reflection;
using System.Security.Cryptography;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("Minecraft 整合包迁移工具 · 免安装版")]
[assembly: AssemblyProduct("Minecraft 整合包迁移工具")]
[assembly: AssemblyVersion("6.0.0.0")]
[assembly: AssemblyFileVersion("6.0.0.0")]
[assembly: AssemblyCompany("Dreamtell")]

internal static class Portable
{
    const string Title = "Minecraft 整合包迁移工具";
    static string Hash(Stream s)
    {
        using (var sha = SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(s)).Replace("-","");
    }
    // 缓存命中只检查版本、关键资源大小和主程序哈希。首次解包另校验整个 ZIP。
    static bool Complete(string path)
    {
        try
        {
            if (!File.Exists(Path.Combine(path, ".ready")) ||
                File.ReadAllText(Path.Combine(path, ".ready")) != Payload.Hash) return false;
            foreach (var pair in Payload.Required)
            {
                if (new FileInfo(Path.Combine(path,pair.Key)).Length != pair.Value) return false;
            }
            using (var exe = File.OpenRead(Path.Combine(path,"app.exe"))) return Hash(exe)==Payload.ExeHash;
        }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
    }

    static void Prepare(string folder, BackgroundWorker worker)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(folder));
        var clock = Stopwatch.StartNew();
        FileStream handle = null;
        while (handle == null)
        {
            try { handle = File.Open(folder+".lock",FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.None); }
            catch (IOException)
            {
                if (clock.Elapsed.TotalSeconds > 120) throw;
                worker.ReportProgress(0,"正在等待另一个窗口完成准备…");
                Thread.Sleep(250);
            }
        }
        using(handle)
        {
            if (Complete(folder)) return;
            string staging = folder + ".new-" + Guid.NewGuid().ToString("N").Substring(0,12);
            string fullPrefix = staging + Path.DirectorySeparatorChar;
            Directory.CreateDirectory(staging);
            try
            {
                worker.ReportProgress(1,"正在校验程序文件…");
                using (Stream data = Assembly.GetExecutingAssembly().GetManifestResourceStream("Program.zip"))
                {
                    if (data==null || Hash(data)!=Payload.Hash)
                        throw new InvalidDataException("程序包校验失败，请重新复制免安装版。");
                    data.Position = 0;
                    using(var zip=new ZipArchive(data,ZipArchiveMode.Read))
                    {
                        if (zip.Entries.Count!=Payload.Count) throw new InvalidDataException();
                        int last = 0, n = 0;
                        foreach(var entry in zip.Entries)
                        {
                            if (!entry.FullName.StartsWith(Payload.Root,StringComparison.Ordinal))
                                throw new InvalidDataException();
                            string relative = entry.FullName.Substring(Payload.Root.Length);
                            if (relative.IndexOf(':')>=0 || Path.IsPathRooted(relative))
                                throw new InvalidDataException();
                            string path=Path.GetFullPath(Path.Combine(staging,relative));
                            if (!path.StartsWith(fullPrefix,StringComparison.OrdinalIgnoreCase))
                                throw new InvalidDataException();
                            Directory.CreateDirectory(Path.GetDirectoryName(path));
                            using (Stream input=entry.Open())
                            using (var output=new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.None))
                            {
                                input.CopyTo(output);
                                if (output.Length!=entry.Length) throw new InvalidDataException();
                            }
                            int percent = 3 + 95 * (++n) / Payload.Count;
                            if (percent != last)
                            {
                                last = percent;
                                worker.ReportProgress(percent,"正在准备本机缓存    "+percent+"%");
                            }
                        }
                    }
                }
                File.WriteAllText(Path.Combine(staging,".ready"),Payload.Hash);
                if (!Complete(staging)) throw new IOException("文件不完整。请检查磁盘空间和安全软件提示。");
                if (Directory.Exists(folder)) Directory.Move(folder,folder+".old-"+Guid.NewGuid().ToString("N").Substring(0,10));
                Directory.Move(staging,folder);
                worker.ReportProgress(100,"正在启动…");
            }
            finally
            {
                if (Directory.Exists(staging))
                    try { Directory.Delete(staging,true); } catch (IOException) {} catch (UnauthorizedAccessException) {}
            }
        }
    }
    static void ShowProgress(string folder)
    {
        Application.EnableVisualStyles();
        using(var form=new Form())
        using(var worker=new BackgroundWorker())
        {
            Exception failed = null;
            form.Text=Title+" · 免安装版";
            form.Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            form.StartPosition=FormStartPosition.CenterScreen;
            form.FormBorderStyle=FormBorderStyle.FixedDialog;
            form.ControlBox=false;
            form.ClientSize=new Size(440,148);
            form.BackColor=Color.White;
            form.Font=new Font("Microsoft YaHei UI",10);
            var heading = new Label {Text="正在准备本机缓存",AutoSize=true,Left=24,Top=20,
                Font=new Font(form.Font.FontFamily,13,FontStyle.Bold),ForeColor=Color.FromArgb(23,66,135)};
            var bar = new ProgressBar {Left=24,Top=65,Width=390,Height=14};
            var note = new Label {Text="此版本只需准备一次，下次可直接启动。",AutoSize=true,Left=24,Top=98,
                ForeColor=Color.FromArgb(68,85,110)};
            form.Controls.AddRange(new Control[]{heading,bar,note});
            worker.WorkerReportsProgress=true;
            worker.DoWork += delegate {Prepare(folder,worker);};
            worker.ProgressChanged += delegate(object s,ProgressChangedEventArgs e) {bar.Value=e.ProgressPercentage;heading.Text=(string)e.UserState;};
            worker.RunWorkerCompleted += delegate(object s,RunWorkerCompletedEventArgs e) {failed=e.Error;form.Close();};
            form.Shown += delegate {worker.RunWorkerAsync();};
            form.FormClosing += delegate(object s,FormClosingEventArgs e) {if (worker.IsBusy && e.CloseReason==CloseReason.UserClosing) e.Cancel=true;};
            Application.Run(form);
            if (failed!=null) throw failed;
        }
    }
    [STAThread]
    public static int Main()
    {
        try
        {
            var local=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (String.IsNullOrEmpty(local)) throw new IOException("无法定位本地应用数据目录。");
            var folder=Path.Combine(local,"MCTool","Portable",Payload.Hash.Substring(0,16));
            if (!Complete(folder)) ShowProgress(folder);
            var start=new ProcessStartInfo(Path.Combine(folder,"app.exe")) {UseShellExecute=false,WorkingDirectory=folder};
            using(Process app=Process.Start(start)) {}
            return 0;
        }
        catch (Exception ex)
        {
            MessageBox.Show("无法启动免安装版。\n\n"+ex.Message,Title,MessageBoxButtons.OK,MessageBoxIcon.Error);
            return 1;
        }
    }
}
