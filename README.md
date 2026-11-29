# 🍓 Raspberry Notes

A super cute, kawaii pastel note & checklist web app built specifically to run effortlessly on a **Raspberry Pi 2** (ARMv7, 1 GB RAM). Inspired by **Niki: Cute Notes App**.

## ✨ Features

- **Zero External Dependencies**: Backend runs on built-in **Python 3 + SQLite** (`WAL` mode for SD-card longevity) with ~15–20 MB RAM usage. No `npm install`, no heavy build tools!
- **6 Kawaii Pastel Themes**: Strawberry Milk, Matcha Mint, Lavender Dream, Peach Sorbet, Sky Cloud, and Starry Night.
- **Stationery Studio**:
  - **7 Pastel Paper Colors** & **6 Paper Patterns** (Plain, Polka Dots, Lined, Grid, Gingham, Confetti).
  - **5 Decorative Frames** (Washi Tape, Stitched, Lace, Ribbon Bow, Clean).
  - **14 Crisp Inline SVG Kawaii Stickers** (Raspberry, Kitty, Bunny, Bear, Berry, Boba, Cloud, Rainbow, Sparkle, Heart, Star, Sakura, Ribbon, Latte).
  - **4 Cozy Fonts** (Rounded, Handwritten, Cozy Serif, Typewriter).
- **Cute Checklists**: Playful heart/star/flower/berry bullets with wavy scribble strikethrough and instant one-tap checking right on the board.
- **Built-in Doodle Pad**: Sketch tiny pastel doodles on an HTML5 canvas and attach them to notes.
- **PIN-Locked Secret Notes**: Lock private diary entries with a PBKDF2-SHA256 hashed PIN.
- **Categories, Search, Pinning & Reminder Dates**.

## 🚀 Quick Start (Local or Raspberry Pi 2)

```bash
chmod +x start.sh
./start.sh
```

Then open in your browser:
- On the same machine: `http://localhost:5050`
- From your phone/laptop on the same Wi-Fi: `http://<your-pi-ip>:5050` (find your Pi's IP with `hostname -I`).

### Custom Port or Database Path

```bash
RN_PORT=8080 RN_DB=/home/pi/notes.db ./start.sh
```

## 🥧 Auto-Start on Boot (Raspberry Pi 2)

1. Copy this folder to `/home/pi/raspberry-notes` (or update `User=` and `WorkingDirectory=` in `raspberry-notes.service`).
2. Install and enable the systemd service:

```bash
sudo cp raspberry-notes.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now raspberry-notes
sudo systemctl status raspberry-notes
```

## 🧪 Running Tests

```bash
python3 -m unittest discover -s tests -v
```
