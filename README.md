# debug-agent-mcp

An agentic code debugging tool built with Python, Claude (Anthropic), and MCP (Model Context Protocol). Feed it a buggy source file and an error log, Claude autonomously traces the root cause through a multi-turn tool-calling loop, applies a fix, and validates it passes syntax and compile checks before finishing.

---

## How it works

Claude runs an agentic reasoning loop, calling tools one by one until the bug is fully resolved:

```
parse_log → read_code → run_linter → suggest_fix → validate_fix
     ↑                                                    |
     └──────────── retry if validation fails ─────────────┘
```

At each step, Claude decides which tool to call next based on what it has learned so far. If the fix fails validation, Claude reasons about why and tries again, without any manual intervention. This is what makes it an agent rather than a single prompt call.

---

## Tech stack

| Layer | Technology | Version |
|---|---|---|
| Language | Python | 3.13 |
| AI model | Claude Sonnet (Anthropic) | claude-sonnet-4-20250514 |
| AI SDK | Anthropic Python SDK | ≥ 0.49.0 |
| Agent protocol | MCP (Model Context Protocol) | ≥ 1.0.0 |
| Linter | pyflakes | ≥ 3.0.0 |
| IDE | VS Code | 1.112.0 |
| Version control | Git + GitHub | 2.51.0 |

---

## Project structure

```
debug-agent-mcp/
│
├── server.py           # MCP server - defines the 5 tools Claude can call
├── agent.py            # Agentic loop - drives Claude through tool calls until bug is fixed
├── requirements.txt    # Python dependencies
│
├── examples/
│   ├── buggy_app.py    # Sample Python file with an intentional ZeroDivisionError
│   └── error.log       # The error log produced by running buggy_app.py
│
└── README.md
```

### `server.py` - The toolbox

Defines 5 MCP tools that Claude can call during the debugging session:

| Tool | What it does |
|---|---|
| `parse_log` | Reads the raw error log and extracts error type, message, file path, line number, and full stack trace. Supports both Python and Java stack trace formats. |
| `read_code` | Opens the source file and returns a numbered code window around the error line, plus a full syntax check using Python's `ast` module. |
| `run_linter` | Runs `pyflakes` on the file to surface additional issues beyond the immediate error (unused imports, undefined variables, etc.). |
| `suggest_fix` | Takes Claude's corrected version of the file and writes it to disk. Saves a `.bak` backup of the original before making any changes. |
| `validate_fix` | After the fix is written, checks that the file passes syntax and compile validation. Returns `valid: true/false` so Claude knows whether to retry. |

### `agent.py` - The brain

Manages the full conversation with Claude. Sends the initial code + log, then loops:
- If Claude's `stop_reason` is `tool_use` → execute the tool, append result to conversation history, loop again
- If Claude's `stop_reason` is `end_turn` → Claude is done, print the final explanation and exit

The conversation history is passed in full on every API call because the Anthropic API is stateless, Claude has no memory between calls unless you provide it.

---

## Setup

### Prerequisites

- Python 3.10+
- An Anthropic API key - get one at https://console.anthropic.com

### Installation

```bash
# Clone the repo
git clone https://github.com/riteekapurnekar/debug-agent-mcp.git
cd debug-agent-mcp

# Create and activate virtual environment
python -m venv venv

# Windows
venv\Scripts\activate

# Mac/Linux
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

### Set your API key

Windows (PowerShell):
```powershell
$env:ANTHROPIC_API_KEY="sk-ant-your-key-here"
```

Mac/Linux:
```bash
export ANTHROPIC_API_KEY="sk-ant-your-key-here"
```

---

## Running the agent

### Dry run (see the fix without writing to disk)

```bash
python agent.py --code examples/buggy_app.py --log examples/error.log --dry-run
```

### Apply the fix for real

```bash
python agent.py --code examples/buggy_app.py --log examples/error.log
```

The original file is automatically backed up as `<filename>.bak` before any changes are made.

### Use your own files

```bash
python agent.py --code path/to/your/file.py --log path/to/your/error.log
```

---

## Example output

```
============================================================
  Debug Agent starting
  Code : examples/buggy_app.py
  Log  : examples/error.log
============================================================

--- Agent iteration 1 ---
  Claude: I'll help you debug this. Let me start by parsing the error log.
  [tool] parse_log(...)
    => ZeroDivisionError: division by zero at line 8

--- Agent iteration 2 ---
  Claude: Now let me read the code around the error line.
  [tool] read_code({"file_path": "examples/buggy_app.py", "line_number": 8})

--- Agent iteration 3 ---
  Claude: Let me also run the linter to check for additional issues.
  [tool] run_linter({"file_path": "examples/buggy_app.py"})

--- Agent iteration 4 ---
  Claude: The issue is a missing empty list check. Applying fix.
  [tool] suggest_fix(...)
    => fix_applied — 2 lines changed

--- Agent iteration 5 ---
  Claude: Validating the fix now.
  [tool] validate_fix({"file_path": "examples/buggy_app.py"})
    => PASS: File passes syntax and compile checks

--- Agent iteration 6 ---
  Agent finished.
  Root cause: calculate_average() divided by len(numbers) without checking
  for an empty list. Added a guard clause returning 0 for empty input.
============================================================
```

---

## What makes this an agent (not just a prompt)

Most Claude integrations send one prompt and get one response. This project implements a true agentic loop:

1. Claude receives the problem and decides which tool to call first
2. The tool runs and the result is fed back into the conversation
3. Claude uses that result to decide what to do next
4. This continues across multiple iterations until Claude is confident the bug is fixed
5. If `validate_fix` returns `valid: false`, Claude re-reasons and retries with a different fix

The agent is stateless at the API level but stateful through conversation history, every tool result accumulates in the message history so Claude has full context at each step.

---

## Supported error types

- Python: `ZeroDivisionError`, `TypeError`, `KeyError`, `AttributeError`, `ImportError`, `SyntaxError`, and any other exception
- Java: standard stack trace format (`at com.example.Class.method(File.java:line)`)

---

## Author

Riteeka Purnekar
- GitHub: https://github.com/riteekapurnekar
- LinkedIn: https://www.linkedin.com/in/riteeka-purnekar/
- Email: riteeka.ap@gmail.com