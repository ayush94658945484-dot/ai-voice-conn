# PC Voice Assistant

This project is now a local Windows PC assistant that works without any API key.

It can:

- listen to your microphone with an offline speech model
- speak replies with Windows text-to-speech
- open apps, files, folders, and websites
- list folders and search your computer for files
- read text files
- create folders and files
- write or append text into files
- type into the active window and press safe hotkeys
- take screenshots
- run PowerShell commands after confirmation

## Project files

- `main.py` - the offline assistant
- `.env.example` - local settings
- `requirements.txt` - Python packages

## Setup

1. Open this folder in VS Code:
   `C:\Users\Asus\Downloads\pc-assistant`
2. Select the interpreter:
   `C:\Users\Asus\Downloads\pc-assistant\.venv\Scripts\python.exe`
3. Copy `.env.example` to `.env`
4. Install dependencies:

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

5. Download a local Vosk speech model and extract it into a folder on your PC.
6. Put that folder path into `.env` as `VOSK_MODEL_PATH`.

Example:

```env
VOSK_MODEL_PATH=models/vosk-model-small-en-us-0.15
WAKE_WORD=kallu
WAKE_WORD_ALIASES=kalu
```

If voice input is not ready yet, the app still works in `text` mode.

## Run

```powershell
.\.venv\Scripts\Activate.ps1
python main.py
```

## How To Use It On Your PC

When the app starts:

- press `Enter` to speak
- type `text` to enter a command manually
- type `q` to quit

For voice mode, start the command with the wake word `Kallu`.
You can also say `kalu` because that alias is enabled by default.

If a risky action needs confirmation, say or type `yes` or `no`.

## Example Commands

- `kallu open notepad`
- `kalu open downloads`
- `list files in desktop`
- `read README.md`
- `create folder notes in desktop`
- `create file todo.txt in desktop`
- `write hello world to desktop\todo.txt`
- `append buy milk to desktop\todo.txt`
- `search my computer for resume`
- `search web for python tutorials`
- `take a screenshot`
- `run dir in desktop`
- `type hello from my pc assistant`
- `press ctrl shift esc`
- `what time is it`

## Notes

- Voice input uses a local Vosk model, so there is no cloud API bill.
- Voice output uses Windows speech synthesis, so it should work offline.
- Spoken commands should begin with the wake word, but typed `text` mode can still use direct commands.
- `pyautogui` controls your real keyboard and mouse, so focus the correct window before using typing or hotkeys.
- Creating a file or folder without a full path defaults to common Windows folders when the command says things like `desktop`, `downloads`, or `documents`.
- PowerShell commands are confirmed before they run.

## If Something Fails

- If `vosk` does not install on your current Python version, try Python 3.12 for best compatibility.
- If the app says the Vosk model is missing, fix `VOSK_MODEL_PATH` in `.env`.
- If the microphone is blocked, allow microphone access in Windows settings.
