# ============================================================
# agent.py — The Agentic Loop
# ============================================================
# This file is the "brain" that runs the debugging session.
# It sends your code + error log to Claude, and then loops:
#
#   Claude thinks → calls a tool → gets result → thinks again
#   → calls another tool → gets result → thinks again → done
#
# This loop is what makes it an "agent" — Claude is making
# decisions about what to do next, not just answering once.
# ============================================================

import argparse    # lets us accept arguments from the terminal (--code, --log)
import json        # for converting Python dicts to/from JSON strings
import sys         # for sys.exit() — stopping the script if something's wrong
from pathlib import Path   # for working with file paths
import anthropic   # the official Anthropic Python SDK

# Import the 5 tool functions directly from server.py
# so this file can actually execute them locally
from server import parse_log, read_code, run_linter, suggest_fix, validate_fix


# --- Set up the Anthropic client ---
# This reads your ANTHROPIC_API_KEY from the environment automatically
client = anthropic.Anthropic()

# Which Claude model to use
MODEL = "claude-sonnet-4-20250514"


# ============================================================
# TOOLS DEFINITION
# ============================================================
# This is a list that tells Claude what tools exist and how
# to call them. It's like a menu of capabilities.
# Claude reads the "description" to decide when to use each tool.
# Claude reads "input_schema" to know what arguments to pass.
# ============================================================

TOOLS = [
    {
        "name": "parse_log",
        "description": "Parse an error log and extract structured error info: error type, message, file, line number, stack trace.",
        "input_schema": {
            "type": "object",
            "properties": {
                "log_text": {
                    "type": "string",
                    "description": "The raw error log text"
                }
            },
            "required": ["log_text"]   # Claude MUST provide this argument
        }
    },
    {
        "name": "read_code",
        "description": "Read a window of code around the error line with line numbers. Also returns full file content and syntax issues.",
        "input_schema": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Path to the source file"
                },
                "line_number": {
                    "type": "integer",
                    "description": "The error line number"
                },
                "context_lines": {
                    "type": "integer",
                    "description": "Lines of context above and below (default 10)"
                }
            },
            "required": ["file_path", "line_number"]
        }
    },
    {
        "name": "run_linter",
        "description": "Run a linter (pyflakes for Python) on the file to find additional issues.",
        "input_schema": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Path to the source file"
                }
            },
            "required": ["file_path"]
        }
    },
    {
        "name": "suggest_fix",
        "description": "Apply a code fix to the file. Saves a .bak backup first. Provide the COMPLETE fixed file content.",
        "input_schema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "error_type": {"type": "string", "description": "e.g. ZeroDivisionError"},
                "error_message": {"type": "string"},
                "error_line": {"type": "integer"},
                "fixed_code": {
                    "type": "string",
                    "description": "The COMPLETE corrected file content (not just the changed lines)"
                }
            },
            "required": ["file_path", "error_type", "error_message", "error_line", "fixed_code"]
        }
    },
    {
        "name": "validate_fix",
        "description": "After applying a fix, validate the file passes syntax and compile checks.",
        "input_schema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"}
            },
            "required": ["file_path"]
        }
    }
]


# ============================================================
# SYSTEM PROMPT
# ============================================================
# This is the instruction we give Claude at the start.
# It tells Claude its role and how to behave.
# Think of it like a job description given to a new employee.
# ============================================================

SYSTEM_PROMPT = """You are an expert code debugging agent. Your job is to:
1. Parse the error log to understand what went wrong and where
2. Read the relevant code to understand the root cause
3. Optionally run the linter to catch additional issues
4. Apply a fix using suggest_fix — provide the COMPLETE corrected file content
5. Validate the fix passes checks

Be methodical. Always read the code before suggesting a fix.
After applying a fix, always validate it. If validation fails, reason about why and try again.
When the fix is validated successfully, explain clearly:
- What the root cause was
- What you changed and why
- Any other issues you noticed"""


# ============================================================
# run_tool()
# ============================================================
# When Claude decides to use a tool, it sends us the tool name
# and the arguments. This function looks up the right Python
# function, runs it, and returns the result as JSON.
# ============================================================

def run_tool(tool_name: str, tool_input: dict, dry_run: bool = False) -> str:
    # Print what Claude is doing so you can follow along
    print(f"\n  [tool] {tool_name}({json.dumps({k: str(v)[:80] for k, v in tool_input.items()})})")
    # The [:80] just truncates long values in the print so your terminal doesn't flood

    # In dry-run mode, we skip actually writing files
    if dry_run and tool_name == "suggest_fix":
        print("  [dry-run] Skipping file write")
        return json.dumps({
            "status": "dry_run",
            "message": "Fix not applied (dry-run mode)",
            "fixed_code_preview": tool_input.get("fixed_code", "")[:200] + "..."
        })

    # Map tool names (strings) to actual Python functions
    tool_map = {
        "parse_log":    parse_log,
        "read_code":    read_code,
        "run_linter":   run_linter,
        "suggest_fix":  suggest_fix,
        "validate_fix": validate_fix,
    }

    fn = tool_map.get(tool_name)
    if not fn:
        return json.dumps({"error": f"Unknown tool: {tool_name}"})

    try:
        # Call the function with the arguments Claude provided
        # **tool_input unpacks the dict as keyword arguments
        # e.g. if tool_input = {"file_path": "app.py", "line_number": 8}
        # this becomes: read_code(file_path="app.py", line_number=8)
        result = fn(**tool_input)
        return json.dumps(result)   # convert result dict to JSON string
    except Exception as e:
        return json.dumps({"error": str(e)})


