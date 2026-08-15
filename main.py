import json
import os
import platform
import re
import subprocess
import time
import wave
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlparse

import numpy as np
import pyautogui
import sounddevice as sd
import soundfile as sf



from dotenv import load_dotenv


load_dotenv()
pyautogui.FAILSAFE = True

PROJECT_DIR = Path(__file__).resolve().parent
WORKING_DIR = Path.cwd()
RECORDINGS_DIR = PROJECT_DIR / "recordings"
RECORDINGS_DIR.mkdir(exist_ok=True)
HOME_DIR = Path.home()

VOSK_MODEL_PATH = os.getenv(
    "VOSK_MODEL_PATH",
    str(PROJECT_DIR / "models" / "vosk-model-small-en-us-0.15"),
).strip()
VOICE_OUTPUT_ENABLED = os.getenv("VOICE_OUTPUT_ENABLED", "true").strip().lower() not in {
    "0",
    "false",
    "no",
}
WAKE_WORD = os.getenv("WAKE_WORD", "kallu").strip() or "kallu"
WAKE_WORD_ALIASES = [
    alias.strip().lower()
    for alias in os.getenv("WAKE_WORD_ALIASES", "kalu").split(",")
    if alias.strip()
]
VOICE_RATE = int(os.getenv("VOICE_RATE", "0"))
VOICE_VOLUME = max(0, min(100, int(os.getenv("VOICE_VOLUME", "100"))))
RECORD_SECONDS = int(os.getenv("RECORD_SECONDS", "5"))
SAMPLE_RATE = int(os.getenv("SAMPLE_RATE", "16000"))
MAX_DIRECTORY_ITEMS = int(os.getenv("MAX_DIRECTORY_ITEMS", "80"))
MAX_FILE_CHARS = int(os.getenv("MAX_FILE_CHARS", "12000"))
MAX_TOOL_OUTPUT_CHARS = int(os.getenv("MAX_TOOL_OUTPUT_CHARS", "4000"))
COMMAND_TIMEOUT_SECONDS = int(os.getenv("COMMAND_TIMEOUT_SECONDS", "20"))

SUPPORTED_APPS = {
    "calculator": ["calc.exe"],
    "chrome": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(HOME_DIR / "AppData" / "Local" / "Google" / "Chrome" / "Application" / "chrome.exe"),
    ],
    "cmd": ["cmd.exe"],
    "control panel": ["control.exe"],
    "edge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
    "explorer": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "notepad": ["notepad.exe"],
    "paint": ["mspaint.exe"],
    "powershell": ["powershell.exe"],
    "settings": ["ms-settings:"],
    "task manager": ["taskmgr.exe"],
    "terminal": ["wt.exe", "powershell.exe"],
    "vscode": [
        "code.cmd",
        str(HOME_DIR / "AppData" / "Local" / "Programs" / "Microsoft VS Code" / "Code.exe"),
    ],
}

ALLOWED_KEYS = {
    "alt",
    "backspace",
    "ctrl",
    "delete",
    "down",
    "end",
    "enter",
    "esc",
    "home",
    "left",
    "pagedown",
    "pageup",
    "right",
    "shift",
    "space",
    "tab",
    "up",
    "win",
}
ALLOWED_KEYS.update({chr(code) for code in range(ord("a"), ord("z") + 1)})
ALLOWED_KEYS.update({str(number) for number in range(10)})
ALLOWED_KEYS.update({f"f{number}" for number in range(1, 13)})

KEY_ALIASES = {
    "control": "ctrl",
    "escape": "esc",
    "return": "enter",
    "spacebar": "space",
    "windows": "win",
}

HELP_TEXT = (
    "Try commands like: open notepad, open downloads, list files in desktop, "
    "read README.md, create folder notes in desktop, create file todo.txt in desktop, "
    "write hello to desktop\\todo.txt, append buy milk to desktop\\todo.txt, "
    "search my computer for resume, search web for Python tutorials, take a screenshot, "
    "run dir in desktop, type hello world, press ctrl shift esc, or what time is it."
)

_VOSK_MODEL_CACHE: dict[str, Any] = {}


@dataclass
class PendingAction:
    tool_name: str
    arguments: dict[str, Any]
    prompt: str


@dataclass
class AssistantSession:
    pending_action: PendingAction | None = None


def wake_words() -> list[str]:
    values = [WAKE_WORD.lower(), *WAKE_WORD_ALIASES]
    unique: list[str] = []
    for value in values:
        if value and value not in unique:
            unique.append(value)
    return unique


