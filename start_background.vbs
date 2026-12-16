Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = scriptDir
' Konsol penceresi acmadan dogrudan sistem tepsisinde (arka planda) baslatir
shell.Run "pythonw.exe main.py --no-browser", 0, False
