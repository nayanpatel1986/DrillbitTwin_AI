using System;
using System.Diagnostics;
using System.IO;

internal static class DrillbitTwinLauncher
{
    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            string root = AppDomain.CurrentDomain.BaseDirectory;
#if STOP
            string script = "DrillbitTwin stop.bat";
#else
            string script = "DrillbitTwin start.bat";
#endif
            string path = Path.Combine(root, script);
            if (!File.Exists(path))
            {
                System.Windows.Forms.MessageBox.Show(
                    script + " was not found. Extract the complete ZIP before starting the application.",
                    "Drillbit Twin",
                    System.Windows.Forms.MessageBoxButtons.OK,
                    System.Windows.Forms.MessageBoxIcon.Error);
                return 1;
            }

            ProcessStartInfo startInfo = new ProcessStartInfo
            {
                FileName = Environment.GetEnvironmentVariable("ComSpec") ?? "cmd.exe",
                Arguments = "/d /c \"\"" + path + "\"\"",
                WorkingDirectory = root,
                UseShellExecute = true
            };
            Process.Start(startInfo);
            return 0;
        }
        catch (Exception error)
        {
            System.Windows.Forms.MessageBox.Show(
                error.Message,
                "Drillbit Twin",
                System.Windows.Forms.MessageBoxButtons.OK,
                System.Windows.Forms.MessageBoxIcon.Error);
            return 1;
        }
    }
}