def special_folders() -> dict[str, Path]:
    return {
        "desktop": HOME_DIR / "Desktop",
        "documents": HOME_DIR / "Documents",
        "document": HOME_DIR / "Documents",
        "downloads": HOME_DIR / "Downloads",
        "music": HOME_DIR / "Music",
        "pictures": HOME_DIR / "Pictures",
        "videos": HOME_DIR / "Videos",
        "home": HOME_DIR,
        "home folder": HOME_DIR,
        "project": WORKING_DIR,
        "this project": WORKING_DIR,
        "current folder": WORKING_DIR,
        "current directory": WORKING_DIR,
    }


def strip_quotes(text: str) -> str:
    cleaned = text.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {'"', "'"}:
        return cleaned[1:-1].strip()
    return cleaned


def clean_reference_phrase(text: str) -> str:
    cleaned = strip_quotes(text.strip())
    for prefix in ("my ", "the ", "a ", "an "):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix) :].strip()
            break

    for suffix in (" folder", " directory"):
        if cleaned.lower().endswith(suffix):
            cleaned = cleaned[: -len(suffix)].strip()
            break

    return cleaned


def resolve_user_path(raw_path: str | None, default: Path | None = None) -> Path:
    candidate = clean_reference_phrase(raw_path or "")
    if not candidate:
        return (default or WORKING_DIR).resolve(strict=False)

    lowered = candidate.lower().strip(".")
    for key, base_path in sorted(special_folders().items(), key=lambda item: len(item[0]), reverse=True):
        if lowered == key:
            return base_path.resolve(strict=False)
        if lowered.startswith(f"{key} "):
            remainder = candidate[len(key) :].strip()
            return (base_path / remainder).resolve(strict=False)
        if lowered.startswith(f"{key}\\") or lowered.startswith(f"{key}/"):
            remainder = candidate[len(key) :].lstrip("\\/")
            return (base_path / remainder).resolve(strict=False)

    expanded = os.path.expandvars(os.path.expanduser(candidate))
    path = Path(expanded)
    if not path.is_absolute():
        path = (default or WORKING_DIR) / path
    return path.resolve(strict=False)


def build_child_path(name: str, parent: str = "", default_root: Path | None = None) -> Path:
    child_name = strip_quotes(name)
    if parent:
        parent_path = resolve_user_path(parent, default_root or WORKING_DIR)
        if Path(os.path.expandvars(os.path.expanduser(child_name))).is_absolute():
            return resolve_user_path(child_name)
        return (parent_path / child_name).resolve(strict=False)
    return resolve_user_path(child_name, default_root or WORKING_DIR)


def truncate_text(text: str, limit: int) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[: limit - 3]}..."


