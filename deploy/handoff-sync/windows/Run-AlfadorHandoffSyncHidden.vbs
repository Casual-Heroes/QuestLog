Option Explicit

If WScript.Arguments.Count <> 3 Then
    WScript.Quit 64
End If

Dim shell, command, exitCode
Set shell = CreateObject("WScript.Shell")

command = "powershell.exe -NoLogo -NoProfile -NonInteractive -WindowStyle Hidden" _
    & " -ExecutionPolicy Bypass -File " & QuoteArgument(WScript.Arguments(0)) _
    & " -Mode Both -Root " & QuoteArgument(WScript.Arguments(1)) _
    & " -SshConfig " & QuoteArgument(WScript.Arguments(2))

exitCode = shell.Run(command, 0, True)
WScript.Quit exitCode

Function QuoteArgument(ByVal value)
    QuoteArgument = Chr(34) & Replace(value, Chr(34), Chr(34) & Chr(34)) & Chr(34)
End Function
