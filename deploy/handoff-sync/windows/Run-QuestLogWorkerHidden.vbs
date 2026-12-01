Option Explicit
If WScript.Arguments.Count <> 3 Then WScript.Quit 64
Dim python, script, team, shell, result
python = WScript.Arguments(0)
script = WScript.Arguments(1)
team = WScript.Arguments(2)
If team <> "desktop" And team <> "addon" Then WScript.Quit 64
If InStr(python, Chr(34)) > 0 Or InStr(script, Chr(34)) > 0 Then WScript.Quit 64
Set shell = CreateObject("WScript.Shell")
result = shell.Run(Chr(34) & python & Chr(34) & " -B " & Chr(34) & script & Chr(34) & " --pump " & team, 0, True)
WScript.Quit result