def safe_output(text: str) -> str:
    cleaned = (text or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= MAX_TOOL_OUTPUT_CHARS:
        return cleaned
    return f"{cleaned[:MAX_TOOL_OUTPUT_CHARS]}..."


def launch_target(target: str) -> None:
    if target.endswith(":"):
        os.startfile(target)
        return
    if Path(target).exists():
        subprocess.Popen([target], shell=False)
        return
    subprocess.Popen([target], shell=False)


def open_app(app_name: str) -> dict[str, Any]:
    normalized = clean_reference_phrase(app_name).lower()
    candidates = SUPPORTED_APPS.get(normalized)
    if not candidates:
        supported = ", ".join(sorted(SUPPORTED_APPS))
        return {
            "ok": False,
            "message": f"Unsupported app '{app_name}'. Supported apps: {supported}.",
        }

    last_error = ""
    for candidate in candidates:
        try:
            launch_target(candidate)
            return {"ok": True, "message": f"Opened {normalized}."}
        except Exception as exc:
            last_error = str(exc)

    return {"ok": False, "message": f"Could not open {normalized}: {last_error}"}


def open_path(path: str) -> dict[str, Any]:
    target = resolve_user_path(path)
    if not target.exists():
        return {"ok": False, "message": f"Path does not exist: {target}"}

    os.startfile(str(target))
    return {"ok": True, "message": f"Opened {target}"}


def list_directory(path: str = "") -> dict[str, Any]:
    folder = resolve_user_path(path, WORKING_DIR)
    if not folder.exists():
        return {"ok": False, "message": f"Folder does not exist: {folder}"}
    if not folder.is_dir():
        return {"ok": False, "message": f"Path is not a folder: {folder}"}

    items: list[dict[str, Any]] = []
    entries = sorted(folder.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
    for entry in entries[:MAX_DIRECTORY_ITEMS]:
        try:
            size = entry.stat().st_size if entry.is_file() else None
        except OSError:
            size = None
        items.append(
            {
                "name": entry.name,
                "path": str(entry),
                "type": "directory" if entry.is_dir() else "file",
                "size": size,
            }
        )

    omitted = max(0, len(entries) - len(items))
    message = f"Listed {len(items)} items in {folder}."
    if omitted:
        message += f" {omitted} more items were omitted."
    return {"ok": True, "message": message, "path": str(folder), "items": items}


def search_files(query: str, root_path: str = "", limit: int = 20) -> dict[str, Any]:
    needle = clean_reference_phrase(query).lower()
    if not needle:
        return {"ok": False, "message": "No search query was provided."}

    root = resolve_user_path(root_path, HOME_DIR)
    if not root.exists():
        return {"ok": False, "message": f"Search root does not exist: {root}"}
    if not root.is_dir():
        return {"ok": False, "message": f"Search root is not a folder: {root}"}

    matches: list[dict[str, str]] = []
    max_results = max(1, min(limit, 100))
    for current_root, dirs, files in os.walk(root, topdown=True, onerror=lambda _exc: None):
        current_path = Path(current_root)
        for folder_name in dirs:
            if needle in folder_name.lower():
                matches.append(
                    {
                        "name": folder_name,
                        "path": str(current_path / folder_name),
                        "type": "directory",
                    }
                )
                if len(matches) >= max_results:
                    break
        if len(matches) >= max_results:
            break

        for file_name in files:
            if needle in file_name.lower():
                matches.append(
                    {
                        "name": file_name,
                        "path": str(current_path / file_name),
                        "type": "file",
                    }
                )
                if len(matches) >= max_results:
                    break
        if len(matches) >= max_results:
            break

    return {
        "ok": True,
        "message": f"Found {len(matches)} matches for '{query}' in {root}.",
        "root_path": str(root),
        "matches": matches,
    }


def read_text_file(path: str) -> dict[str, Any]:
    target = resolve_user_path(path)
    if not target.exists():
        return {"ok": False, "message": f"File does not exist: {target}"}
    if not target.is_file():
        return {"ok": False, "message": f"Path is not a file: {target}"}

    max_bytes = MAX_FILE_CHARS * 4
    with target.open("rb") as file_handle:
        raw = file_handle.read(max_bytes + 1)

    if b"\x00" in raw[:1024]:
        return {"ok": False, "message": f"{target} looks like a binary file, not plain text."}

    truncated = len(raw) > max_bytes
    text = raw[:max_bytes].decode("utf-8", errors="replace")
    return {
        "ok": True,
        "message": f"Read text from {target}.",
        "path": str(target),
        "content": text,
        "truncated": truncated,
    }


def write_text_file(path: str, content: str, mode: str = "overwrite") -> dict[str, Any]:
    target = resolve_user_path(path)
    selected_mode = (mode or "overwrite").strip().lower()
    if selected_mode not in {"overwrite", "append", "create_only"}:
        return {"ok": False, "message": f"Unsupported write mode: {mode}"}

    target.parent.mkdir(parents=True, exist_ok=True)
    if selected_mode == "create_only" and target.exists():
        return {"ok": False, "message": f"File already exists: {target}"}

    file_mode = "a" if selected_mode == "append" else "w"
    with target.open(file_mode, encoding="utf-8") as file_handle:
        file_handle.write(content)

    action = "Appended to" if selected_mode == "append" else "Wrote"
    return {
        "ok": True,
        "message": f"{action} {target} ({len(content)} characters).",
        "path": str(target),
    }


def make_directory(path: str) -> dict[str, Any]:
    target = resolve_user_path(path)
    target.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "message": f"Folder is ready: {target}", "path": str(target)}


def search_web(query: str) -> dict[str, Any]:
    url = f"https://www.google.com/search?q={quote_plus(query)}"
    webbrowser.open(url)
    return {"ok": True, "message": f"Opened a web search for: {query}"}


def open_website(url: str) -> dict[str, Any]:
    candidate = strip_quotes(url.strip())
    if not candidate:
        return {"ok": False, "message": "No URL was provided."}
    if "://" not in candidate:
        candidate = f"https://{candidate}"

    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return {"ok": False, "message": f"Invalid URL: {url}"}

    webbrowser.open(candidate)
    return {"ok": True, "message": f"Opened {candidate}"}


def type_text(text: str) -> dict[str, Any]:
    if not text:
        return {"ok": False, "message": "No text was provided."}

    time.sleep(2)
    pyautogui.write(text, interval=0.02)
    return {
        "ok": True,
        "message": f"Typed the requested text after a short delay: {truncate_text(text, 60)}",
    }


def parse_hotkey_keys(raw_keys: str) -> list[str]:
    cleaned = raw_keys.lower()
    cleaned = cleaned.replace(" plus ", "+").replace(" and ", "+")
    cleaned = cleaned.replace(",", "+")
    parts = [part for part in re.split(r"\s*\+\s*", cleaned) if part.strip()]

    keys: list[str] = []
    for part in parts:
        for token in part.split():
            if token in {"key", "keys"}:
                continue
            keys.append(KEY_ALIASES.get(token, token))
    return keys


def press_hotkey(keys: list[str]) -> dict[str, Any]:
    clean_keys = [key.strip().lower() for key in keys if key.strip()]
    if not clean_keys:
        return {"ok": False, "message": "No keys were provided."}

    invalid = [key for key in clean_keys if key not in ALLOWED_KEYS]
    if invalid:
        return {"ok": False, "message": f"Unsupported keys: {', '.join(invalid)}"}

    time.sleep(2)
    pyautogui.hotkey(*clean_keys)
    return {"ok": True, "message": f"Pressed hotkey: {' + '.join(clean_keys)}"}


def capture_screenshot(name: str = "") -> dict[str, Any]:
    base_name = "".join(char if char.isalnum() or char in "._-" else "-" for char in name.strip())
    if not base_name:
        base_name = f"screenshot-{time.strftime('%Y%m%d-%H%M%S')}.png"
    if not base_name.lower().endswith(".png"):
        base_name = f"{base_name}.png"

    output_path = RECORDINGS_DIR / base_name
    image = pyautogui.screenshot()
    image.save(output_path)
    return {"ok": True, "message": f"Saved screenshot to {output_path}", "path": str(output_path)}


def get_system_summary() -> dict[str, Any]:
    drives = [f"{letter}:\\" for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if Path(f"{letter}:\\").exists()]
    return {
        "ok": True,
        "message": "Collected system summary.",
        "computer_name": os.getenv("COMPUTERNAME", ""),
        "user_name": os.getenv("USERNAME", ""),
        "platform": platform.platform(),
        "project_dir": str(PROJECT_DIR),
        "working_dir": str(WORKING_DIR),
        "home_dir": str(HOME_DIR),
        "available_drives": drives,
    }


def run_shell_command(command: str, working_directory: str = "") -> dict[str, Any]:
    cleaned_command = command.strip()
    if not cleaned_command:
        return {"ok": False, "message": "No command was provided."}

    cwd = resolve_user_path(working_directory, WORKING_DIR)
    if not cwd.exists():
        return {"ok": False, "message": f"Working directory does not exist: {cwd}"}
    if not cwd.is_dir():
        return {"ok": False, "message": f"Working directory is not a folder: {cwd}"}

    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", cleaned_command],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
            shell=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "message": f"Command timed out after {COMMAND_TIMEOUT_SECONDS} seconds."}
    except Exception as exc:
        return {"ok": False, "message": f"Command failed to start: {exc}"}

    stdout = safe_output(completed.stdout)
    stderr = safe_output(completed.stderr)
    return {
        "ok": completed.returncode == 0,
        "message": f"Command finished with exit code {completed.returncode}.",
        "working_directory": str(cwd),
        "exit_code": completed.returncode,
        "stdout": stdout,
        "stderr": stderr,
    }


