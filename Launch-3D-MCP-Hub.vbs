Option Explicit
' Cans 3D MCP Hub launcher (portable: uses this script's own folder, no hardcoded user paths)
Dim fso, sh, here, exePath, appPath, pyw, cand, candidates, i
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
here = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = here

' 1) Prefer a packaged build if present next to this script or in a subfolder.
exePath = ""
candidates = Array( _
  fso.BuildPath(here, "Cans-3D-MCP-Hub.exe"), _
  fso.BuildPath(here, "Cans-3D-MCP-Hub\Cans-3D-MCP-Hub.exe"), _
  fso.BuildPath(here, "dist\Cans-3D-MCP-Hub\Cans-3D-MCP-Hub.exe") _
)
For i = 0 To UBound(candidates)
  If exePath = "" And fso.FileExists(candidates(i)) Then exePath = candidates(i)
Next
If exePath <> "" Then
  sh.Run """" & exePath & """", 1, False
  WScript.Quit 0
End If

' 2) Otherwise run app.py with pythonw.exe / pyw.exe found on this PC.
appPath = fso.BuildPath(here, "app.py")
If Not fso.FileExists(appPath) Then
  MsgBox "app.py not found in " & here, 16, "3D MCP Hub"
  WScript.Quit 1
End If

pyw = FindPythonW()
If pyw = "" Then
  MsgBox "Python (pythonw.exe / pyw.exe) was not found. Install Python 3 or use the packaged Cans-3D-MCP-Hub.exe.", 16, "3D MCP Hub"
  WScript.Quit 1
End If
sh.Run """" & pyw & """ """ & appPath & """", 0, False

Function FindPythonW()
  Dim list, c, localApp, pf, found
  localApp = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%")
  pf = sh.ExpandEnvironmentStrings("%ProgramFiles%")
  list = Array()
  ' py launcher (Windows launcher)
  found = WhichOnPath("pyw.exe")
  If found <> "" Then FindPythonW = found : Exit Function
  found = WhichOnPath("pythonw.exe")
  If found <> "" Then FindPythonW = found : Exit Function
  ' Common per-user and machine installs
  Dim vers, v
  vers = Array("314", "313", "312", "311", "310", "39", "38")
  For Each v In vers
    c = localApp & "\Programs\Python\Python" & v & "\pythonw.exe"
    If fso.FileExists(c) Then FindPythonW = c : Exit Function
    c = pf & "\Python" & v & "\pythonw.exe"
    If fso.FileExists(c) Then FindPythonW = c : Exit Function
    c = "C:\Python" & v & "\pythonw.exe"
    If fso.FileExists(c) Then FindPythonW = c : Exit Function
  Next
  FindPythonW = ""
End Function

Function WhichOnPath(name)
  Dim out
  On Error Resume Next
  out = sh.Exec("where.exe " & name).StdOut.ReadAll()
  On Error GoTo 0
  Dim lines, ln
  lines = Split(Replace(out, vbCr, ""), vbLf)
  For Each ln In lines
    ln = Trim(ln)
    If ln <> "" And fso.FileExists(ln) Then
      ' Skip the Microsoft Store alias stub if it is not a real interpreter
      If InStr(LCase(ln), "\windowsapps\") = 0 Then WhichOnPath = ln : Exit Function
    End If
  Next
  WhichOnPath = ""
End Function
