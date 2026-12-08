using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("IELTS Speak King")]
[assembly: AssemblyProduct("IELTS Speak King")]
[assembly: AssemblyVersion("1.0.1.0")]
[assembly: AssemblyFileVersion("1.0.1.0")]
[assembly: AssemblyInformationalVersion("1.0.1")]

namespace SpeakKing
{
    internal static class Program
    {
        internal const string Name = "IELTS Speak King";
        private static readonly object LogLock = new object();

        [STAThread]
        private static int Main(string[] arguments)
        {
            AppContext.SetSwitch("Switch.System.IO.UseLegacyPathHandling", false);
            AppContext.SetSwitch("Switch.System.IO.BlockLongPaths", false);

            string executable = Assembly.GetExecutingAssembly().Location;
            string home = Path.GetDirectoryName(executable);
            bool smoke = arguments.Contains("--smoke");
            bool webviewSmoke = arguments.Contains("--webview-smoke");
            AppDomain.CurrentDomain.AssemblyResolve += LoadEmbeddedAssembly;
            string mutexName;
            using (var sha = SHA256.Create())
            {
                byte[] key = sha.ComputeHash(Encoding.UTF8.GetBytes(home.ToUpperInvariant()));
                mutexName = "Local\\IELTSSpeakKing-" + BitConverter.ToString(key).Replace("-", "").ToLowerInvariant();
            }

            using (var mutex = new Mutex(false, mutexName))
            {
                bool locked = false;
                try
                {
                    try { locked = mutex.WaitOne(0); }
                    catch (AbandonedMutexException) { locked = true; }
                    if (!locked)
                    {
                        if (!smoke && !webviewSmoke)
                            BringExistingWindowForward(executable);
                        return 4;
                    }
                    Log(home, "Starting desktop launcher.");
                    string files = AppFiles.Locate(home);
                    if (smoke)
                    {
                        using (var backend = new Backend())
                        {
                            backend.Start(home, files, true);
                            if (backend.Get("", 2000).IndexOf(Name, StringComparison.OrdinalIgnoreCase) < 0)
                                throw new InvalidDataException("The bundled home page did not load.");
                            Log(home, "Smoke check passed at " + backend.Origin);
                        }
                        return 0;
                    }
                    return OpenWindow(executable, home, files, webviewSmoke);
                }
                catch (Exception error)
                {
                    Log(home, error.ToString());
                    if (!smoke && !webviewSmoke)
                        MessageBox.Show(error.Message, Name, MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return 1;
                }
                finally
                {
                    if (locked)
                        mutex.ReleaseMutex();
                }
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static int OpenWindow(string executable, string home, string appFiles, bool smoke)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (var window = new MainWindow(executable, home, appFiles, smoke))
            {
                Application.Run(window);
                return window.ExitCode;
            }
        }

        private static Assembly LoadEmbeddedAssembly(object sender, ResolveEventArgs args)
        {
            var name = new AssemblyName(args.Name).Name;
            if (name != "Microsoft.Web.WebView2.Core" && name != "Microsoft.Web.WebView2.WinForms")
                return null;
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(name + ".dll"))
            using (var buffer = new MemoryStream())
            {
                stream.CopyTo(buffer);
                return Assembly.Load(buffer.ToArray());
            }
        }

        internal static void LoadWebViewLibrary(string appFiles)
        {
            string library = Path.Combine(appFiles, "WebView2Loader.dll");
            if (LoadLibrary(library) == IntPtr.Zero)
                throw new Win32Exception(Marshal.GetLastWin32Error(), "Could not load the WebView2 launcher library.");
        }

        internal static void Log(string home, string message)
        {
            lock (LogLock)
            {
                try
                {
                    string folder = Path.Combine(home, "Projects", ".state");
                    Directory.CreateDirectory(folder);
                    var log = new FileInfo(Path.Combine(folder, "desktop.log"));
                    if (log.Exists && log.Length >= 2 * 1024 * 1024)
                        File.WriteAllText(log.FullName, String.Empty);
                    File.AppendAllText(log.FullName, DateTime.Now.ToString("s") + " " + message + Environment.NewLine);
                }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }

        private static void BringExistingWindowForward(string executable)
        {
            using (var current = Process.GetCurrentProcess())
            {
                foreach (var candidate in Process.GetProcessesByName(current.ProcessName))
                {
                    using (candidate)
                    {
                        if (candidate.Id == current.Id)
                            continue;
                        try
                        {
                            if (candidate.MainWindowHandle == IntPtr.Zero
                                || !String.Equals(candidate.MainModule.FileName, executable, StringComparison.OrdinalIgnoreCase))
                                continue;
                            ShowWindow(candidate.MainWindowHandle, 9);
                            SetForegroundWindow(candidate.MainWindowHandle);
                            return;
                        }
                        catch (InvalidOperationException) { }
                        catch (Win32Exception) { }
                    }
                }
            }
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr LoadLibrary(string path);

        [DllImport("user32.dll")]
        private static extern bool ShowWindow(IntPtr window, int command);

        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr window);
    }
}
