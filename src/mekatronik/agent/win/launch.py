"""Launch commands on Windows, as the Run dialog (Win+R) takes them, never through a shell: the line goes
to CreateProcess as it is (Windows' own quoting rules: "C:\\Program Files\\App\\app.exe" --flag); what
CreateProcess cannot start (a document, a folder, a URL) is opened with its program (ShellExecute,
os.startfile). A console program gets a console of its own."""
import os
import subprocess

NOT_A_PROGRAM = {2, 3, 5, 193}   # not found, path not found, access denied (a folder), not a Win32 program


def command_line(command):
    """The launch command kept in the state file -> the command line to run (ValueError when empty)."""
    line = command.strip()
    if not line:
        raise ValueError("empty command")
    return line


def run(line, popen=subprocess.Popen, startfile=getattr(os, "startfile", None)):
    try:
        popen(line, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
              creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    except OSError as e:
        if getattr(e, "winerror", None) not in NOT_A_PROGRAM or startfile is None:
            raise
        startfile(line.strip('"'))
