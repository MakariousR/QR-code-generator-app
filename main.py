"""
QR Code Studio
A desktop app to generate QR codes (text, URL, WiFi, email, phone, SMS),
scan QR codes via webcam, keep a history of everything, and export
QR images in multiple formats (PNG, JPG, BMP, SVG).

Run with:  python main.py
Dependencies: qrcode, Pillow, opencv-python, pyzbar  (see requirements.txt)
"""

import io
import os
import sqlite3
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import ttk, messagebox, filedialog

import qrcode
import qrcode.image.svg
from PIL import Image, ImageTk

try:
    import cv2
    from pyzbar import pyzbar
    CAMERA_AVAILABLE = True
except Exception:
    CAMERA_AVAILABLE = False


DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qr_history.db")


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
class QRStudioApp:
    def __init__(self, root):
        self.root = root
        self.root.title("QR Code Studio")
        self.root.geometry("880x640")
        self.root.minsize(760, 560)

        self.store = HistoryStore()

        self.current_payload = None        # payload string behind the currently shown preview
        self.current_qr_type = "Text/URL"
        self.current_preview_img = None     # PhotoImage kept alive

        # camera state
        self.cap = None
        self.camera_running = False
        self.last_scanned_value = None
        self.last_scanned_time = 0

        self._build_style()
        self._build_layout()
        self._refresh_history()

    # ---------------------------------------------------------- styling ---
    def _build_style(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TNotebook.Tab", padding=(16, 8), font=("Segoe UI", 10))
        style.configure("TButton", padding=6)
        style.configure("Accent.TButton", padding=8, font=("Segoe UI", 10, "bold"))
        style.configure("Header.TLabel", font=("Segoe UI", 14, "bold"))

    # ----------------------------------------------------------- layout ---
    def _build_layout(self):
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill="both", expand=True, padx=10, pady=10)

        self.generate_tab = ttk.Frame(notebook)
        self.scan_tab = ttk.Frame(notebook)
        self.history_tab = ttk.Frame(notebook)

        notebook.add(self.generate_tab, text="  Generate  ")
        notebook.add(self.scan_tab, text="  Scan  ")
        notebook.add(self.history_tab, text="  History  ")

        self.notebook = notebook
        notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        self._build_generate_tab()
        self._build_scan_tab()
        self._build_history_tab()

    def _on_tab_changed(self, event):
        tab_text = self.notebook.tab(self.notebook.select(), "text").strip()
        if tab_text != "Scan" and self.camera_running:
            self._stop_camera()

    # ======================================================================
    # GENERATE TAB
    # ======================================================================
    def _build_generate_tab(self):
        outer = ttk.Frame(self.generate_tab, padding=15)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.columnconfigure(1, weight=1)

        left = ttk.Frame(outer)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 20))
        right = ttk.Frame(outer)
        right.grid(row=0, column=1, sticky="n")

        ttk.Label(left, text="Create a QR Code", style="Header.TLabel").pack(anchor="w", pady=(0, 10))

        type_row = ttk.Frame(left)
        type_row.pack(fill="x", pady=5)
        ttk.Label(type_row, text="Type:").pack(side="left")
        self.type_var = tk.StringVar(value="Text/URL")
        type_combo = ttk.Combobox(
            type_row, textvariable=self.type_var, state="readonly",
            values=["Text/URL", "WiFi", "Email", "Phone", "SMS"], width=20
        )
        type_combo.pack(side="left", padx=10)
        type_combo.bind("<<ComboboxSelected>>", lambda e: self._render_form_fields())

        self.form_frame = ttk.Frame(left)
        self.form_frame.pack(fill="x", pady=10)
        self.form_widgets = {}
        self._render_form_fields()

        btn_row = ttk.Frame(left)
        btn_row.pack(fill="x", pady=15)
        ttk.Button(btn_row, text="Generate QR Code", style="Accent.TButton",
                   command=self._on_generate).pack(side="left")

        # --- preview / export panel ---
        ttk.Label(right, text="Preview", style="Header.TLabel").pack(anchor="w")
        self.preview_label = ttk.Label(right, relief="solid", borderwidth=1,
                                        width=32, anchor="center")
        self.preview_label.pack(pady=10, ipadx=10, ipady=10)
        self._set_preview_placeholder()

        export_row = ttk.Frame(right)
        export_row.pack(fill="x", pady=(5, 0))
        ttk.Label(export_row, text="Export as:").grid(row=0, column=0, sticky="w", pady=3)
        self.export_format_var = tk.StringVar(value="PNG")
        ttk.Combobox(export_row, textvariable=self.export_format_var, state="readonly",
                     values=["PNG", "JPG", "BMP", "GIF", "SVG", "PDF"], width=10
                     ).grid(row=0, column=1, padx=6)
        ttk.Button(export_row, text="Export Image", command=self._on_export
                   ).grid(row=1, column=0, columnspan=2, sticky="ew", pady=8)
        ttk.Button(export_row, text="Save to History", command=self._on_save_generated
                   ).grid(row=2, column=0, columnspan=2, sticky="ew")

    def _render_form_fields(self):
        for w in self.form_frame.winfo_children():
            w.destroy()
        self.form_widgets = {}
        qtype = self.type_var.get()

        def add_field(label, key, show=None):
            row = ttk.Frame(self.form_frame)
            row.pack(fill="x", pady=4)
            ttk.Label(row, text=label, width=14).pack(side="left")
            var = tk.StringVar()
            entry = ttk.Entry(row, textvariable=var, show=show)
            entry.pack(side="left", fill="x", expand=True)
            self.form_widgets[key] = var
            return var

        if qtype == "Text/URL":
            row = ttk.Frame(self.form_frame)
            row.pack(fill="x", pady=4)
            ttk.Label(row, text="Text / URL:").pack(anchor="w")
            text = tk.Text(self.form_frame, height=5, wrap="word")
            text.pack(fill="x", pady=4)
            self.form_widgets["text"] = text

        elif qtype == "WiFi":
            add_field("SSID:", "ssid")
            add_field("Password:", "password", show="*")
            row = ttk.Frame(self.form_frame)
            row.pack(fill="x", pady=4)
            ttk.Label(row, text="Security:", width=14).pack(side="left")
            sec_var = tk.StringVar(value="WPA")
            ttk.Combobox(row, textvariable=sec_var, state="readonly",
                         values=["WPA", "WEP", "nopass"], width=10).pack(side="left")
            self.form_widgets["security"] = sec_var
            hidden_var = tk.BooleanVar(value=False)
            ttk.Checkbutton(self.form_frame, text="Hidden network", variable=hidden_var
                             ).pack(anchor="w", pady=4)
            self.form_widgets["hidden"] = hidden_var

        elif qtype == "Email":
            add_field("To:", "to")
            add_field("Subject:", "subject")
            row = ttk.Frame(self.form_frame)
            row.pack(fill="x", pady=4)
            ttk.Label(row, text="Body:").pack(anchor="w")
            text = tk.Text(self.form_frame, height=4, wrap="word")
            text.pack(fill="x", pady=4)
            self.form_widgets["body"] = text

        elif qtype == "Phone":
            add_field("Phone number:", "number")

        elif qtype == "SMS":
            add_field("Phone number:", "number")
            row = ttk.Frame(self.form_frame)
            row.pack(fill="x", pady=4)
            ttk.Label(row, text="Message:").pack(anchor="w")
            text = tk.Text(self.form_frame, height=3, wrap="word")
            text.pack(fill="x", pady=4)
            self.form_widgets["message"] = text

    def _get_text_widget_value(self, key):
        widget = self.form_widgets.get(key)
        if isinstance(widget, tk.Text):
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
        self.preview_label.configure(image="", text="No QR code yet\ngenerate or scan one",
                                      font=("Segoe UI", 10), foreground="#888")

    def _show_preview(self, pil_img: Image.Image):
        display_img = pil_img.copy()
        display_img.thumbnail((260, 260))
        self.current_preview_img = ImageTk.PhotoImage(display_img)
        self.preview_label.configure(image=self.current_preview_img, text="")

    def _on_export(self):
        if not self.current_payload:
            messagebox.showinfo("Nothing to export", "Generate or select a QR code first.")
            return
        fmt = self.export_format_var.get().lower()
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
            export_qr(self.current_payload, filepath)
            messagebox.showinfo("Exported", f"QR code saved to:\n{filepath}")
        except Exception as e:
            messagebox.showerror("Export failed", str(e))

    def _on_save_generated(self):
        if not self.current_payload:
            messagebox.showinfo("Nothing to save", "Generate a QR code first.")
            return
        self.store.add("Generated", self.current_qr_type, self.current_payload)
        self._refresh_history()
        messagebox.showinfo("Saved", "QR code added to history.")

    # ======================================================================
    # SCAN TAB
    # ======================================================================
    def _build_scan_tab(self):
        outer = ttk.Frame(self.scan_tab, padding=15)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text="Scan a QR Code from Webcam", style="Header.TLabel").pack(anchor="w")

        if not CAMERA_AVAILABLE:
            ttk.Label(
                outer,
                text=("Webcam scanning requires 'opencv-python' and 'pyzbar'.\n"
                      "Install them (see requirements.txt) and restart the app."),
                foreground="#b00020", wraplength=600, justify="left"
            ).pack(anchor="w", pady=20)
            return

        content = ttk.Frame(outer)
        content.pack(fill="both", expand=True, pady=10)

        self.camera_label = ttk.Label(content, relief="solid", borderwidth=1,
                                       background="#222", anchor="center")
        self.camera_label.pack(side="left", padx=(0, 20))
        self.camera_label.configure(width=60)

        side = ttk.Frame(content)
        side.pack(side="left", fill="y")

        btn_row = ttk.Frame(side)
        btn_row.pack(fill="x", pady=5)
        self.start_btn = ttk.Button(btn_row, text="Start Camera", command=self._start_camera)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(btn_row, text="Stop Camera", command=self._stop_camera, state="disabled")
        self.stop_btn.pack(side="left", padx=6)

        ttk.Label(side, text="Last scanned result:").pack(anchor="w", pady=(15, 3))
        self.scan_result_var = tk.StringVar(value="(nothing scanned yet)")
        result_box = ttk.Label(side, textvariable=self.scan_result_var, wraplength=280,
                                relief="solid", borderwidth=1, padding=8, justify="left")
        result_box.pack(anchor="w", fill="x")

        self.save_scan_btn = ttk.Button(side, text="Save to History", command=self._save_scanned,
                                         state="disabled")
        self.save_scan_btn.pack(anchor="w", pady=10, fill="x")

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
        self.camera_label.configure(image="", text="Camera stopped", background="#222",
                                     foreground="white")

    def _camera_loop(self):
        if not self.camera_running or self.cap is None:
            return
        ret, frame = self.cap.read()
        if ret:
            decoded_objects = pyzbar.decode(frame)
            for obj in decoded_objects:
                (x, y, w, h) = obj.rect
                cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 3)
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
            photo = ImageTk.PhotoImage(img)
            self.camera_label.imgtk = photo  # keep reference
            self.camera_label.configure(image=photo)

        self.root.after(30, self._camera_loop)

    def _save_scanned(self):
        if not self.last_scanned_value:
            return
        self.store.add("Scanned", "Scanned QR", self.last_scanned_value)
        self._refresh_history()
        messagebox.showinfo("Saved", "Scanned QR code added to history.")

    # ======================================================================
    # HISTORY TAB
    # ======================================================================
    def _build_history_tab(self):
        outer = ttk.Frame(self.history_tab, padding=15)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text="QR Code History", style="Header.TLabel").pack(anchor="w")

        content = ttk.Frame(outer)
        content.pack(fill="both", expand=True, pady=10)

        columns = ("id", "timestamp", "source", "type", "content")
        self.tree = ttk.Treeview(content, columns=columns, show="headings", selectmode="browse")
        headings = {"id": "ID", "timestamp": "Date/Time", "source": "Source",
                    "type": "Type", "content": "Content"}
        widths = {"id": 40, "timestamp": 140, "source": 90, "type": 90, "content": 320}
        for col in columns:
            self.tree.heading(col, text=headings[col])
            self.tree.column(col, width=widths[col], anchor="w")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_history_select)

        scrollbar = ttk.Scrollbar(content, orient="vertical", command=self.tree.yview)
        scrollbar.pack(side="left", fill="y")
        self.tree.configure(yscrollcommand=scrollbar.set)

        side = ttk.Frame(content)
        side.pack(side="left", fill="y", padx=(15, 0))

        self.history_preview_label = ttk.Label(side, relief="solid", borderwidth=1,
                                                 width=24, anchor="center")
        self.history_preview_label.pack(pady=5, ipadx=10, ipady=10)

        ttk.Label(side, text="Export as:").pack(anchor="w", pady=(10, 0))
        self.hist_export_format_var = tk.StringVar(value="PNG")
        ttk.Combobox(side, textvariable=self.hist_export_format_var, state="readonly",
                     values=["PNG", "JPG", "BMP", "GIF", "SVG", "PDF"], width=10
                     ).pack(anchor="w", pady=3)
        ttk.Button(side, text="Export Selected", command=self._export_selected_history
                   ).pack(fill="x", pady=3)
        ttk.Button(side, text="Load into Generate Tab", command=self._load_selected_into_generate
                   ).pack(fill="x", pady=3)
        ttk.Button(side, text="Delete Selected", command=self._delete_selected_history
                   ).pack(fill="x", pady=3)
        ttk.Button(side, text="Clear All History", command=self._clear_history
                   ).pack(fill="x", pady=(15, 3))

    def _refresh_history(self):
        for row in self.tree.get_children():
            self.tree.delete(row)
        for rec in self.store.all():
            row_id, ts, source, qtype, content = rec
            preview = (content[:60] + "…") if len(content) > 60 else content
            self.tree.insert("", "end", iid=str(row_id), values=(row_id, ts, source, qtype, preview))

    def _get_selected_record(self):
        sel = self.tree.selection()
        if not sel:
            return None
        row_id = int(sel[0])
        for rec in self.store.all():
            if rec[0] == row_id:
                return rec
        return None

    def _on_history_select(self, event):
        rec = self._get_selected_record()
        if not rec:
            return
        _, _, _, _, content = rec
        try:
            img = make_qr_image(content)
            disp = img.copy()
            disp.thumbnail((200, 200))
            photo = ImageTk.PhotoImage(disp)
            self.history_preview_label.imgtk = photo
            self.history_preview_label.configure(image=photo, text="")
        except Exception:
            self.history_preview_label.configure(image="", text="Preview unavailable")

    def _export_selected_history(self):
        rec = self._get_selected_record()
        if not rec:
            messagebox.showinfo("No selection", "Select a history item first.")
            return
        _, _, _, _, content = rec
        fmt = self.hist_export_format_var.get().lower()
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
            export_qr(content, filepath)
            messagebox.showinfo("Exported", f"QR code saved to:\n{filepath}")
        except Exception as e:
            messagebox.showerror("Export failed", str(e))

    def _load_selected_into_generate(self):
        rec = self._get_selected_record()
        if not rec:
            messagebox.showinfo("No selection", "Select a history item first.")
            return
        _, _, _, qtype, content = rec
        self.current_payload = content
        self.current_qr_type = qtype
        img = make_qr_image(content)
        self.notebook.select(self.generate_tab)
        self._show_preview(img)

    def _delete_selected_history(self):
        rec = self._get_selected_record()
        if not rec:
            messagebox.showinfo("No selection", "Select a history item first.")
            return
        if messagebox.askyesno("Delete", "Delete this history entry?"):
            self.store.delete(rec[0])
            self._refresh_history()
            self.history_preview_label.configure(image="", text="")

    def _clear_history(self):
        if messagebox.askyesno("Clear history", "Delete ALL history entries? This cannot be undone."):
            self.store.clear()
            self._refresh_history()
            self.history_preview_label.configure(image="", text="")

    def on_close(self):
        if self.camera_running:
            self._stop_camera()
        self.root.destroy()


def main():
    root = tk.Tk()
    app = QRStudioApp(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()


if __name__ == "__main__":
    main()