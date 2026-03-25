# ============================================================
# server.py — The MCP Server
# ============================================================
# MCP = Model Context Protocol. It's a standard way to give
# Claude a set of "tools" it can call, like functions.
# Think of this file as a toolbox. Each tool does one job.
# Claude decides which tool to use and when.
# ============================================================

# --- Imports ---
# These are libraries we installed via pip.

import subprocess   # lets us run terminal commands from Python (e.g. run the linter)
import sys          # gives us access to the current Python interpreter path
import re           # "regular expressions" — used to search/match text patterns
import ast          # Python's built-in tool to check if Python code is valid syntax
from pathlib import Path        # modern way to work with file paths in Python
from mcp.server.fastmcp import FastMCP  # the MCP library — lets us build the server easily


# --- Create the MCP server ---
# FastMCP is like Flask but for MCP servers.
# We give it a name: "debug-agent"
mcp = FastMCP("debug-agent")


# ============================================================
# TOOL 1: parse_log
# ============================================================
# This tool reads a raw error log (just a string of text)
# and pulls out the useful parts: what error happened,
# in which file, on which line.
# ============================================================

@mcp.tool()   # This decorator registers the function as an MCP tool Claude can call
def parse_log(log_text: str) -> dict:
    """
    Parse an error log and extract structured error information.
    Returns error type, message, line number, file, and full stack trace.
    """
    # We'll build up a dictionary with everything we find.
    # Start with None for everything — we'll fill in what we can find.
    result = {
        "error_type": None,       # e.g. "ZeroDivisionError"
        "error_message": None,    # e.g. "division by zero"
        "file": None,             # e.g. "examples/buggy_app.py"
        "line_number": None,      # e.g. 8
        "stack_trace": [],        # list of all the frames in the traceback
        "raw_log": log_text       # keep the original log too
    }

    # Split the log into individual lines so we can scan them one by one
    lines = log_text.strip().splitlines()

    # --- Find Python stack trace frames ---
    # Python errors look like:  File "app.py", line 42, in some_function
    # This pattern captures: filename, line number, function name
    frame_pattern = re.compile(r'File "(.+?)", line (\d+)(?:, in (.+))?')

    for line in lines:
        m = frame_pattern.search(line)  # search this line for the pattern
        if m:
            # m.group(1) = first captured group = filename
            # m.group(2) = second captured group = line number
            # m.group(3) = third captured group = function name (optional)
            result["stack_trace"].append({
                "file": m.group(1),
                "line": int(m.group(2)),          # convert string "42" to integer 42
                "function": m.group(3) or "<module>"  # if no function name, use "<module>"
            })
            # The last frame found is usually the actual error location
            result["file"] = m.group(1)
            result["line_number"] = int(m.group(2))

    # --- Find Java stack trace frames ---
    # Java errors look like:  at com.example.Foo.bar(Foo.java:42)
    java_pattern = re.compile(r'at (.+)\((.+?)\.java:(\d+)\)')

    for line in lines:
        m = java_pattern.search(line)
        if m:
            result["stack_trace"].append({
                "file": m.group(2) + ".java",
                "line": int(m.group(3)),
                "function": m.group(1)
            })
            result["file"] = m.group(2) + ".java"
            result["line_number"] = int(m.group(3))

    # --- Find the error type and message ---
    # This pattern matches lines like:
    #   ZeroDivisionError: division by zero
    #   TypeError: unsupported operand type
    error_pattern = re.compile(r'^([A-Za-z]+(?:Error|Exception|Warning|fault)[A-Za-z]*):?\s*(.*)')

    # We scan lines in reverse because the error type is usually at the end of the log
    for line in reversed(lines):
        m = error_pattern.match(line.strip())
        if m:
            result["error_type"] = m.group(1)      # "ZeroDivisionError"
            result["error_message"] = m.group(2).strip()  # "division by zero"
            break  # stop as soon as we find one

    # If we still didn't find an error type, just grab the last non-empty line
    if not result["error_type"]:
        for line in reversed(lines):
            if line.strip():
                result["error_message"] = line.strip()
                break

    return result  # send the structured info back to Claude


