// Free-RPA Next —— 自签名测试用的 signtool 代理（仅本机测试，不用于正式发布）。
//
// 背景：Tauri bundler 在 NSIS 打包阶段会直接调用 signtool.exe（即使配置了 signCommand 也会先 verify），
// 而本机没有安装 Windows SDK（没有 signtool.exe）；这里用系统自带的 .NET Framework csc.exe 编译一个
// 轻量代理，并让构建脚本通过 TAURI_WINDOWS_SIGNTOOL_PATH 指向它：
//   - `verify /pa <file>`：只判断文件是否已带 Authenticode 签名（有则返回 0，跳过重复签名）；
//   - `sign ... <file>`：转交 scripts/sign-selfsigned.ps1 用测试证书 + PowerShell 签名。
// 正式证书发布请安装 Windows SDK 并使用真正的 signtool / 云签名工具。
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography.X509Certificates;

class Program
{
    static string Quote(string s)
    {
        return "\"" + (s ?? "").Replace("\"", "\\\"") + "\"";
    }

    static int Main(string[] args)
    {
        try
        {
            if (args.Length == 0)
            {
                Console.Error.WriteLine("signtool-shim: no arguments");
                return 1;
            }
            string cmd = args[0].ToLowerInvariant();
            if (cmd == "verify")
            {
                string target = args.LastOrDefault(a => File.Exists(a));
                if (string.IsNullOrEmpty(target) || !File.Exists(target)) return 1;
                try
                {
                    X509Certificate.CreateFromSignedFile(target);
                    return 0;
                }
                catch
                {
                    return 1;
                }
            }
            if (cmd == "sign")
            {
                string target = args.LastOrDefault(a => File.Exists(a));
                if (string.IsNullOrEmpty(target) || !File.Exists(target))
                {
                    Console.Error.WriteLine("signtool-shim: sign target not found");
                    return 1;
                }
                string timestamp = Environment.GetEnvironmentVariable("RPA_SIGNTOOL_SHIM_TIMESTAMP");
                for (int i = 1; i < args.Length - 1; i++)
                {
                    if ((args[i] == "/t" || args[i] == "/tr" || args[i] == "-t") && !args[i + 1].StartsWith("/"))
                    {
                        timestamp = args[i + 1];
                    }
                }
                string script = Environment.GetEnvironmentVariable("RPA_SIGNTOOL_SHIM_SCRIPT");
                string subject = Environment.GetEnvironmentVariable("RPA_SIGNTOOL_SHIM_SUBJECT");
                if (string.IsNullOrEmpty(subject)) subject = "CN=Free-RPA Next (Test)";
                if (string.IsNullOrEmpty(script) || !File.Exists(script))
                {
                    Console.Error.WriteLine("signtool-shim: RPA_SIGNTOOL_SHIM_SCRIPT not set or missing: " + script);
                    return 1;
                }
                string ps = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), @"WindowsPowerShell\v1.0\powershell.exe");
                string psArgs = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File " + Quote(script)
                    + " " + Quote(target) + " -Subject " + Quote(subject)
                    + " -TimestampUrl " + Quote(timestamp ?? "");
                var psi = new ProcessStartInfo
                {
                    FileName = ps,
                    Arguments = psArgs,
                    UseShellExecute = false,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    CreateNoWindow = true
                };
                using (var proc = Process.Start(psi))
                {
                    string stdout = proc.StandardOutput.ReadToEnd();
                    string stderr = proc.StandardError.ReadToEnd();
                    proc.WaitForExit();
                    if (!string.IsNullOrEmpty(stdout)) Console.WriteLine(stdout.Trim());
                    if (proc.ExitCode != 0 && !string.IsNullOrEmpty(stderr)) Console.Error.WriteLine(stderr.Trim());
                    return proc.ExitCode;
                }
            }
            Console.Error.WriteLine("signtool-shim: unsupported command: " + string.Join(" ", args));
            return 1;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine("signtool-shim: " + ex.Message);
            return 1;
        }
    }
}
