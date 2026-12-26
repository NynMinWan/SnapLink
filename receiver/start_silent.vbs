Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
cmd = "pythonw.exe """ & dir & "\receiver.py"" --show"
shell.Run cmd, 0, False
