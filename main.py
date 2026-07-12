"""
QR Code Studio
A desktop app to generate QR codes (text, URL, WiFi, email, phone, SMS),
scan QR codes via webcam, keep a history of everything, and export
QR images in multiple formats (PNG, JPG, BMP, SVG, GIF, PDF).

Built with CustomTkinter for a modern, colorful UI that follows your
system's light/dark appearance automatically.

Run with:  python main.py
Dependencies: customtkinter, qrcode, Pillow, opencv-python, pyzbar
              (see requirements.txt)
"""

import io
import os
import sqlite3
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, filedialog

import customtkinter as ctk
import qrcode
import qrcode.image.svg
from PIL import Image

try:
    import cv2
    from pyzbar import pyzbar
    CAMERA_AVAILABLE = True
except Exception:
    CAMERA_AVAILABLE = False


APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(APP_DIR, "qr_history.db")
THEME_PATH = os.path.join(APP_DIR, "theme_violet.json")

# Signature colors (fixed across light/dark so the app keeps its identity)
VIOLET = "#6C5CE7"
VIOLET_DARK = "#5A4BD1"
TEAL = "#00CEC9"
GREEN = "#00B894"
GREEN_HOVER = "#049971"
RED = "#E17055"
RED_HOVER = "#C85A3E"
AMBER = "#FDCB6E"
SIDEBAR_BG = "#4B3FC2"
SIDEBAR_ACTIVE = "#3A2FA8"

TYPE_DOT_COLORS = {
    "Text/URL": "#6C5CE7",
    "WiFi": "#00B894",
    "Email": "#0984E3",
    "Phone": "#E17055",
    "SMS": "#FDCB6E",
    "Scanned QR": "#636E72",
}


# --------------------------------------------------------------------------
# Storage
# --------------------------------------------------------------------------
class HistoryStore:
    """SQLite-backed storage for all generated/scanned QR codes."""

    def __init__(self, db_path=DB_PATH):
        self.db_path = db_path
        self._init_db()

    def _connect(self):
        return sqlite3.connect(self.db_path)

    def _init_db(self):
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    source TEXT NOT NULL,      -- 'Generated' or 'Scanned'
                    qr_type TEXT NOT NULL,     -- Text/URL, WiFi, Email, Phone, SMS
                    content TEXT NOT NULL      -- raw QR payload string
                )
                """
            )

    def add(self, source, qr_type, content):
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO history (timestamp, source, qr_type, content) VALUES (?,?,?,?)",
                (ts, source, qr_type, content),
            )
            return cur.lastrowid

    def all(self):
        with self._connect() as conn:
            cur = conn.execute("SELECT id, timestamp, source, qr_type, content FROM history ORDER BY id DESC")
            return cur.fetchall()

    def delete(self, row_id):
        with self._connect() as conn:
            conn.execute("DELETE FROM history WHERE id=?", (row_id,))

    def clear(self):
        with self._connect() as conn:
            conn.execute("DELETE FROM history")


# --------------------------------------------------------------------------
# QR helpers
# --------------------------------------------------------------------------
def build_wifi_payload(ssid, password, security, hidden):
    security = security if security in ("WPA", "WEP", "nopass") else "WPA"
    hidden_flag = "true" if hidden else "false"

    def esc(s):
        return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace('"', '\\"')

    return f"WIFI:T:{security};S:{esc(ssid)};P:{esc(password)};H:{hidden_flag};;"


def build_email_payload(to, subject, body):
    from urllib.parse import quote
    return f"mailto:{to}?subject={quote(subject)}&body={quote(body)}"


def build_sms_payload(number, message):
    return f"SMSTO:{number}:{message}"


def build_phone_payload(number):
    return f"tel:{number}"


def make_qr_image(data: str) -> Image.Image:
    """Return a PIL Image (RGB) for the given QR payload."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    return img.convert("RGB")


def make_qr_svg_bytes(data: str) -> bytes:
    factory = qrcode.image.svg.SvgImage
    img = qrcode.make(data, image_factory=factory, box_size=10)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue()