def get_current_time() -> dict[str, Any]:
    current_time = time.strftime("%I:%M %p on %A, %B %d, %Y")
    return {"ok": True, "message": current_time}


TOOL_HANDLERS = {
    "capture_screenshot": capture_screenshot,
    "get_current_time": get_current_time,
    "get_system_summary": get_system_summary,
    "list_directory": list_directory,
    "make_directory": make_directory,
    "open_app": open_app,
    "open_path": open_path,
    "open_website": open_website,
    "press_hotkey": press_hotkey,
    "read_text_file": read_text_file,
    "run_shell_command": run_shell_command,
    "search_files": search_files,
    "search_web": search_web,
    "type_text": type_text,
    "write_text_file": write_text_file,
}


def looks_like_url(text: str) -> bool:
    candidate = strip_quotes(text.strip())
    if not candidate:
        return False
    return bool(re.match(r"^(https?://|www\.|[A-Za-z0-9-]+\.[A-Za-z]{2,})(/.*)?$", candidate))


def maybe_parse_path_and_root(text: str) -> tuple[str, str]:
    match = re.match(r"^(?P<query>.+?)\s+in\s+(?P<root>.+)$", text, flags=re.IGNORECASE)
    if not match:
        return text, ""
    return match.group("query").strip(), match.group("root").strip()


