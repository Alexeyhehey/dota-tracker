// DotaImprove-Setup.exe: маленький загрузчик вместо DotaImprove-Setup.cmd. Логика установки — та же
// PowerShell-часть tools/setup.cmd (после #PS#) с вшитыми версией, адресом ZIP и SHA-256; tools/build_beta.py
// кладёт её ресурсом "setup.ps1" и собирает этот файл csc.exe из .NET Framework 4.x (есть в любой Windows 10/11).
// Только C# 5: другого компилятора на чистой Windows нет.
using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;

static class Setup
{
    const string Resource = "setup.ps1";
    // Скрипт идёт через переменную окружения, как в setup.cmd: командная строка короче, чем скрипт.
    // Переменную убираем сразу, чтобы её не унаследовало запущенное приложение.
    const string Command = "$s=$env:DOTAIMPROVE_SCRIPT; Remove-Item Env:DOTAIMPROVE_SCRIPT; iex $s";

    static int Main()
    {
        int code;
        try
        {
            code = Run();
        }
        catch (Exception e)
        {
            Console.WriteLine(Russian() ? "Не получилось запустить установку DotaImprove." : "Could not start the DotaImprove setup.");
            Console.WriteLine(e.Message);
            code = 1;
        }
        if (code != 0 && !Console.IsInputRedirected)
        {
            // Как pause в setup.cmd: окно не закрывается, пока игрок не прочитал ошибку.
            Console.WriteLine();
            Console.WriteLine(Russian() ? "Нажмите любую клавишу, чтобы закрыть окно." : "Press any key to close this window.");
            Console.ReadKey(true);
        }
        return code;
    }

    static int Run()
    {
        string script;
        using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(Resource))
        using (StreamReader reader = new StreamReader(stream, new UTF8Encoding(false)))
        {
            script = reader.ReadToEnd();
        }
        // Полный путь: имя без пути Windows ищет и в папке установщика («Загрузки»), где мог лежать подложенный файл.
        string windows = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
        string powershell = Path.Combine(windows, @"System32\WindowsPowerShell\v1.0\powershell.exe");
        ProcessStartInfo start = new ProcessStartInfo(powershell, "-NoProfile -ExecutionPolicy Bypass -Command \"" + Command + "\"");
        start.UseShellExecute = false;
        start.EnvironmentVariables["DOTAIMPROVE_SCRIPT"] = script;
        // Терминал PowerShell 7 или Codex оставляет свои модули в PSModulePath и прячет Get-FileHash.
        start.EnvironmentVariables.Remove("PSModulePath");
        using (Process process = Process.Start(start))
        {
            process.WaitForExit();
            return process.ExitCode;
        }
    }

    static bool Russian()
    {
        // Как в установщике: DOTAIMPROVE_LANG для проверок, иначе язык интерфейса Windows (ru/uk/be/kk -> ru).
        string lang = Environment.GetEnvironmentVariable("DOTAIMPROVE_LANG");
        if (lang == "ru" || lang == "en")
        {
            return lang == "ru";
        }
        string name = CultureInfo.CurrentUICulture.TwoLetterISOLanguageName;
        return name == "ru" || name == "uk" || name == "be" || name == "kk";
    }
}
