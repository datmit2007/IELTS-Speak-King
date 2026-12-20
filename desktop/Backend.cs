using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Threading;
using System.Web.Script.Serialization;

namespace SpeakKing
{
    internal sealed class Backend : IDisposable
    {
        private Process process;
        private IntPtr job;
        private readonly string importToken = Guid.NewGuid().ToString("N") + Guid.NewGuid().ToString("N");

        internal Uri Origin { get; private set; }

        internal void Start(string home, string appFiles, bool smoke)
        {
            string runtime = Path.Combine(appFiles, "runtime");
            var info = new ProcessStartInfo(Path.Combine(runtime, "core", "python.exe"));
            int port = AvailablePort(smoke);
            Origin = new Uri("http://127.0.0.1:" + port + "/");
            info.Arguments = "-B \"" + Path.Combine(home, "app", "server.py") + "\" --port " + port + " --no-open";
            info.WorkingDirectory = home;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.RedirectStandardOutput = true;
            info.RedirectStandardError = true;
            info.StandardOutputEncoding = System.Text.Encoding.UTF8;
            info.StandardErrorEncoding = System.Text.Encoding.UTF8;
            info.EnvironmentVariables["SPEAK_KING_HOME"] = home;
            info.EnvironmentVariables["SPEAK_KING_RUNTIME"] = runtime;
            info.EnvironmentVariables["SPEAK_KING_IMPORT_TOKEN"] = importToken;
            info.EnvironmentVariables["PYTHONUTF8"] = "1";
            info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            info.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
            info.EnvironmentVariables.Remove("PYTHONHOME");
            info.EnvironmentVariables.Remove("PYTHONPATH");
            info.EnvironmentVariables.Remove("PYTHONUSERBASE");
            info.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            string tools = Path.Combine(home, "Resource Pack", "Tools");
            info.EnvironmentVariables["PATH"] = tools + ";" + (info.EnvironmentVariables["PATH"] ?? "");

            process = new Process { StartInfo = info };
            process.OutputDataReceived += (sender, e) => { if (e.Data != null) Program.Log(home, e.Data); };
            process.ErrorDataReceived += (sender, e) => { if (e.Data != null) Program.Log(home, e.Data); };
            if (!process.Start())
                throw new InvalidOperationException("Could not start the local Speak King server.");
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            AttachJob();

            var timeout = Stopwatch.StartNew();
            while (timeout.Elapsed < TimeSpan.FromSeconds(25))
            {
                if (process.HasExited)
                    throw new InvalidOperationException("The local Speak King server stopped. See the desktop log.");
                try
                {
                    var json = new JavaScriptSerializer().DeserializeObject(Get("api/health", 800)) as Dictionary<string, object>;
                    object appId, root;
                    if (json != null && json.TryGetValue("app", out appId) && json.TryGetValue("root", out root)
                        && Object.Equals(appId, "english-listening-local/1") && SameDirectory(Convert.ToString(root), home))
                        return;
                }
                catch (WebException) { }
                Thread.Sleep(150);
            }
            throw new TimeoutException("The local Speak King server did not respond. See the desktop log.");
        }

        private static bool SameDirectory(string first, string second)
        {
            return String.Equals(Path.GetFullPath(first).TrimEnd('\\'), Path.GetFullPath(second).TrimEnd('\\'),
                                 StringComparison.OrdinalIgnoreCase);
        }

        internal string Get(string route, int timeout)
        {
            var request = (HttpWebRequest)WebRequest.Create(new Uri(Origin, route));
            request.Timeout = timeout;
            request.ReadWriteTimeout = timeout;
            request.Proxy = null;
            using (var response = request.GetResponse())
            using (var reader = new StreamReader(response.GetResponseStream()))
                return reader.ReadToEnd();
        }

        internal string ImportMedia(string path, string asrMode, string language, bool textOnly, string hevcTags, string speakerCount)
        {
            var route = textOnly ? "api/create/read" : "api/create/move";
            var request = (HttpWebRequest)WebRequest.Create(new Uri(Origin, route));
            request.Method = "POST";
            request.ContentType = "application/json";
            request.Proxy = null;
            request.Timeout = 5000;
            request.ReadWriteTimeout = 5000;
            request.Headers["X-Speak-King-Import"] = importToken;
            var data = System.Text.Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(new {
                path, asr_mode = asrMode, language, hevc_tags = hevcTags, speaker_count = speakerCount
            }));
            using (var stream = request.GetRequestStream())
                stream.Write(data, 0, data.Length);
            WebResponse response;
            try { response = request.GetResponse(); }
            catch (WebException error) { if (error.Response == null) throw; response = error.Response; }
            using (response)
            using (var reader = new StreamReader(response.GetResponseStream()))
                return reader.ReadToEnd();
        }

