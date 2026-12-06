## What's new in Desk Cat
- **Tidier "What's new".** Release notes now wrap neatly to the box, and arrows show properly.
- **Fixed: Claude Code showed "Not found"** when it had been installed from the Claude app's own terminal.
  Desk Cat now finds it there too.
- **Fixed: the cat didn't come back after an update** (an "Error: Failed to load Python DLL" box instead). The
  update installs and the cat restarts by itself.
- **Fixed: Update now didn't install.** It said "Updating", but the installer never started, so the old
  version came back. Updates now install and restart the cat. If you're on 1.1.2 or 1.1.3, install this version once
  with the Download button on GitHub; after that, updates work from inside the app.
- **Tidier updates.** The update is downloaded to Desk Cat's own cache folder and deleted once it's installed.
- **Chat with your cat.** Double-click the cat and a chat window opens over its head. Ask anything; the cat
  types along while it thinks. Desk Cat uses an AI app that's already on your PC: Claude Code (your own
  sign-in) or a local model in Ollama, LM Studio or Jan. Connect one in Settings → AI. Chats aren't saved.
- **Updates inside the app.** Desk Cat now tells you when a new version is out (a notification by the clock
  and an orange "!" on Settings → Updates). One click on **Update now** downloads it, checks it, installs it
  and restarts your cat. You can turn automatic checks off on the same page.
- **Proper Windows taskbar icon.** The settings window shows the cat in the taskbar instead of a Python logo.
- **Installer.** Desk Cat installs from `DeskCat-Setup.exe`, appears in the Start menu and Windows search,
  and can be removed in Settings → Apps.
