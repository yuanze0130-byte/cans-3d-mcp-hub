Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Users\YUANZE\Documents\3D-MCP-Hub"
WshShell.Run """C:\Users\YUANZE\AppData\Local\Programs\Python\Python310\pythonw.exe"" ""C:\Users\YUANZE\Documents\3D-MCP-Hub\app.py""", 0, False