        internal bool IsBusy()
        {
            if (Origin == null || process == null || process.HasExited)
                return false;
            try
            {
                var status = new JavaScriptSerializer().DeserializeObject(Get("api/job", 600)) as Dictionary<string, object>;
                object current;
                if (status != null && status.TryGetValue("job", out current))
                {
                    var task = current as Dictionary<string, object>;
                    object state;
                    if (task != null && task.TryGetValue("status", out state)
                        && (Object.Equals(state, "running") || Object.Equals(state, "uploading")))
                        return true;
                }
                var resources = new JavaScriptSerializer().DeserializeObject(Get("api/resources", 600)) as Dictionary<string, object>;
                object download;
                if (resources != null && resources.TryGetValue("download", out download))
                {
                    var transfer = download as Dictionary<string, object>;
                    object state;
                    return transfer != null && transfer.TryGetValue("status", out state)
                        && (Object.Equals(state, "downloading") || Object.Equals(state, "installing") || Object.Equals(state, "removing"));
                }
            }
            catch (WebException) { }
            return false;
        }

        private static int AvailablePort(bool useAnyPort)
        {
            var listener = new TcpListener(IPAddress.Loopback, useAnyPort ? 0 : 8765);
            try { listener.Start(); }
            catch (SocketException)
            {
                listener = new TcpListener(IPAddress.Loopback, 0);
                listener.Start();
            }
            try { return ((IPEndPoint)listener.LocalEndpoint).Port; }
            finally { listener.Stop(); }
        }

        // Closing the job handle also shuts down any ASR or TTS subprocesses.
        private void AttachJob()
        {
            job = CreateJobObject(IntPtr.Zero, null);
            if (job == IntPtr.Zero)
                return;
            var limits = new ExtendedLimitInformation();
            limits.Basic.LimitFlags = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if (!SetInformationJobObject(job, 9, ref limits, Marshal.SizeOf(typeof(ExtendedLimitInformation)))
                || !AssignProcessToJobObject(job, process.Handle))
            {
                CloseHandle(job);
                job = IntPtr.Zero;
            }
        }

        public void Dispose()
        {
            if (job != IntPtr.Zero)
            {
                CloseHandle(job);
                job = IntPtr.Zero;
            }
            if (process == null)
                return;
            try
            {
                if (!process.HasExited && !process.WaitForExit(300))
                {
                    using (var stop = Process.Start(new ProcessStartInfo(
                        Path.Combine(Environment.SystemDirectory, "taskkill.exe"), "/PID " + process.Id + " /T /F")
                        { UseShellExecute = false, CreateNoWindow = true }))
                    {
                        if (stop != null)
                            stop.WaitForExit(3000);
                    }
                    if (!process.HasExited)
                        process.Kill();
                }
            }
            catch (InvalidOperationException) { }
            catch (Win32Exception) { }
            finally
            {
                process.Dispose();
                process = null;
            }
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct BasicLimitInformation
        {
            public long PerProcessUserTimeLimit;
            public long PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize;
            public UIntPtr MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass;
            public uint SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct IoCounters
        {
            public ulong ReadOperations;
            public ulong WriteOperations;
            public ulong OtherOperations;
            public ulong ReadBytes;
            public ulong WriteBytes;
            public ulong OtherBytes;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct ExtendedLimitInformation
        {
            public BasicLimitInformation Basic;
            public IoCounters Io;
            public UIntPtr ProcessMemoryLimit;
            public UIntPtr JobMemoryLimit;
            public UIntPtr PeakProcessMemoryUsed;
            public UIntPtr PeakJobMemoryUsed;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CreateJobObject(IntPtr attributes, string name);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetInformationJobObject(IntPtr handle, int infoClass,
            ref ExtendedLimitInformation value, int size);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr handle);
    }
}
