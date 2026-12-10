using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("KaTip")]
[assembly: AssemblyDescription("KaTip - Lokal ve Tasinabilir Toplanti Asistani")]
[assembly: AssemblyProduct("KaTip")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class Program
{
    [STAThread]
    private static void Main(string[] args)
    {
        try
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string batPath = Path.Combine(baseDir, "start.bat");
            if (!File.Exists(batPath))
            {
                MessageBox.Show(
                    "start.bat dosyasi bulunamadi:\n" + batPath,
                    "KaTip - Baslatma Hatasi",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return;
            }

            string extraArgs = args != null && args.Length > 0 ? " " + string.Join(" ", args) : "";
            var psi = new ProcessStartInfo
            {
                FileName = "cmd.exe",
                Arguments = "/c \"\"" + batPath + "\"" + extraArgs + "\"",
                WorkingDirectory = baseDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden
            };
            Process.Start(psi);
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "KaTip baslatilamadi:\n" + ex.Message,
                "KaTip - Hata",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
        }
    }
}
