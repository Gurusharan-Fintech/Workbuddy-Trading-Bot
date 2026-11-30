' No-console launcher for the read-only live P&L service.
' Starts the service only when nothing is listening on 127.0.0.1:8765.
Option Explicit

Dim objShell, objNet, objFSO, strRoot, strPython, strScript, strCommand, objExec
Set objShell = CreateObject("WScript.Shell")
Set objNet = CreateObject("WScript.Network")
Set objFSO = CreateObject("Scripting.FileSystemObject")

strRoot = objShell.CurrentDirectory
If Not objFSO.FileExists(strRoot & "\.venv\Scripts\pythonw.exe") Then
    strRoot = Replace(WScript.ScriptFullName, "src\run_live_pnl.vbs", "")
    strRoot = Left(strRoot, Len(strRoot) - 1)
End If

strPython = strRoot & "\.venv\Scripts\pythonw.exe"
strScript = strRoot & "\src\live_pnl_server.py"
strCommand = """" & strPython & """ """ & strScript & """"

Set objExec = objShell.Exec("netstat -ano")
Do While Not objExec.StdOut.AtEndOfStream
    If InStr(objExec.StdOut.ReadLine(), "127.0.0.1:8765") > 0 Then
        WScript.Quit 0
    End If
Loop

objShell.CurrentDirectory = strRoot
objShell.Run strCommand, 0, False