# ============================================================
# TOOL 2: read_code
# ============================================================
# Claude now knows WHERE the error is (file + line number).
# This tool opens the file and returns the code around that line
# so Claude can actually see what went wrong.
# ============================================================

@mcp.tool()
def read_code(file_path: str, line_number: int, context_lines: int = 10) -> dict:
    """
    Read a window of code around the error line.
    Returns the code snippet with line numbers and basic syntax check.
    """
    # Turn the string path into a Path object (easier to work with)
    path = Path(file_path)

    # Check the file actually exists before trying to open it
    if not path.exists():
        return {"error": f"File not found: {file_path}", "code": None}

    # Read all lines of the file into a list
    # e.g. ["line1\n", "line2\n", ...]
    lines = path.read_text(encoding="utf-8").splitlines()
    total_lines = len(lines)

    # Calculate which lines to show (a window around the error line)
    # max(0, ...) makes sure we don't go below line 1
    # min(total_lines, ...) makes sure we don't go past the end
    start = max(0, line_number - context_lines - 1)
    end = min(total_lines, line_number + context_lines)
    snippet = lines[start:end]

    # Add line numbers to each line, and mark the error line with ">>>"
    numbered = []
    for i, src_line in enumerate(snippet, start=start + 1):
        marker = ">>>" if i == line_number else "   "
        numbered.append(f"{marker} {i:4d} | {src_line}")
        # Example output:
        #    7 | def calculate_average(numbers):
        # >>>  8 |     return total / len(numbers)   <-- error here

    # --- Quick syntax check for Python files ---
    syntax_issues = []
    if path.suffix == ".py":   # only check .py files
        try:
            ast.parse(path.read_text(encoding="utf-8"))
            # ast.parse() reads the whole file and checks if the syntax is valid Python
            # If it's fine, nothing happens. If broken, it raises SyntaxError.
        except SyntaxError as e:
            syntax_issues.append(f"SyntaxError at line {e.lineno}: {e.msg}")

    # Return everything Claude might need
    return {
        "file": file_path,
        "error_line": line_number,
        "total_lines": total_lines,
        "snippet": "\n".join(numbered),       # the formatted code window
        "raw_lines": snippet,                  # raw lines without formatting
        "start_line": start + 1,
        "syntax_issues": syntax_issues,
        "full_code": path.read_text(encoding="utf-8")   # the entire file (Claude will need this to write the fix)
    }


# ============================================================
# TOOL 3: run_linter
# ============================================================
# A linter scans code for common mistakes even before running it.
# We use pyflakes — it catches things like unused imports,
# undefined variables, etc.
# This gives Claude extra context beyond just the one error.
# ============================================================

@mcp.tool()
def run_linter(file_path: str) -> dict:
    """
    Run a linter on the file to surface additional issues beyond the immediate error.
    Uses pyflakes for Python files.
    """
    path = Path(file_path)
    if not path.exists():
        return {"error": f"File not found: {file_path}"}

    if path.suffix == ".py":
        try:
            # subprocess.run() executes a terminal command from Python
            # sys.executable = the path to the current Python (e.g. venv/Scripts/python.exe)
            # We're running:  python -m pyflakes examples/buggy_app.py
            result = subprocess.run(
                [sys.executable, "-m", "pyflakes", file_path],
                capture_output=True,   # capture what the command prints
                text=True,             # return output as string (not bytes)
                timeout=10             # give up after 10 seconds
            )
            # stdout = normal output, stderr = error output
            issues = result.stdout.strip() or result.stderr.strip()
            return {
                "tool": "pyflakes",
                "file": file_path,
                "issues": issues if issues else "No issues found",
                "return_code": result.returncode   # 0 = success, 1 = issues found
            }
        except FileNotFoundError:
            return {"tool": "pyflakes", "error": "pyflakes not installed — run: pip install pyflakes"}
        except subprocess.TimeoutExpired:
            return {"tool": "pyflakes", "error": "Linter timed out"}

    return {"tool": "none", "message": f"No linter configured for {path.suffix} files"}


