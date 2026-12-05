<p align="center">
  <img src="docs/cat.png" alt="Desk Cat: a black cat on a little keyboard with a grey mouse beside it" width="260">
</p>

<h1 align="center">Desk Cat</h1>

<p align="center">A little cat that lives on your desktop and types along with your keyboard.</p>

<p align="center">
  <a href="https://github.com/al-nezad/desk-cat/releases/latest/download/DeskCat-Setup.exe">
    <img src="https://img.shields.io/badge/Download-for%20Windows-f08a3c?style=for-the-badge&logo=windows&logoColor=white" alt="Download Desk Cat for Windows" height="48">
  </a>
</p>

<p align="center"><sub>Windows 10 / 11 · free · no admin rights needed ·
<a href="https://github.com/al-nezad/desk-cat/releases/latest">all downloads and release notes</a></sub></p>

---

## What it does
- **Types with you.** Every key you press, the cat taps a paw, and letters pop up as little keycaps.
- **A pet mouse.** A small grey mouse chases your cursor while you use the mouse, then runs home and sits.
- **Pet it.** Wiggle the cursor over its head or click it: happy eyes and floating hearts.
- **Naps.** Leave the computer alone and it falls asleep; any input wakes it.
- **Chat with the cat.** Double-click the cat and ask it anything. Desk Cat answers through an AI app that's
  already on your PC: Claude Code (with your own Claude sign-in), or a local model in Ollama, LM Studio or Jan.
  Connect one in **Settings → AI**. The cat types along while the answer is being written.
- **Private.** In password boxes it closes its eyes and shows no letters. Nothing you type in other apps is
  saved or sent anywhere. Desk Cat goes online only to ask GitHub whether a newer version exists (once a day,
  can be turned off in Settings → Updates) and to download an update when you click **Update now**. What you
  type in the chat goes only to the AI app you connected (Claude Code sends it to Anthropic; Ollama, LM Studio
  and Jan keep it on your PC), and chats are never saved.
- **Updates itself.** When a new version is out, you get a notification and an orange "!" in Settings →
  Updates; one click installs it.
- **Yours to style.** 8 coats, 4 sizes, 4 desk colours, green-screen mode for streaming, pause and hide.

<p align="center"><img src="docs/settings.png" alt="Desk Cat settings window" width="720"></p>

## Install
1. Click **Download for Windows** above. You get `DeskCat-Setup.exe`.
2. Run it. Windows may show *"Windows protected your PC"* because the app isn't code-signed yet:
   click **More info → Run anyway**.
3. Desk Cat appears on your desktop. Find it any time by pressing the Windows key and typing **Desk Cat**.

Right-click the cat (or its icon by the clock) for the menu; drag it to move it.
To remove it: **Settings → Apps → Desk Cat → Uninstall**.

Prefer not to install anything? Download `DeskCat-<version>-windows-x64.exe` from the
[latest release](https://github.com/al-nezad/desk-cat/releases/latest) and just run it.

## Run from source
```
pip install pillow==13.0.0
pythonw desk_cat.pyw
```
Tests: `python tests/run_all.py`. Project notes for contributors: [CLAUDE.md](CLAUDE.md).

<sub>The macOS and Linux packages on the releases page are experimental and don't run yet (Desk Cat uses
Windows-only APIs). Font: Nunito (SIL OFL); icons: Hugeicons free set (MIT) — see `assets/`.</sub>