def export_qr(data: str, filepath: str):
    """Save the QR for `data` to filepath. Format is inferred from extension."""
    ext = os.path.splitext(filepath)[1].lower()
    if ext == ".svg":
        with open(filepath, "wb") as f:
            f.write(make_qr_svg_bytes(data))
    else:
        img = make_qr_image(data)
        if ext in (".jpg", ".jpeg"):
            img.save(filepath, "JPEG", quality=95)
        elif ext == ".bmp":
            img.save(filepath, "BMP")
        elif ext == ".gif":
            img.save(filepath, "GIF")
        elif ext == ".pdf":
            img.save(filepath, "PDF")
        else:
            img.save(filepath, "PNG")


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------
class QRStudioApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("QR Code Studio")
        self.geometry("1080x700")
        self.minsize(920, 600)

        self.store = HistoryStore()

        # generate-tab state
        self.current_payload = None
        self.current_qr_type = "Text/URL"
        self.current_preview_img = None

        # camera state
        self.cap = None
        self.camera_running = False
        self.last_scanned_value = None
        self.last_scanned_time = 0
        self.camera_preview_img = None

        # history state
        self.selected_history_id = None
        self.history_preview_img = None
        self.history_row_frames = {}

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # A 1x1 transparent image used whenever a preview needs to be cleared.
        # (Passing image=None directly to CTkLabel.configure() after it has
        # held a real CTkImage can raise "image ... doesn't exist" TclErrors
        # on some Tcl/Tk builds, so we swap in this blank image instead.)
        _blank = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
        self._blank_image = ctk.CTkImage(light_image=_blank, dark_image=_blank, size=(1, 1))

        self._build_sidebar()
        self._build_pages()
        self._select_nav("generate")

        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ======================================================================
    # SIDEBAR / NAVIGATION
    # ======================================================================
    def _build_sidebar(self):
        sidebar = ctk.CTkFrame(self, width=220, corner_radius=0, fg_color=SIDEBAR_BG)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)

        ctk.CTkLabel(
            sidebar, text="◈  QR Studio", font=ctk.CTkFont(size=20, weight="bold"),
            text_color="white"
        ).pack(anchor="w", padx=24, pady=(30, 4))
        ctk.CTkLabel(
            sidebar, text="generate · scan · organize", font=ctk.CTkFont(size=12),
            text_color="#C9C4F5"
        ).pack(anchor="w", padx=24, pady=(0, 30))

        nav_items = [
            ("generate", "✨   Generate"),
            ("scan", "📷   Scan"),
            ("history", "🕓   History"),
        ]
        self.nav_buttons = {}
        for key, label in nav_items:
            btn = ctk.CTkButton(
                sidebar, text=label, anchor="w", height=44, corner_radius=10,
                font=ctk.CTkFont(size=14), fg_color="transparent",
                hover_color="#5A4BD1", text_color="white",
                command=lambda k=key: self._select_nav(k),
            )
            btn.pack(fill="x", padx=14, pady=4)
            self.nav_buttons[key] = btn

        # spacer
        ctk.CTkFrame(sidebar, fg_color="transparent").pack(fill="both", expand=True)

        ctk.CTkLabel(
            sidebar, text="APPEARANCE", font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#A79CF0"
        ).pack(anchor="w", padx=24, pady=(0, 6))
        self.appearance_selector = ctk.CTkSegmentedButton(
            sidebar, values=["Light", "Dark", "System"],
            command=lambda v: ctk.set_appearance_mode(v.lower()),
            fg_color="#5A4BD1", selected_color="white", selected_hover_color="#EEF0FA",
            unselected_color="#5A4BD1", unselected_hover_color="#6858DC",
            text_color="#2A2A2A", text_color_disabled="#2A2A2A",
        )
        self.appearance_selector.set("System")
        self.appearance_selector.pack(fill="x", padx=14, pady=(0, 24))

    def _select_nav(self, name):
        self.pages[name].tkraise()
        for key, btn in self.nav_buttons.items():
            btn.configure(fg_color=SIDEBAR_ACTIVE if key == name else "transparent")
        if name != "scan" and self.camera_running:
            self._stop_camera()
        if name == "history":
            self._refresh_history()

    # ======================================================================
    # PAGE CONTAINER
    # ======================================================================
    def _build_pages(self):
        container = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        container.grid(row=0, column=1, sticky="nsew")
        container.grid_rowconfigure(0, weight=1)
        container.grid_columnconfigure(0, weight=1)

        self.pages = {
            "generate": self._build_generate_page(container),
            "scan": self._build_scan_page(container),
            "history": self._build_history_page(container),
        }
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")

    # ======================================================================
    # GENERATE PAGE
    # ======================================================================
    def _build_generate_page(self, parent):
        page = ctk.CTkFrame(parent, fg_color="transparent")
        page.grid_columnconfigure(0, weight=3)
        page.grid_columnconfigure(1, weight=2)
        page.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, columnspan=2, sticky="w", padx=30, pady=(28, 6))
        ctk.CTkLabel(header, text="Create a QR Code", font=ctk.CTkFont(size=24, weight="bold")).pack(anchor="w")
        ctk.CTkLabel(
            header, text="Generate codes for links, WiFi, contacts and more.",
            font=ctk.CTkFont(size=13), text_color=("#6B6D80", "#9496AC")
        ).pack(anchor="w")

        # --- form card ---
        form_card = ctk.CTkFrame(page)
        form_card.grid(row=1, column=0, sticky="nsew", padx=(30, 15), pady=(6, 30))

        ctk.CTkLabel(form_card, text="Type", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=24, pady=(24, 8))
        self.type_var = tk.StringVar(value="Text/URL")
        self.type_selector = ctk.CTkSegmentedButton(
            form_card, values=["Text/URL", "WiFi", "Email", "Phone", "SMS"],
            variable=self.type_var, command=lambda _v: self._render_form_fields(),
        )
        self.type_selector.pack(fill="x", padx=24, pady=(0, 18))

        self.form_frame = ctk.CTkFrame(form_card, fg_color="transparent")
        self.form_frame.pack(fill="both", expand=True, padx=24)
        self.form_widgets = {}
        self._render_form_fields()

        self.generate_btn = ctk.CTkButton(
            form_card, text="⚡  Generate QR Code", height=46,
            font=ctk.CTkFont(size=14, weight="bold"), command=self._on_generate,
        )
        self.generate_btn.pack(fill="x", padx=24, pady=(16, 24))

        # --- preview card ---
        preview_card = ctk.CTkFrame(page)
        preview_card.grid(row=1, column=1, sticky="nsew", padx=(15, 30), pady=(6, 30))

        ctk.CTkLabel(preview_card, text="Preview", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=24, pady=(24, 10))

        self.preview_box = ctk.CTkFrame(preview_card, fg_color=("#F5F6FC", "#262838"), corner_radius=16, height=250)
        self.preview_box.pack(fill="x", padx=24, pady=(0, 18))
        self.preview_box.pack_propagate(False)
        self.preview_label = ctk.CTkLabel(self.preview_box, text="")
        self.preview_label.pack(expand=True)
        self._set_preview_placeholder()

        ctk.CTkLabel(preview_card, text="Export as", font=ctk.CTkFont(size=12)).pack(anchor="w", padx=24)
        self.export_format_var = tk.StringVar(value="PNG")
        ctk.CTkOptionMenu(
            preview_card, variable=self.export_format_var,
            values=["PNG", "JPG", "BMP", "GIF", "SVG", "PDF"],
        ).pack(fill="x", padx=24, pady=(4, 14))

        ctk.CTkButton(
            preview_card, text="⬇  Export Image", fg_color=GREEN, hover_color=GREEN_HOVER,
            command=self._on_export,
        ).pack(fill="x", padx=24, pady=(0, 8))
        ctk.CTkButton(
            preview_card, text="★  Save to History", fg_color="transparent", border_width=2,
            border_color=VIOLET, text_color=(VIOLET, "#B3A8FF"), hover_color=("#EEF0FA", "#232534"),
            command=self._on_save_generated,
        ).pack(fill="x", padx=24, pady=(0, 24))

        return page

    def _render_form_fields(self):
        for w in self.form_frame.winfo_children():
            w.destroy()
        self.form_widgets = {}
        qtype = self.type_var.get()

        def add_field(label, key, show=""):
            ctk.CTkLabel(self.form_frame, text=label, anchor="w", font=ctk.CTkFont(size=12)).pack(fill="x", pady=(6, 2))
            var = tk.StringVar()
            entry = ctk.CTkEntry(self.form_frame, textvariable=var, show=show)
            entry.pack(fill="x")
            self.form_widgets[key] = var
            return var

        if qtype == "Text/URL":
            ctk.CTkLabel(self.form_frame, text="Text / URL", anchor="w", font=ctk.CTkFont(size=12)).pack(fill="x", pady=(6, 2))
            text = ctk.CTkTextbox(self.form_frame, height=120, wrap="word")
            text.pack(fill="x")
            self.form_widgets["text"] = text

        elif qtype == "WiFi":
            add_field("SSID (network name)", "ssid")
            add_field("Password", "password", show="*")
            ctk.CTkLabel(self.form_frame, text="Security", anchor="w", font=ctk.CTkFont(size=12)).pack(fill="x", pady=(6, 2))
            sec_var = tk.StringVar(value="WPA")
            ctk.CTkOptionMenu(self.form_frame, variable=sec_var, values=["WPA", "WEP", "nopass"]).pack(fill="x")
            self.form_widgets["security"] = sec_var
            hidden_var = tk.BooleanVar(value=False)
            ctk.CTkCheckBox(self.form_frame, text="Hidden network", variable=hidden_var,
                             onvalue=True, offvalue=False).pack(anchor="w", pady=(12, 4))
            self.form_widgets["hidden"] = hidden_var

        elif qtype == "Email":
            add_field("To", "to")
            add_field("Subject", "subject")
            ctk.CTkLabel(self.form_frame, text="Body", anchor="w", font=ctk.CTkFont(size=12)).pack(fill="x", pady=(6, 2))
            text = ctk.CTkTextbox(self.form_frame, height=90, wrap="word")
            text.pack(fill="x")
            self.form_widgets["body"] = text

        elif qtype == "Phone":
            add_field("Phone number", "number")

        elif qtype == "SMS":
            add_field("Phone number", "number")
            ctk.CTkLabel(self.form_frame, text="Message", anchor="w", font=ctk.CTkFont(size=12)).pack(fill="x", pady=(6, 2))
            text = ctk.CTkTextbox(self.form_frame, height=70, wrap="word")
            text.pack(fill="x")
            self.form_widgets["message"] = text

    def _get_text_widget_value(self, key):
        widget = self.form_widgets.get(key)
        if isinstance(widget, ctk.CTkTextbox):
            return widget.get("1.0", "end").strip()
        return widget.get().strip() if widget else ""

    def _build_payload_from_form(self):
        qtype = self.type_var.get()
        if qtype == "Text/URL":
            payload = self._get_text_widget_value("text")
            if not payload:
                raise ValueError("Please enter some text or a URL.")
            return payload

        if qtype == "WiFi":
            ssid = self.form_widgets["ssid"].get().strip()
            password = self.form_widgets["password"].get().strip()
            security = self.form_widgets["security"].get()
            hidden = self.form_widgets["hidden"].get()
            if not ssid:
                raise ValueError("Please enter the WiFi SSID (network name).")
            return build_wifi_payload(ssid, password, security, hidden)

        if qtype == "Email":
            to = self.form_widgets["to"].get().strip()
            subject = self.form_widgets["subject"].get().strip()
            body = self._get_text_widget_value("body")
            if not to:
                raise ValueError("Please enter a recipient email address.")
            return build_email_payload(to, subject, body)

        if qtype == "Phone":
            number = self.form_widgets["number"].get().strip()
            if not number:
                raise ValueError("Please enter a phone number.")
            return build_phone_payload(number)

        if qtype == "SMS":
            number = self.form_widgets["number"].get().strip()
            message = self._get_text_widget_value("message")
            if not number:
                raise ValueError("Please enter a phone number.")
            return build_sms_payload(number, message)

        raise ValueError("Unknown QR type.")

    def _on_generate(self):
        try:
            payload = self._build_payload_from_form()
        except ValueError as e:
            messagebox.showwarning("Missing information", str(e))
            return

        try:
            img = make_qr_image(payload)
        except Exception as e:
            messagebox.showerror("Generation failed", f"Could not generate QR code:\n{e}")
            return

        self.current_payload = payload
        self.current_qr_type = self.type_var.get()
        self._show_preview(img)

    def _set_preview_placeholder(self):
        self.preview_label.configure(image=self._blank_image, text="No QR code yet\ngenerate or scan one",
                                      font=ctk.CTkFont(size=13), text_color=("#9294AB", "#797C93"))

    def _show_preview(self, pil_img: Image.Image):
        display_img = pil_img.copy()
        display_img.thumbnail((210, 210))
        self.current_preview_img = ctk.CTkImage(light_image=display_img, dark_image=display_img,
                                                  size=display_img.size)
        self.preview_label.configure(image=self.current_preview_img, text="")

    def _on_export(self):
        if not self.current_payload:
            messagebox.showinfo("Nothing to export", "Generate or select a QR code first.")
            return
        self._export_payload(self.current_payload, self.export_format_var.get())

    def _export_payload(self, payload, fmt):
        fmt = fmt.lower()
        ext_map = {"png": ".png", "jpg": ".jpg", "bmp": ".bmp",
                   "gif": ".gif", "svg": ".svg", "pdf": ".pdf"}
        ext = ext_map[fmt]
        filepath = filedialog.asksaveasfilename(
            defaultextension=ext,
            filetypes=[(fmt.upper(), f"*{ext}"), ("All files", "*.*")],
            initialfile=f"qrcode{ext}",
        )
        if not filepath:
            return
        try:
            export_qr(payload, filepath)
            messagebox.showinfo("Exported", f"QR code saved to:\n{filepath}")
        except Exception as e:
            messagebox.showerror("Export failed", str(e))

    def _on_save_generated(self):
        if not self.current_payload:
            messagebox.showinfo("Nothing to save", "Generate a QR code first.")
            return
        self.store.add("Generated", self.current_qr_type, self.current_payload)
        messagebox.showinfo("Saved", "QR code added to history.")

    # ======================================================================
    # SCAN PAGE
    # ======================================================================
    def _build_scan_page(self, parent):
        page = ctk.CTkFrame(parent, fg_color="transparent")

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.pack(fill="x", padx=30, pady=(28, 6))
        ctk.CTkLabel(header, text="Scan a QR Code", font=ctk.CTkFont(size=24, weight="bold")).pack(anchor="w")
        ctk.CTkLabel(
            header, text="Point your webcam at a QR code to decode it.",
            font=ctk.CTkFont(size=13), text_color=("#6B6D80", "#9496AC")
        ).pack(anchor="w")

        if not CAMERA_AVAILABLE:
            warning = ctk.CTkFrame(page, fg_color=("#FFF3E0", "#3A2E1A"), corner_radius=16)
            warning.pack(fill="x", padx=30, pady=20)
            ctk.CTkLabel(
                warning, text="⚠  Webcam scanning unavailable",
                font=ctk.CTkFont(size=15, weight="bold"), text_color=("#B45F06", AMBER)
            ).pack(anchor="w", padx=20, pady=(16, 4))
            ctk.CTkLabel(
                warning,
                text="Install 'opencv-python' and 'pyzbar' (see requirements.txt) and restart the app.",
                text_color=("#8A5A1E", "#E0B98A"), wraplength=600, justify="left"
            ).pack(anchor="w", padx=20, pady=(0, 16))
            return page

        content = ctk.CTkFrame(page, fg_color="transparent")
        content.pack(fill="both", expand=True, padx=30, pady=(6, 30))
        content.grid_columnconfigure(0, weight=3)
        content.grid_columnconfigure(1, weight=2)
        content.grid_rowconfigure(0, weight=1)

        camera_card = ctk.CTkFrame(content, fg_color="#101018", corner_radius=16)
        camera_card.grid(row=0, column=0, sticky="nsew", padx=(0, 15))
        self.camera_label = ctk.CTkLabel(
            camera_card, text="Camera stopped\nPress Start Camera",
            text_color="#8A8CA8", font=ctk.CTkFont(size=13)
        )
        self.camera_label.pack(expand=True, padx=20, pady=20)

        side_card = ctk.CTkFrame(content)
        side_card.grid(row=0, column=1, sticky="nsew", padx=(15, 0))

        btn_row = ctk.CTkFrame(side_card, fg_color="transparent")
        btn_row.pack(fill="x", padx=20, pady=(20, 10))
        self.start_btn = ctk.CTkButton(btn_row, text="▶  Start", fg_color=GREEN, hover_color=GREEN_HOVER,
                                        command=self._start_camera)
        self.start_btn.pack(side="left", expand=True, fill="x", padx=(0, 6))
        self.stop_btn = ctk.CTkButton(btn_row, text="■  Stop", fg_color=RED, hover_color=RED_HOVER,
                                       state="disabled", command=self._stop_camera)
        self.stop_btn.pack(side="left", expand=True, fill="x", padx=(6, 0))

        ctk.CTkLabel(side_card, text="Last scanned result", font=ctk.CTkFont(size=12, weight="bold")
                     ).pack(anchor="w", padx=20, pady=(14, 4))
        self.scan_result_var = tk.StringVar(value="(nothing scanned yet)")
        result_box = ctk.CTkFrame(side_card, fg_color=("#F5F6FC", "#262838"), corner_radius=12)
        result_box.pack(fill="x", padx=20)
        ctk.CTkLabel(result_box, textvariable=self.scan_result_var, wraplength=260,
                     justify="left", anchor="w").pack(fill="x", padx=14, pady=14)

        self.save_scan_btn = ctk.CTkButton(side_card, text="★  Save to History", state="disabled",
                                            command=self._save_scanned)
        self.save_scan_btn.pack(fill="x", padx=20, pady=20)

        return page

    def _start_camera(self):
        if self.camera_running:
            return
        self.cap = cv2.VideoCapture(0)
        if not self.cap.isOpened():
            messagebox.showerror("Camera error", "Could not access the webcam.")
            self.cap = None
            return
        self.camera_running = True
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self._camera_loop()

    def _stop_camera(self):
        self.camera_running = False
        if self.cap is not None:
            self.cap.release()
            self.cap = None
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self.camera_label.configure(image=self._blank_image, text="Camera stopped\nPress Start Camera",
                                     text_color="#8A8CA8")

    def _camera_loop(self):
        if not self.camera_running or self.cap is None:
            return
        ret, frame = self.cap.read()
        if ret:
            decoded_objects = pyzbar.decode(frame)
            for obj in decoded_objects:
                (x, y, w, h) = obj.rect
                cv2.rectangle(frame, (x, y), (x + w, y + h), (108, 92, 231), 3)
                try:
                    value = obj.data.decode("utf-8")
                except UnicodeDecodeError:
                    value = str(obj.data)
                now = time.time()
                if value != self.last_scanned_value or (now - self.last_scanned_time) > 3:
                    self.last_scanned_value = value
                    self.last_scanned_time = now
                    self.scan_result_var.set(value)
                    self.save_scan_btn.configure(state="normal")

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            img = Image.fromarray(rgb)
            img.thumbnail((480, 360))
            self.camera_preview_img = ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
            self.camera_label.configure(image=self.camera_preview_img, text="")

        self.after(30, self._camera_loop)

    def _save_scanned(self):
        if not self.last_scanned_value:
            return
        self.store.add("Scanned", "Scanned QR", self.last_scanned_value)
        messagebox.showinfo("Saved", "Scanned QR code added to history.")

    # ======================================================================
    # HISTORY PAGE
    # ======================================================================
    def _build_history_page(self, parent):
        page = ctk.CTkFrame(parent, fg_color="transparent")

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.pack(fill="x", padx=30, pady=(28, 6))
        ctk.CTkLabel(header, text="QR Code History", font=ctk.CTkFont(size=24, weight="bold")).pack(anchor="w")
        ctk.CTkLabel(
            header, text="Everything you've generated or scanned.",
            font=ctk.CTkFont(size=13), text_color=("#6B6D80", "#9496AC")
        ).pack(anchor="w")

        toolbar = ctk.CTkFrame(page, fg_color="transparent")
        toolbar.pack(fill="x", padx=30, pady=(10, 10))
        self.history_search_var = tk.StringVar()
        search_entry = ctk.CTkEntry(toolbar, textvariable=self.history_search_var,
                                     placeholder_text="🔍  Search history…")
        search_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))
        search_entry.bind("<KeyRelease>", lambda e: self._refresh_history())
        ctk.CTkButton(toolbar, text="Clear All", fg_color="transparent", border_width=2,
                      border_color=RED, text_color=(RED, "#F0846A"), hover_color=("#FDF0EE", "#2E211D"),
                      width=110, command=self._clear_history).pack(side="left")

        content = ctk.CTkFrame(page, fg_color="transparent")
        content.pack(fill="both", expand=True, padx=30, pady=(0, 30))
        content.grid_columnconfigure(0, weight=3)
        content.grid_columnconfigure(1, weight=2)
        content.grid_rowconfigure(0, weight=1)

        self.history_scroll = ctk.CTkScrollableFrame(content, fg_color=("#F5F6FC", "#1B1C28"), corner_radius=16)
        self.history_scroll.grid(row=0, column=0, sticky="nsew", padx=(0, 15))

        detail_card = ctk.CTkFrame(content)
        detail_card.grid(row=0, column=1, sticky="nsew", padx=(15, 0))

        ctk.CTkLabel(detail_card, text="Details", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=24, pady=(24, 10))
        self.history_preview_box = ctk.CTkFrame(detail_card, fg_color=("#F5F6FC", "#262838"), corner_radius=16, height=180)
        self.history_preview_box.pack(fill="x", padx=24, pady=(0, 16))
        self.history_preview_box.pack_propagate(False)
        self.history_preview_label = ctk.CTkLabel(self.history_preview_box, text="Select an item",
                                                    text_color=("#9294AB", "#797C93"))
        self.history_preview_label.pack(expand=True)

        ctk.CTkLabel(detail_card, text="Export as", font=ctk.CTkFont(size=12)).pack(anchor="w", padx=24)
        self.hist_export_format_var = tk.StringVar(value="PNG")
        ctk.CTkOptionMenu(detail_card, variable=self.hist_export_format_var,
                          values=["PNG", "JPG", "BMP", "GIF", "SVG", "PDF"]).pack(fill="x", padx=24, pady=(4, 14))

        ctk.CTkButton(detail_card, text="⬇  Export Selected", fg_color=GREEN, hover_color=GREEN_HOVER,
                      command=self._export_selected_history).pack(fill="x", padx=24, pady=(0, 8))
        ctk.CTkButton(detail_card, text="↻  Load into Generate", command=self._load_selected_into_generate
                      ).pack(fill="x", padx=24, pady=(0, 8))
        ctk.CTkButton(detail_card, text="🗑  Delete", fg_color="transparent", border_width=2,
                      border_color=RED, text_color=(RED, "#F0846A"), hover_color=("#FDF0EE", "#2E211D"),
                      command=self._delete_selected_history).pack(fill="x", padx=24, pady=(0, 24))

        return page

    def _refresh_history(self):
        for w in self.history_scroll.winfo_children():
            w.destroy()
        self.history_row_frames = {}

        query = self.history_search_var.get().strip().lower()
        records = self.store.all()
        if query:
            records = [r for r in records if query in r[3].lower() or query in r[4].lower() or query in r[2].lower()]

        if not records:
            ctk.CTkLabel(self.history_scroll, text="No history yet — generate or scan a QR code to get started.",
                         text_color=("#9294AB", "#797C93"), wraplength=380, justify="left"
                         ).pack(padx=16, pady=20, anchor="w")
            self._clear_history_preview()
            return

        for rec in records:
            self._add_history_row(rec)

        if self.selected_history_id not in {r[0] for r in records}:
            self.selected_history_id = None
            self._clear_history_preview()

    def _add_history_row(self, rec):
        row_id, ts, source, qtype, content = rec
        preview_text = (content[:70] + "…") if len(content) > 70 else content
        dot_color = TYPE_DOT_COLORS.get(qtype, VIOLET)

        row = ctk.CTkFrame(self.history_scroll, corner_radius=12,
                            fg_color=("#FFFFFF", "#262838"))
        row.pack(fill="x", padx=8, pady=6)

        top = ctk.CTkFrame(row, fg_color="transparent")
        top.pack(fill="x", padx=14, pady=(10, 2))
        ctk.CTkLabel(top, text="●", text_color=dot_color, font=ctk.CTkFont(size=14)).pack(side="left")
        ctk.CTkLabel(top, text=f" {qtype}  ·  {source}", font=ctk.CTkFont(size=12, weight="bold")
                     ).pack(side="left")
        ctk.CTkLabel(top, text=ts, font=ctk.CTkFont(size=11),
                     text_color=("#9294AB", "#797C93")).pack(side="right")

        ctk.CTkLabel(row, text=preview_text, anchor="w", justify="left",
                     font=ctk.CTkFont(size=12), text_color=("#4B4D5E", "#C4C6D6")
                     ).pack(fill="x", padx=14, pady=(0, 10))

        widgets_to_bind = [row, top] + list(top.winfo_children()) + [row.winfo_children()[-1]]
        for w in widgets_to_bind:
            w.bind("<Button-1>", lambda e, rid=row_id: self._select_history_row(rid))

        self.history_row_frames[row_id] = row
        if row_id == self.selected_history_id:
            row.configure(fg_color=("#EDE9FE", "#332B66"))

    def _select_history_row(self, row_id):
        self.selected_history_id = row_id
        for rid, frame in self.history_row_frames.items():
            frame.configure(fg_color=("#EDE9FE", "#332B66") if rid == row_id else ("#FFFFFF", "#262838"))

        rec = self._get_selected_record()
        if not rec:
            return
        _, _, _, _, content = rec
        try:
            img = make_qr_image(content)
            disp = img.copy()
            disp.thumbnail((150, 150))
            self.history_preview_img = ctk.CTkImage(light_image=disp, dark_image=disp, size=disp.size)
            self.history_preview_label.configure(image=self.history_preview_img, text="")
        except Exception:
            self._clear_history_preview("Preview unavailable")

    def _clear_history_preview(self, text="Select an item"):
        self.history_preview_label.configure(image=self._blank_image, text=text, text_color=("#9294AB", "#797C93"))

    def _get_selected_record(self):
        if self.selected_history_id is None:
            return None
        for rec in self.store.all():
            if rec[0] == self.selected_history_id:
                return rec
        return None

    def _export_selected_history(self):
        rec = self._get_selected_record()
        if not rec:
            messagebox.showinfo("No selection", "Select a history item first.")
            return
        _, _, _, _, content = rec
        self._export_payload(content, self.hist_export_format_var.get())

    def _load_selected_into_generate(self):
        rec = self._get_selected_record()
        if not rec:
            messagebox.showinfo("No selection", "Select a history item first.")
            return
        _, _, _, qtype, content = rec
        self.current_payload = content
        self.current_qr_type = qtype
        img = make_qr_image(content)
        self._select_nav("generate")
        self._show_preview(img)

    def _delete_selected_history(self):
        rec = self._get_selected_record()
        if not rec:
            messagebox.showinfo("No selection", "Select a history item first.")
            return
        if messagebox.askyesno("Delete", "Delete this history entry?"):
            self.store.delete(rec[0])
            self.selected_history_id = None
            self._refresh_history()
            self._clear_history_preview()

    def _clear_history(self):
        if messagebox.askyesno("Clear history", "Delete ALL history entries? This cannot be undone."):
            self.store.clear()
            self.selected_history_id = None
            self._refresh_history()
            self._clear_history_preview()

    def on_close(self):
        if self.camera_running:
            self._stop_camera()
        self.destroy()


def main():
    ctk.set_appearance_mode("system")
    ctk.set_default_color_theme(THEME_PATH)
    app = QRStudioApp()
    app.mainloop()


if __name__ == "__main__":
    main()