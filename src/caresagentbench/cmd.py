def run_cmd(cmd: list[str], exe: bool):
    exe_line = " ".join(cmd)
    if exe:
        import os
        import sys

        print("+", exe_line, file=sys.stderr)
        os.system(exe_line)
    else:
        from rich.console import Console
        from rich.syntax import Syntax

        Console().print(Syntax(exe_line, "bash", word_wrap=True))
