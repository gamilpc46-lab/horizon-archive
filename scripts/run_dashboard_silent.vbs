Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "K:\all project\horizon"
WshShell.Run "python -u scripts\serve_dashboard.py", 0, False