def reply_only(message: str) -> dict[str, Any]:
    return {"reply": message}


def strip_wake_word(text: str) -> str | None:
    spoken_text = text.strip()
    if not spoken_text:
        return None

    pattern = "|".join(re.escape(word) for word in wake_words())
    match = re.match(rf"^(?:{pattern})\b[\s,.:;!?-]*(.*)$", spoken_text, flags=re.IGNORECASE)
    if not match:
        return None
    return match.group(1).strip()


def prepare_user_text(user_text: str, require_wake_word: bool, session: AssistantSession) -> tuple[str | None, str | None]:
    cleaned = user_text.strip()
    if not cleaned:
        return None, "I did not hear a command."

    if session.pending_action is not None:
        return cleaned, None

    command_after_wake_word = strip_wake_word(cleaned)
    if command_after_wake_word is not None:
        if command_after_wake_word:
            return command_after_wake_word, None
        return None, f"{WAKE_WORD.title()} is ready. Say something like '{WAKE_WORD} open notepad'."

    if require_wake_word:
        return (
            None,
            f"Wake word not detected. Say '{WAKE_WORD}' before your command, for example '{WAKE_WORD} open notepad'.",
        )

    return cleaned, None


def parse_command(user_text: str) -> dict[str, Any]:
    text = user_text.strip()
    normalized = re.sub(r"\s+", " ", text).strip().lower()
    if not normalized:
        return reply_only("I did not hear a command. Try saying help for examples.")

    if normalized in {"help", "commands", "what can you do", "show help"} or normalized.startswith("help"):
        return reply_only(HELP_TEXT)

    if "what time" in normalized or normalized in {"time", "date", "what time is it"}:
        return {"tool_name": "get_current_time", "arguments": {}}

    if normalized in {"system info", "pc info", "computer info", "about this pc", "system summary"}:
        return {"tool_name": "get_system_summary", "arguments": {}}

    if "screenshot" in normalized:
        return {"tool_name": "capture_screenshot", "arguments": {}}

    web_match = re.match(r"^(?:search (?:the )?(?:web|internet)(?: for)?|google)\s+(.+)$", text, flags=re.IGNORECASE)
    if web_match:
        return {"tool_name": "search_web", "arguments": {"query": web_match.group(1).strip()}}

    website_match = re.match(r"^(?:open )?(?:website|site|url)\s+(.+)$", text, flags=re.IGNORECASE)
    if website_match:
        return {"tool_name": "open_website", "arguments": {"url": website_match.group(1).strip()}}

    list_match = re.match(
        r"^(?:list|show)(?: me)?\s+(?:all\s+)?(?:files|folders|items|contents)(?:\s+(?:in|of|inside))?(?:\s+(.+))?$",
        text,
        flags=re.IGNORECASE,
    )
    if list_match:
        return {"tool_name": "list_directory", "arguments": {"path": (list_match.group(1) or "").strip()}}

    whats_in_match = re.match(r"^(?:what is|what's)\s+in\s+(.+)$", text, flags=re.IGNORECASE)
    if whats_in_match:
        return {"tool_name": "list_directory", "arguments": {"path": whats_in_match.group(1).strip()}}

    search_match = re.match(
        r"^(?:find|search(?: my computer)? for)\s+(?:files?|folders?|items?)?\s*(?:named|called)?\s*(.+)$",
        text,
        flags=re.IGNORECASE,
    )
    if search_match:
        query, root = maybe_parse_path_and_root(search_match.group(1).strip())
        return {"tool_name": "search_files", "arguments": {"query": query, "root_path": root}}

    read_match = re.match(r"^(?:read|display|show)\s+(?:the\s+)?(?:file\s+)?(.+)$", text, flags=re.IGNORECASE)
    if read_match:
        candidate_path = read_match.group(1).strip()
        if "contents of" not in normalized and "files in" not in normalized:
            return {"tool_name": "read_text_file", "arguments": {"path": candidate_path}}

    folder_match = re.match(
        r"^(?:create|make)\s+(?:a\s+)?(?:new\s+)?(?:folder|directory)(?:\s+(?:called|named))?\s+(.+?)(?:\s+in\s+(.+))?$",
        text,
        flags=re.IGNORECASE,
    )
    if folder_match:
        target_path = build_child_path(folder_match.group(1).strip(), folder_match.group(2) or "", HOME_DIR / "Desktop")
        return {"tool_name": "make_directory", "arguments": {"path": str(target_path)}}

    file_match = re.match(
        r"^(?:create|make)\s+(?:a\s+)?(?:new\s+)?file(?:\s+(?:called|named))?\s+(.+?)(?:\s+in\s+(.+))?$",
        text,
        flags=re.IGNORECASE,
    )
    if file_match:
        target_path = build_child_path(file_match.group(1).strip(), file_match.group(2) or "", HOME_DIR / "Desktop")
        return {
            "tool_name": "write_text_file",
            "arguments": {"path": str(target_path), "content": "", "mode": "create_only"},
        }

    append_match = re.match(r"^append\s+(.+?)\s+to\s+(.+)$", text, flags=re.IGNORECASE)
    if append_match:
        return {
            "tool_name": "write_text_file",
            "arguments": {
                "path": append_match.group(2).strip(),
                "content": strip_quotes(append_match.group(1).strip()),
                "mode": "append",
            },
        }

    write_match = re.match(r"^(?:write|save)\s+(.+?)\s+to\s+(.+)$", text, flags=re.IGNORECASE)
    if write_match:
        return {
            "tool_name": "write_text_file",
            "arguments": {
                "path": write_match.group(2).strip(),
                "content": strip_quotes(write_match.group(1).strip()),
                "mode": "overwrite",
            },
        }

    open_match = re.match(r"^(?:open|launch|start)\s+(.+)$", text, flags=re.IGNORECASE)
    if open_match:
        target = clean_reference_phrase(open_match.group(1).strip())
        normalized_target = target.lower()
        if normalized_target in SUPPORTED_APPS:
            return {"tool_name": "open_app", "arguments": {"app_name": target}}
        if looks_like_url(target):
            return {"tool_name": "open_website", "arguments": {"url": target}}
        resolved = resolve_user_path(target, HOME_DIR)
        if resolved.exists():
            return {"tool_name": "open_path", "arguments": {"path": str(resolved)}}
        supported = ", ".join(sorted(SUPPORTED_APPS))
        return reply_only(
            f"I could not find '{target}' as a file, folder, or supported app. Supported apps: {supported}."
        )

    type_match = re.match(r"^(?:type|enter)\s+(.+)$", text, flags=re.IGNORECASE)
    if type_match:
        return {"tool_name": "type_text", "arguments": {"text": strip_quotes(type_match.group(1).strip())}}

    hotkey_match = re.match(r"^(?:press|hit)\s+(.+)$", text, flags=re.IGNORECASE)
    if hotkey_match:
        return {
            "tool_name": "press_hotkey",
            "arguments": {"keys": parse_hotkey_keys(hotkey_match.group(1).strip())},
        }

    run_match = re.match(r"^(?:run|execute)(?:\s+command)?\s+(.+?)(?:\s+in\s+(.+))?$", text, flags=re.IGNORECASE)
    if run_match:
        return {
            "tool_name": "run_shell_command",
            "arguments": {
                "command": run_match.group(1).strip(),
                "working_directory": (run_match.group(2) or "").strip(),
            },
        }

    if normalized in {"yes", "no"}:
        return reply_only("There is no pending action to confirm right now.")

    return reply_only(f"I did not understand that command yet. {HELP_TEXT}")