# ============================================================
# TOOL 4: suggest_fix
# ============================================================
# Claude has now read the error, read the code, and reasoned
# about the fix. This tool takes Claude's corrected version
# of the file and writes it to disk.
# Before overwriting, it saves a backup (.bak file).
# ============================================================

@mcp.tool()
def suggest_fix(
    file_path: str,
    error_type: str,
    error_message: str,
    error_line: int,
    fixed_code: str       # Claude provides the ENTIRE corrected file as a string
) -> dict:
    """
    Write the suggested fix back to the file (creates a patched copy).
    Saves original as <file>.bak and writes the fixed version.
    Returns a summary of what lines changed.
    """
    path = Path(file_path)
    if not path.exists():
        return {"error": f"File not found: {file_path}"}

    # Read the original file content
    original = path.read_text(encoding="utf-8")

    # Create backup path: buggy_app.py → buggy_app.py.bak
    backup_path = path.with_suffix(path.suffix + ".bak")
    backup_path.write_text(original, encoding="utf-8")   # save backup

    # Write Claude's fixed version
    path.write_text(fixed_code, encoding="utf-8")

    # --- Calculate what changed ---
    original_lines = original.splitlines()
    fixed_lines = fixed_code.splitlines()

    changes = []
    # Compare line by line
    for i, (orig, fixed) in enumerate(zip(original_lines, fixed_lines), start=1):
        if orig != fixed:
            changes.append({
                "line": i,
                "before": orig,
                "after": fixed
            })

    # Handle lines that were added (fixed file is longer)
    if len(fixed_lines) > len(original_lines):
        for i, line in enumerate(fixed_lines[len(original_lines):], start=len(original_lines)+1):
            changes.append({"line": i, "before": None, "after": line})

    # Handle lines that were removed (fixed file is shorter)
    elif len(fixed_lines) < len(original_lines):
        for i, line in enumerate(original_lines[len(fixed_lines):], start=len(fixed_lines)+1):
            changes.append({"line": i, "before": line, "after": None})

    return {
        "status": "fix_applied",
        "file": file_path,
        "backup": str(backup_path),
        "error_fixed": f"{error_type}: {error_message}",
        "changes": changes,
        "total_lines_changed": len(changes),
        "message": f"Fix applied. Original saved to {backup_path}"
    }


# ============================================================
# TOOL 5: validate_fix
# ============================================================
# After writing the fix, Claude calls this to check:
# "Did I actually fix it, or did I break something else?"
# If it fails, Claude loops back and tries again — that's
# what makes this an *agent* not just a single prompt.
# ============================================================

@mcp.tool()
def validate_fix(file_path: str) -> dict:
    """
    After a fix is applied, validate the file runs without import/syntax errors.
    """
    path = Path(file_path)
    if not path.exists():
        return {"error": f"File not found: {file_path}"}

    if path.suffix == ".py":
        # Step 1: Check syntax using ast.parse (same as Tool 2)
        try:
            ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as e:
            # If syntax is broken, report it — Claude will try a different fix
            return {
                "valid": False,
                "stage": "syntax_check",
                "error": f"SyntaxError at line {e.lineno}: {e.msg}"
            }

        # Step 2: Try to compile it (catches deeper issues like bad imports)
        result = subprocess.run(
            [sys.executable, "-c",
             f"import ast, py_compile; py_compile.compile('{file_path}', doraise=True)"],
            capture_output=True,
            text=True,
            timeout=10
        )
        if result.returncode != 0:
            return {
                "valid": False,
                "stage": "compile_check",
                "error": result.stderr.strip()
            }

        # All good!
        return {
            "valid": True,
            "file": file_path,
            "message": "File passes syntax and compile checks"
        }

    return {"valid": None, "message": f"Validation not implemented for {path.suffix} files"}


# ============================================================
# Start the server
# ============================================================
# When you run `python server.py`, this starts the MCP server.
# Claude Desktop (or any MCP client) can then connect to it
# and call the tools above.
# ============================================================

if __name__ == "__main__":
    mcp.run()