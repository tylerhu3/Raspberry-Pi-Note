# Daily Pi Journal

A calm, minimalist **deep daily journal** web app built to run independently and effortlessly on a **Raspberry Pi** (zero external dependencies: Python 3 stdlib + SQLite in WAL mode + vanilla HTML/CSS/JS).

Styled with the serene **Banyan Sage** palette — soft alabaster, warm linen, and muted sage green — with airy script headings and an alternating Linen & Sage card rhythm.

## Features

- **Zero External Dependencies**: Runs on built-in **Python 3 + SQLite** (`WAL` mode for SD-card longevity). No `npm install`, no build step.
- **Automatic Day & Week Awareness**:
  - Automatically knows today's day and date with a quiet time-of-day greeting.
  - Interactive **7-day week strip** with sage indicator dots showing which days you've journaled, plus previous/next day steppers and a full date picker.
- **Deep Guided Daily Questions** (in alternating Linen & Sage cards):
  - *What did I do today?*
  - *What did I learn today?*
  - *How did I grow today?*
  - *What challenged me or felt heavy?*
  - *What am I grateful for today?*
  - *What will I carry into tomorrow?*
  - Plus a **Rotating Deep Question of the Day** (with a shuffle button) and an **Open Reflection** freewrite card.
- **Effortless Writing UX**:
  - **Debounced Auto-Save** as you type, live word count, reflected-question progress pill, auto-growing textareas, and `Cmd/Ctrl + S` save shortcut.
  - Daily **Mood** check-in, **1–5 Day Fulfillment** rating, optional chapter title, tags, and **PIN Lock** (PBKDF2-SHA256) for private pages.
- **Customizable Daily Questions**: Add your own recurring questions, pause/resume them, or flip card tones between Warm Linen and Banyan Sage.
- **Past Pages Archive & Insights**: Search across all answers, filter by mood, track your writing streak and average fulfillment, **Revisit a Random Memory**, and export your entire journal as Markdown (`/api/export/markdown`).
- **4 Calm Palettes**: Banyan Sage (default), Warm Clay, Morning Mist, and Evening Moss (dark mode).

## Quick Start (Local or Raspberry Pi)

```bash
cd daily-pi-journal
chmod +x start.sh
./start.sh
```

Then open in your browser:
- On the same machine: `http://localhost:5051`
- From your phone/laptop on the same Wi-Fi: `http://<your-pi-ip>:5051`

### Custom Port or Database Path

```bash
DPJ_PORT=5055 DPJ_DB=/home/tyler/journal.db ./start.sh
```

## Auto-Start on Boot (Raspberry Pi)

`daily-pi-journal.service` is pre-configured for `User=tyler` and `WorkingDirectory=/home/tyler/Projects/Raspberry-Pi-Note/daily-pi-journal` on port `5051` (alongside Raspberry Notes on port `5050`).

```bash
sudo cp daily-pi-journal.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now daily-pi-journal
sudo systemctl status daily-pi-journal
```

## Running Tests

```bash
cd daily-pi-journal
python3 -m unittest discover -s tests -v
```