def format_item(item: dict[str, Any]) -> str:
    prefix = "[dir]" if item.get("type") == "directory" else "[file]"
    return f"{prefix} {item.get('name', '')}"


def format_match(match: dict[str, Any]) -> str:
    prefix = "[dir]" if match.get("type") == "directory" else "[file]"
    return f"{prefix} {match.get('name', '')}"


def confirmation_prompt_for(tool_name: str, arguments: dict[str, Any]) -> str | None:
    if tool_name == "run_shell_command":
        command = arguments.get("command", "").strip()
        working_directory = arguments.get("working_directory", "").strip() or str(WORKING_DIR)
        return (
            f"Please confirm. I am about to run a PowerShell command in {working_directory}: "
            f"{truncate_text(command, 180)}. Say yes to continue or no to cancel."
        )

    if tool_name == "write_text_file":
        target = resolve_user_path(arguments.get("path", ""))
        mode = (arguments.get("mode") or "overwrite").strip().lower()
        if mode == "overwrite" and target.exists():
            return (
                f"Please confirm. I am about to overwrite the existing file {target}. "
                "Say yes to continue or no to cancel."
            )

    return None


def is_affirmative(text: str) -> bool:
    normalized = text.strip().lower()
    return normalized in {
        "y",
        "yes",
        "yeah",
        "yep",
        "ok",
        "okay",
        "confirm",
        "confirmed",
        "go ahead",
        "do it",
        "please do",
        "continue",
        "proceed",
    }


