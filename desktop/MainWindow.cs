using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace SpeakKing
{
    internal sealed class MainWindow : Form
    {
        private readonly string home;
        private readonly string appFiles;
        private readonly bool smoke;
        private readonly Backend backend = new Backend();
        private readonly Panel content;
        private readonly Panel startup;
        private readonly Bitmap startupIcon;
        private readonly Label status;
        private readonly TitleBar titleBar;
        private FormWindowState previousWindowState;
        private Rectangle previousWindowBounds;
        private bool fullscreen;
        private string selectedMediaPath;
        private string selectedMediaToken;
        private bool pickingMedia;
        private bool webviewReady;
        private bool backendReady;

        internal int ExitCode { get; private set; }

        internal MainWindow(string executable, string home, string appFiles, bool smoke)
        {
            this.home = home;
            this.appFiles = appFiles;
            this.smoke = smoke;
            Text = Program.Name;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(1180, 760);
            MinimumSize = new Size(520, 420);
            AutoScaleMode = AutoScaleMode.Dpi;
            BackColor = TitleBar.Surface;
            using (var icon = Icon.ExtractAssociatedIcon(executable))
                if (icon != null)
                    Icon = (Icon)icon.Clone();

            startup = new Panel { Size = new Size(320, 216), BackColor = BackColor };
            startupIcon = new Bitmap(AppFiles.SplashImage(appFiles));
            var book = new PictureBox
            {
                Image = startupIcon, SizeMode = PictureBoxSizeMode.Zoom,
                Bounds = new Rectangle(96, 44, 128, 128), AccessibleName = Program.Name
            };
            status = new Label
            {
                Text = "Starting…", Font = new Font("Segoe UI", 11), TextAlign = ContentAlignment.MiddleCenter,
                ForeColor = Color.FromArgb(187, 187, 190), Bounds = new Rectangle(0, 180, 320, 30)
            };
            startup.Controls.Add(book);
            startup.Controls.Add(status);
            content = new Panel { Dock = DockStyle.Fill };
            content.Controls.Add(startup);
            Controls.Add(content);
            titleBar = new TitleBar(this);
            Controls.Add(titleBar);
            CenterStartup();
            content.Resize += (sender, args) => CenterStartup();
            Shown += Start;
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            ApplyTitleBarTheme();
        }

        protected override void WndProc(ref Message message)
        {
            const int calculateClientArea = 0x83;
            const int hitTest = 0x84;
            if (message.Msg == calculateClientArea && !fullscreen && message.LParam != IntPtr.Zero)
            {
                int proposedTop = Marshal.ReadInt32(message.LParam, sizeof(int));
                base.WndProc(ref message);
                int top = IsZoomed(message.HWnd)
                    ? Math.Max(proposedTop, Screen.FromHandle(message.HWnd).WorkingArea.Top)
                    : proposedTop;
                Marshal.WriteInt32(message.LParam, sizeof(int), top);
                return;
            }
            base.WndProc(ref message);
            if (message.Msg == hitTest && !fullscreen && WindowState == FormWindowState.Normal &&
                message.Result == (IntPtr)1)
            {
                long position = message.LParam.ToInt64();
                Point point = PointToClient(new Point(unchecked((short)position), unchecked((short)(position >> 16))));
                int edge = SystemInformation.FrameBorderSize.Height;
                if (point.Y >= 0 && point.Y < edge)
                    message.Result = (IntPtr)(point.X < edge ? 13 : point.X >= ClientSize.Width - edge ? 14 : 12);
            }
        }

        private void ApplyTitleBarTheme()
        {
            const int useImmersiveDarkMode = 20;
            const int captionColor = 35;
            const int textColor = 36;
            int dark = 1;
            int background = ColorTranslator.ToWin32(TitleBar.Surface);
            int foreground = ColorTranslator.ToWin32(Color.FromArgb(232, 232, 234));
            DwmSetWindowAttribute(Handle, useImmersiveDarkMode, ref dark, sizeof(int));
            DwmSetWindowAttribute(Handle, captionColor, ref background, sizeof(int));
            DwmSetWindowAttribute(Handle, textColor, ref foreground, sizeof(int));
        }

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);

        [DllImport("user32.dll")]
        private static extern bool IsZoomed(IntPtr window);

        private void CenterStartup()
        {
            startup.Location = new Point(Math.Max(0, (content.Width - startup.Width) / 2),
                                         Math.Max(0, (content.Height - startup.Height) / 2));
        }

        private async void Start(object sender, EventArgs args)
        {
            try
            {
                status.Text = "Starting local workspace…";
                await Task.Run(() => backend.Start(home, appFiles, smoke));
                backendReady = true;
                if (IsDisposed)
                    return;

                Program.LoadWebViewLibrary(appFiles);
                string profile = Path.Combine(home, "Projects", ".state", "webview");
                var environment = await CoreWebView2Environment.CreateAsync(null, profile);
                if (IsDisposed)
                    return;
                var web = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor, Visible = false };
                content.Controls.Add(web);
                await web.EnsureCoreWebView2Async(environment);
                var view = web.CoreWebView2;
                view.Settings.IsPasswordAutosaveEnabled = false;
                view.Settings.IsGeneralAutofillEnabled = false;
                view.Settings.AreDevToolsEnabled = false;
                view.Settings.IsStatusBarEnabled = false;
                view.NavigationStarting += (from, move) =>
                {
                    if (IsLocal(move.Uri))
                    {
                        titleBar.SetAmbient(String.Empty);
                        return;
                    }
                    move.Cancel = true;
                    if (move.IsUserInitiated)
                        OpenExternal(move.Uri);
                };
                view.NewWindowRequested += (from, open) =>
                {
                    open.Handled = true;
                    if (!open.IsUserInitiated)
                        return;
                    if (IsLocal(open.Uri))
                        view.Navigate(open.Uri);
                    else
                        OpenExternal(open.Uri);
                };
                await view.AddScriptToExecuteOnDocumentCreatedAsync(
                    "if (window === window.top && location.origin === '" + backend.Origin.GetLeftPart(UriPartial.Authority)
                    + "') { window.speakKingDesktop = true; window.speakKingText = true; window.speakKingMediaPicker = true; window.speakKingHevcImport = true; window.speakKingSpeakerCount = true; }");
                view.WebMessageReceived += async (from, message) =>
                {
                    if (!IsLocal(message.Source))
                        return;
                    if (message.WebMessageAsJson == "\"speak-king:fullscreen:enter\"")
                        SetFullscreen(true);
                    else if (message.WebMessageAsJson == "\"speak-king:fullscreen:exit\"")
                        SetFullscreen(false);
                    else if (message.WebMessageAsJson.StartsWith("\"speak-king:ambient:", StringComparison.Ordinal))
                        titleBar.SetAmbient(message.TryGetWebMessageAsString().Substring("speak-king:ambient:".Length));
                    else if (message.WebMessageAsJson.StartsWith("\"speak-king:save-text:", StringComparison.Ordinal))
                    {
                        string id = message.TryGetWebMessageAsString().Substring("speak-king:save-text:".Length);
                        string saveStatus = await SaveTranscript(id);
                        if (!IsDisposed && IsLocal(view.Source))
                            view.PostWebMessageAsString("speak-king:saved:" + id + ":" + saveStatus);
                    }
                    else if (message.WebMessageAsJson == "\"speak-king:select-video\"" ||
                             message.WebMessageAsJson == "\"speak-king:select-media\"")
                    {
                        if (pickingMedia) return;
                        pickingMedia = true;
                        string result = "null";
                        try
                        {
                            var textOnly = message.WebMessageAsJson == "\"speak-king:select-media\"";
                            await Task.Yield();
                            if (IsDisposed || !IsLocal(view.Source)) return;
                            var path = PickOriginalMedia(textOnly);
                            if (path != null)
                            {
                                var file = new FileInfo(path);
                                var size = file.Length;
                                selectedMediaPath = file.FullName;
                                selectedMediaToken = Guid.NewGuid().ToString("N");
                                result = new JavaScriptSerializer().Serialize(new {
                                    name = file.Name, size, windowsToken = selectedMediaToken
                                });
                            }
                        }
                        catch (Exception) { result = "{\"error\":\"Could not read the selected file.\"}"; }
                        finally { pickingMedia = false; }
                        if (!IsDisposed && IsLocal(view.Source))
                            await view.ExecuteScriptAsync("window.speakKingSelectedMedia?.(" + result + ")");
                    }
                    else if (message.WebMessageAsJson.StartsWith("\"speak-king:import-video:", StringComparison.Ordinal)
                        || message.WebMessageAsJson.StartsWith("\"speak-king:transcribe:", StringComparison.Ordinal))
                    {
                        string result;
                        try
                        {
                            var parts = message.TryGetWebMessageAsString().Split(':');
                            bool textOnly = parts[1] == "transcribe";
                            string language = parts.Length > 3 ? parts[3] : null;
                            string path;
                            string hevcTags = parts.Length > 5 ? parts[5] : null;
                            string speakerCount = textOnly && parts.Length > 6 ? parts[6] : null;
                            if (parts.Length > 4 && parts[4].Length > 0)
                            {
                                path = parts[4] == selectedMediaToken ? selectedMediaPath : null;
                                result = "{\"error\":\"This selection expired. Choose the file again.\"}";
                            }
                            else
                            {
                                var files = message.AdditionalObjects;
                                var file = files != null && files.Count == 1 ? files[0] as FileInfo : null;
                                path = file == null ? null : file.FullName;
                                result = "{\"pathUnavailable\":true}";
                            }
                            if (path != null)
                                result = await Task.Run(() => backend.ImportMedia(path, parts[2], language, textOnly, hevcTags, speakerCount));
                        }
                        catch (Exception) { result = "{\"error\":\"Could not open this file. Try selecting it again.\"}"; }
                        if (!IsDisposed && IsLocal(view.Source))
                            await view.ExecuteScriptAsync("window.speakKingImportResult?.(" + result + ")");
                    }
                };
                view.ContainsFullScreenElementChanged += (from, changed) => SetFullscreen(view.ContainsFullScreenElement);
                view.NavigationCompleted += async (from, navigation) =>
                {
                    if (webviewReady)
                        return;
                    try
                    {
                        if (!navigation.IsSuccess)
                            throw new InvalidOperationException("The app window could not load its local page.");
                        webviewReady = true;
                        startup.Visible = false;
                        web.Visible = true;
                        Text = Program.Name;
                        if (smoke)
                        {
                            string pageTitle = await view.ExecuteScriptAsync("document.title");
                            if (pageTitle.IndexOf(Program.Name, StringComparison.OrdinalIgnoreCase) < 0)
                                throw new InvalidOperationException("The desktop window did not display the packaged home page.");
                            Program.Log(home, "WebView2 smoke check passed at " + backend.Origin);
                            Close();
                        }
                    }
                    catch (Exception error) { ShowFailure(error); }
                };
                view.Navigate(backend.Origin.AbsoluteUri);
            }
            catch (Exception error) { ShowFailure(error); }
        }

        private string PickOriginalMedia(bool textOnly)
        {
            using (var picker = new OpenFileDialog())
            {
                picker.Title = textOnly ? "Select the original audio or video to transcribe" : "Select the original video to add";
                picker.CheckFileExists = true;
                picker.RestoreDirectory = true;
                return picker.ShowDialog(this) == DialogResult.OK ? picker.FileName : null;
            }
        }

        private async Task<string> SaveTranscript(string id)
        {
            Guid parsed;
            if (!Guid.TryParseExact(id, "N", out parsed))
                return "error";
            try
            {
                string json = await Task.Run(() => backend.Get("api/transcripts/" + parsed.ToString("N"), 5000));
                var entry = new JavaScriptSerializer { MaxJsonLength = Int32.MaxValue }.Deserialize<Transcript>(json);
                using (var picker = new SaveFileDialog())
                {
                    picker.Title = "Save transcript";
                    picker.Filter = "Text files (*.txt)|*.txt";
                    picker.DefaultExt = "txt";
                    picker.FileName = Path.GetFileNameWithoutExtension(entry.Name) + ".txt";
                    picker.RestoreDirectory = true;
                    if (IsDisposed || picker.ShowDialog(this) != DialogResult.OK)
                        return "cancel";
                    if (!String.Equals(Path.GetExtension(picker.FileName), ".txt", StringComparison.OrdinalIgnoreCase))
                        return "error";
                    File.WriteAllText(picker.FileName, entry.Text, new System.Text.UTF8Encoding(false));
                }
                return "ok";
            }
            catch (Exception) { return "error"; }
        }

        private sealed class Transcript
        {
            public string Name { get; set; }
            public string Text { get; set; }
        }

        private void ShowFailure(Exception error)
        {
            ExitCode = 1;
            Program.Log(home, error.ToString());
            if (!smoke && !IsDisposed)
            {
                string message = error is WebView2RuntimeNotFoundException
                    ? "Microsoft Edge WebView2 Runtime is required to display Speak King."
                    : error.Message;
                MessageBox.Show(this, message, Program.Name, MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            if (!IsDisposed)
                Close();
        }

        private bool IsLocal(string url)
        {
            Uri address;
            return Uri.TryCreate(url, UriKind.Absolute, out address)
                && address.Scheme == backend.Origin.Scheme && address.Host == backend.Origin.Host && address.Port == backend.Origin.Port;
        }

        private static void OpenExternal(string url)
        {
            Uri target;
            if (!Uri.TryCreate(url, UriKind.Absolute, out target) || (target.Scheme != "http" && target.Scheme != "https"))
                return;
            try { Process.Start(new ProcessStartInfo(target.AbsoluteUri) { UseShellExecute = true }); }
            catch (Win32Exception) { }
        }

        private void SetFullscreen(bool enabled)
        {
            if (fullscreen == enabled)
                return;
            fullscreen = enabled;
            if (enabled)
            {
                Rectangle screenBounds = Screen.FromHandle(Handle).Bounds;
                previousWindowState = WindowState;
                previousWindowBounds = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
                WindowState = FormWindowState.Normal;
                FormBorderStyle = FormBorderStyle.None;
                titleBar.Hide();
                Bounds = screenBounds;
            }
            else
            {
                FormBorderStyle = FormBorderStyle.Sizable;
                titleBar.Show();
                Bounds = previousWindowBounds;
                WindowState = previousWindowState;
                ApplyTitleBarTheme();
            }
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (!smoke && ExitCode == 0 && backendReady && backend.IsBusy())
            {
                e.Cancel = MessageBox.Show(this, "Closing Speak King stops the current task. Close the app?",
                    Program.Name, MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.Yes;
            }
            base.OnFormClosing(e);
        }

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            backend.Dispose();
            base.OnFormClosed(e);
        }

        protected override void Dispose(bool disposing)
        {
            base.Dispose(disposing);
            if (disposing && startupIcon != null)
                startupIcon.Dispose();
        }
    }
}