# ============================================================
# run_agent()
# ============================================================
# This is the main function. It:
# 1. Reads your code file and error log
# 2. Sends them to Claude with the system prompt + tools
# 3. Loops: if Claude calls a tool → run it → send result back
# 4. Stops when Claude says it's done (stop_reason == "end_turn")
# ============================================================

def run_agent(code_file: str, log_file: str, dry_run: bool = False):
    code_path = Path(code_file)
    log_path = Path(log_file)

    # Make sure both files exist before starting
    if not code_path.exists():
        print(f"Error: code file not found: {code_file}")
        sys.exit(1)
    if not log_path.exists():
        print(f"Error: log file not found: {log_file}")
        sys.exit(1)

    log_text = log_path.read_text(encoding="utf-8")

    print(f"\n{'='*60}")
    print(f"  Debug Agent starting")
    print(f"  Code : {code_file}")
    print(f"  Log  : {log_file}")
    if dry_run:
        print(f"  Mode : DRY RUN (no files will be modified)")
    print(f"{'='*60}\n")

    # This is the first message we send to Claude.
    # We include the file path and the full error log.
    initial_message = f"""Please debug this code file.

Code file: {code_file}

Error log:
```
{log_text}
```

Start by parsing the log, then read the relevant code, then fix it."""

    # messages = the conversation history.
    # Claude needs the full history every time we call the API
    # because the API is stateless — it doesn't remember previous calls.
    messages = [{"role": "user", "content": initial_message}]

    max_iterations = 10   # safety limit — don't loop forever
    iteration = 0

    # ---- THE AGENTIC LOOP ----
    while iteration < max_iterations:
        iteration += 1
        print(f"\n--- Agent iteration {iteration} ---")

        # Send the conversation to Claude
        # Claude sees: system prompt + all previous messages + available tools
        response = client.messages.create(
            model=MODEL,
            max_tokens=4096,        # max length of Claude's response
            system=SYSTEM_PROMPT,
            tools=TOOLS,            # the tool menu we defined above
            messages=messages
        )

        # Add Claude's response to the conversation history
        # (so the next iteration has full context)
        messages.append({"role": "assistant", "content": response.content})

        # Print any text Claude wrote (its reasoning / explanation)
        for block in response.content:
            if hasattr(block, "text") and block.text:
                print(f"\n  Claude: {block.text[:500]}")
                # [:500] = only print first 500 chars so terminal doesn't flood

        # --- Check why Claude stopped ---

        # "end_turn" means Claude is done — it has no more tool calls to make
        if response.stop_reason == "end_turn":
            print("\n" + "="*60)
            print("  Agent finished.")
            print("="*60)
            # Print Claude's final explanation
            for block in response.content:
                if hasattr(block, "text") and block.text:
                    print(f"\n{block.text}")
            break   # exit the while loop

        # "tool_use" means Claude wants to call one or more tools
        if response.stop_reason == "tool_use":
            tool_results = []

            # Claude might call multiple tools in one response
            for block in response.content:
                if block.type == "tool_use":
                    # Run the tool and get the result
                    result = run_tool(block.name, block.input, dry_run=dry_run)
                    result_data = json.loads(result)

                    # Print a clean human-readable summary
                    if "error" in result_data:
                        print(f"    => ERROR: {result_data['error']}")
                    elif block.name == "parse_log":
                        print(f"    => {result_data.get('error_type')}: {result_data.get('error_message')} at line {result_data.get('line_number')}")
                    elif block.name == "suggest_fix":
                        print(f"    => {result_data.get('status')} — {result_data.get('total_lines_changed', 0)} lines changed")
                    elif block.name == "validate_fix":
                        valid = result_data.get("valid")
                        print(f"    => {'PASS' if valid else 'FAIL'}: {result_data.get('message') or result_data.get('error')}")

                    # Package the result in the format the API expects
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,   # links this result to the tool call
                        "content": result           # the JSON string result
                    })

            # Add tool results to conversation history so Claude can read them
            messages.append({"role": "user", "content": tool_results})
            # Then the while loop continues — Claude gets to respond again

    # If we hit the iteration limit, let the user know
    if iteration >= max_iterations:
        print("\nMax iterations reached. The agent could not fully resolve the issue.")


# ============================================================
# main() — Parse command line arguments
# ============================================================
# When you run:  python agent.py --code examples/buggy_app.py --log examples/error.log
# argparse reads --code and --log and passes them to run_agent()
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="AI Code Debugging Agent")
    parser.add_argument("--code", required=True, help="Path to the buggy source file")
    parser.add_argument("--log",  required=True, help="Path to the error log file")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show the suggested fix without writing to disk")
    args = parser.parse_args()

    run_agent(args.code, args.log, dry_run=args.dry_run)


# This means: only run main() if this file is run directly.
# If another file imports agent.py, main() won't auto-run.
if __name__ == "__main__":
    main()