def is_negative(text: str) -> bool:
    normalized = text.strip().lower()
    return normalized in {"n", "no", "nope", "cancel", "stop", "don't", "do not"}


def execute_tool_call(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    handler = TOOL_HANDLERS.get(tool_name)
    if handler is None:
        return {"ok": False, "message": f"No handler exists for {tool_name}."}
    try:
        return handler(**arguments)
    except Exception as exc:
        return {"ok": False, "message": str(exc)}


def result_to_reply(tool_name: str, result: dict[str, Any]) -> str:
    message = result.get("message") or "Action finished."
    if not result.get("ok", False):
        return message

    if tool_name == "list_directory":
        items = result.get("items", [])
        if not items:
            return f"{message} The folder is empty."
        preview = ", ".join(format_item(item) for item in items[:10])
        if len(items) > 10:
            preview += ", ..."
        return f"{message} First items: {preview}"

    if tool_name == "search_files":
        matches = result.get("matches", [])
        if not matches:
            return message
        preview = ", ".join(format_match(match) for match in matches[:10])
        if len(matches) > 10:
            preview += ", ..."
        return f"{message} Matches: {preview}"

    if tool_name == "read_text_file":
        content = result.get("content", "")
        preview = truncate_text(content, 300)
        if not preview:
            preview = "The file is empty."
        return f"{message} Preview: {preview}"

    if tool_name == "get_system_summary":
        drives = ", ".join(result.get("available_drives", [])) or "none"
        return (
            f"{message} User: {result.get('user_name', '')}. "
            f"Computer: {result.get('computer_name', '')}. "
            f"Platform: {truncate_text(str(result.get('platform', '')), 100)}. "
            f"Drives: {drives}."
        )

    if tool_name == "run_shell_command":
        if result.get("stdout"):
            return f"{message} Output: {truncate_text(str(result['stdout']), 240)}"
        if result.get("stderr"):
            return f"{message} Error output: {truncate_text(str(result['stderr']), 240)}"

    return message


def run_local_assistant(session: AssistantSession, user_text: str) -> str:
    if session.pending_action is not None:
        pending_action = session.pending_action
        if is_affirmative(user_text):
            session.pending_action = None
            result = execute_tool_call(pending_action.tool_name, pending_action.arguments)
            return result_to_reply(pending_action.tool_name, result)

        if is_negative(user_text):
            session.pending_action = None
            return "Cancelled the pending action."

        return f"I am waiting for a yes or no answer. {pending_action.prompt}"

    parsed = parse_command(user_text)
    if "reply" in parsed:
        return parsed["reply"]

    tool_name = parsed["tool_name"]
    arguments = parsed["arguments"]
    prompt = confirmation_prompt_for(tool_name, arguments)
    if prompt:
        session.pending_action = PendingAction(tool_name=tool_name, arguments=arguments, prompt=prompt)
        return prompt

    result = execute_tool_call(tool_name, arguments)
    return result_to_reply(tool_name, result)


def get_vosk_model() -> Any:
    try:
        from vosk import Model, SetLogLevel
    except ImportError as exc:
        raise RuntimeError("Offline speech input needs the 'vosk' package. Run: pip install -r requirements.txt") from exc

    model_path = str(resolve_user_path(VOSK_MODEL_PATH, PROJECT_DIR))
    if model_path not in _VOSK_MODEL_CACHE:
        path = Path(model_path)
        if not path.exists():
            raise RuntimeError(
                f"Vosk model not found at {path}. Download a Vosk model folder and set VOSK_MODEL_PATH in .env."
            )
        SetLogLevel(-1)
        _VOSK_MODEL_CACHE[model_path] = Model(model_path)
    return _VOSK_MODEL_CACHE[model_path]


def get_voice_input_status() -> str:
    try:
        import vosk  # noqa: F401
    except ImportError:
        return "Voice input not ready: install requirements, then add a Vosk model. Text mode still works."

    model_path = resolve_user_path(VOSK_MODEL_PATH, PROJECT_DIR)
    if not model_path.exists():
        return f"Voice input not ready: Vosk model not found at {model_path}. Text mode still works."
    return f"Voice input ready. Model: {model_path}"


def record_audio(seconds: int, sample_rate: int) -> Path:
    print(f"\nListening for {seconds} seconds...")
    recording = sd.rec(
        int(seconds * sample_rate),
        samplerate=sample_rate,
        channels=1,
        dtype="int16",
    )
    sd.wait()

    audio_path = RECORDINGS_DIR / "input.wav"
    sf.write(audio_path, np.squeeze(recording), sample_rate, subtype="PCM_16")
    return audio_path


def transcribe_audio(audio_path: Path) -> str:
    try:
        from vosk import KaldiRecognizer
    except ImportError as exc:
        raise RuntimeError("Offline speech input needs the 'vosk' package. Run: pip install -r requirements.txt") from exc

    model = get_vosk_model()
    with wave.open(str(audio_path), "rb") as wav_file:
        if wav_file.getnchannels() != 1 or wav_file.getsampwidth() != 2:
            raise RuntimeError("Voice input expects mono PCM16 audio.")

        recognizer = KaldiRecognizer(model, wav_file.getframerate())
        recognizer.SetWords(False)
        pieces: list[str] = []
        while True:
            data = wav_file.readframes(4000)
            if not data:
                break
            if recognizer.AcceptWaveform(data):
                text = json.loads(recognizer.Result()).get("text", "").strip()
                if text:
                    pieces.append(text)

        final_text = json.loads(recognizer.FinalResult()).get("text", "").strip()
        if final_text:
            pieces.append(final_text)

    transcript = " ".join(piece for piece in pieces if piece).strip()
    if not transcript:
        raise RuntimeError("I could not understand the audio. Try speaking more clearly or use text mode.")
    return transcript


def speak_text(text: str) -> None:
    spoken_text = text.strip()
    if not spoken_text or not VOICE_OUTPUT_ENABLED:
        return

    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$speaker.Rate = {VOICE_RATE}; "
        f"$speaker.Volume = {VOICE_VOLUME}; "
        "$speaker.Speak($args[0]);"
    )
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", script, spoken_text[:1000]],
        capture_output=True,
        text=True,
        timeout=60,
        shell=False,
        check=False,
    )


