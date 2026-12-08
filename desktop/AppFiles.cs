using System.IO;

namespace SpeakKing
{
    internal static class AppFiles
    {
        internal static string Locate(string home)
        {
            string folder = Path.Combine(home, "App Files");
            if (!File.Exists(Path.Combine(home, "index.html"))
                || !File.Exists(Path.Combine(home, "app", "server.py")))
                throw new FileNotFoundException("Keep index.html and the app folder next to IELTS Speak King.exe.");
            if (!File.Exists(SplashImage(folder))
                || !File.Exists(Path.Combine(folder, "runtime", "core", "python.exe"))
                || !File.Exists(Path.Combine(folder, "WebView2Loader.dll")))
                throw new FileNotFoundException("App Files is missing or incomplete. Keep that folder next to IELTS Speak King.exe.");
            return folder;
        }

        internal static string SplashImage(string folder)
        {
            return Path.Combine(folder, "Splash.png");
        }
    }
}
