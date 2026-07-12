# QR Code Studio

A desktop app for generating and scanning QR codes, with a searchable history of everything you've created. Built with [CustomTkinter](https://github.com/TomSchimansky/CustomTkinter) for a modern, colorful UI that follows your system's light/dark appearance.

![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-blue)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)

## Features

- **Generate QR codes** for:
  - Plain text or URLs
  - WiFi networks (SSID, password, security type, hidden network)
  - Email (recipient, subject, body)
  - Phone numbers
  - SMS messages
- **Scan QR codes** live from your webcam
- **History** of every code you've generated or scanned — searchable, with one-click export, reload, and delete
- **Export** any QR code as PNG, JPG, BMP, GIF, SVG, or PDF
- **Automatic dark/light theme** that follows your OS, with a manual override
- Colorful, sidebar-based interface

## Requirements

- Python 3.9 or later
- A webcam (optional — only needed for the Scan tab)

## Installation

1. Clone or download this project.
2. Install the dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Make sure `theme_violet.json` stays in the same folder as `main.py` — it defines the app's color theme and is loaded at startup.

## Running the app

```bash
python main.py
```

A SQLite database file, `qr_history.db`, will be created automatically in the same folder the first time you run the app. This is where your history is stored.

## Usage

### Generate tab
1. Pick a QR type (Text/URL, WiFi, Email, Phone, or SMS).
2. Fill in the fields.
3. Click **Generate QR Code** to preview it.
4. Export it as an image, or save it to your history for later.

### Scan tab
1. Click **Start** to turn on your webcam.
2. Point it at a QR code — the decoded value appears automatically.
3. Click **Save to History** to keep it.
4. Click **Stop** when you're done (the camera also stops automatically if you switch tabs).

> If this tab shows a warning instead of a camera feed, install `opencv-python` and `pyzbar` (included in `requirements.txt`) and restart the app.

### History tab
- Search across all saved codes.
- Click an entry to preview it.
- Export, reload it into the Generate tab, or delete it from the detail panel.
- **Clear All** wipes your entire history (with a confirmation prompt).

## Project structure

```
qr_studio/
├── main.py             # App source code
├── theme_violet.json   # Custom color theme
├── requirements.txt    # Python dependencies
└── qr_history.db       # Created automatically on first run
```

## Troubleshooting

- **Webcam scanning isn't available**: Install `opencv-python` and `pyzbar`, then restart the app. On Linux, `pyzbar` also requires the system package `libzbar0` (`sudo apt install libzbar0`).
- **The app looks different from screenshots / theme not applying**: Make sure `theme_violet.json` is in the same directory as `main.py`.
- **History doesn't persist**: Check that the app has write permission in its folder — that's where `qr_history.db` lives.

## License

For personal/internal use — adapt as you like.