def print_banner() -> None:
    aliases = [word for word in wake_words() if word != WAKE_WORD.lower()]
    print("=" * 60)
    print("PC Voice Assistant - Offline Mode")
    print("=" * 60)
    print("Press Enter to record a voice command.")
    print("Type 'text' to enter a command manually.")
    print("Type 'q' to quit.")
    if aliases:
        print(f"Voice wake word: {WAKE_WORD} (also accepts: {', '.join(aliases)})")
    else:
        print(f"Voice wake word: {WAKE_WORD}")
    print("Say 'yes' or 'no' when a risky action needs confirmation.")
    print(get_voice_input_status())


def main() -> None:
    print_banner()
    session = AssistantSession()

    while True:
        user_choice = input("\nEnter, text, or q: ").strip().lower()
        if user_choice in {"q", "quit", "exit"}:
            print("Goodbye.")
            return

        if user_choice == "text":
            spoken_text = input("Type your command: ").strip()
            if not spoken_text:
                print("No command entered.")
                continue
        else:
            try:
                audio_path = record_audio(RECORD_SECONDS, SAMPLE_RATE)
                print("Transcribing...")
                spoken_text = transcribe_audio(audio_path)
            except Exception as exc:
                print(f"Voice input failed: {exc}")
                continue

        print(f"You said: {spoken_text}")
        prepared_text, wake_reply = prepare_user_text(
            spoken_text,
            require_wake_word=user_choice != "text",
            session=session,
        )
        if wake_reply is not None:
            print(f"Assistant: {wake_reply}")
            try:
                speak_text(wake_reply)
            except Exception as exc:
                print(f"(Voice playback failed: {exc})")
            continue

        if prepared_text is None:
            continue

        print("Working...")
        try:
            reply = run_local_assistant(session, prepared_text)
        except Exception as exc:
            print(f"Assistant failed: {exc}")
            continue

        print(f"Assistant: {reply}")
        try:
            speak_text(reply)
        except Exception as exc:
            print(f"(Voice playback failed: {exc})")


if __name__ == "__main__":
    main()
