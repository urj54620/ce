"""
pdf_column_splitter.py
======================
Standalone desktop app — splits scanned two-column or three-column exam PDFs
into ordered column images and produces a column_arranged.pdf.

Features:
  - 2-column or 3-column split
  - Header crop (remove top N% of each page)
  - Footer crop (remove bottom N% of each page)
  - DPI selector (150 / 200 / 300)
  - Deskew toggle
  - Browse for PDF or output folder
  - Live per-page progress log
  - Opens output folder when done

To build a standalone .exe (Windows):
    pip install pyinstaller
    pyinstaller --onefile --windowed --name "PDF Column Splitter" pdf_column_splitter.py

Dependencies:
    pip install pdf2image pillow opencv-python-headless numpy scipy img2pdf
    System: poppler-utils must be on PATH (download from https://github.com/oschwartz10612/poppler-windows/releases)
"""

import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk
import os
import sys
import subprocess
from pathlib import Path

# ── Heavy imports (deferred to avoid slow startup) ──────────
_imports_ok = True
_import_error = ""
try:
    import cv2
    import img2pdf
    import numpy as np
    from pdf2image import convert_from_path
    from PIL import Image
    from scipy.ndimage import uniform_filter1d
    from scipy.signal import find_peaks
except ImportError as e:
    _imports_ok = False
    _import_error = str(e)


# ─────────────────────────────────────────────────────────────
# IMAGE PROCESSING CORE
# ─────────────────────────────────────────────────────────────

def detect_skew_angle(gray):
    _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    edges = cv2.Canny(thresh, 50, 150, apertureSize=3)
    lines = cv2.HoughLines(edges, 1, np.pi / 180, threshold=150)
    if lines is None:
        return 0.0
    angles = []
    for line in lines:
        rho, theta = line[0]
        angle = np.degrees(theta) - 90
        if abs(angle) < 10:
            angles.append(angle)
    if len(angles) < 5:
        return 0.0
    median_angle = float(np.median(angles))
    return 0.0 if abs(median_angle) < 0.3 else median_angle


def deskew(img_rgb, angle):
    if angle == 0.0:
        return img_rgb
    h, w = img_rgb.shape[:2]
    centre = (w / 2, h / 2)
    M = cv2.getRotationMatrix2D(centre, angle, 1.0)
    cos_a = abs(M[0, 0])
    sin_a = abs(M[0, 1])
    new_w = int(h * sin_a + w * cos_a)
    new_h = int(h * cos_a + w * sin_a)
    M[0, 2] += (new_w - w) / 2
    M[1, 2] += (new_h - h) / 2
    return cv2.warpAffine(img_rgb, M, (new_w, new_h),
                          flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_CONSTANT,
                          borderValue=(255, 255, 255))


def _detect_rule_line(gray, x1_pct=0.30, x2_pct=0.70):
    h, w = gray.shape
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    x1, x2 = int(w * x1_pct), int(w * x2_pct)
    for pct in [0.08, 0.05, 0.12, 0.15]:
        kernel_h = int(h * pct)
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, kernel_h))
        vertical = cv2.erode(binary, kernel, iterations=1)
        mid_sum = vertical[:, x1:x2].sum(axis=0).astype(float)
        if mid_sum.max() == 0:
            continue
        peaks, _ = find_peaks(mid_sum, height=mid_sum.max() * 0.25, distance=20)
        if len(peaks) == 0:
            continue
        centre_rel = (x2 - x1) // 2
        best = peaks[np.argmin(np.abs(peaks - centre_rel))]
        return x1 + int(best)
    return None


def _detect_brightness_valley(gray, x1_pct=0.30, x2_pct=0.70):
    h, w = gray.shape
    x1, x2 = int(w * x1_pct), int(w * x2_pct)
    roi = gray[int(h * 0.10): int(h * 0.90), x1:x2]
    dark = (roi < 128).astype(np.float32)
    col_density = dark.sum(axis=0)
    smoothed = uniform_filter1d(col_density, size=30)
    valley_rel = int(np.argmin(smoothed))
    return x1 + valley_rel


def detect_gutter_2col(gray):
    """Detect single gutter for 2-column split."""
    h, w = gray.shape
    x_lo, x_hi = int(w * 0.42), int(w * 0.56)
    rule_x = _detect_rule_line(gray)
    if rule_x is not None and x_lo <= rule_x <= x_hi:
        return rule_x, "rule_line"
    valley_x = _detect_brightness_valley(gray)
    return valley_x, "brightness_valley"


def detect_gutters_3col(gray):
    """
    Detect two gutters for 3-column split.
    Searches for the left gutter in the 25-42% range and right gutter in 58-75% range.
    Falls back to equal thirds if rule lines not found.
    """
    h, w = gray.shape

    # Left gutter: search in 25-42% of page width
    left_rule = _detect_rule_line(gray, x1_pct=0.22, x2_pct=0.42)
    left_valley = _detect_brightness_valley(gray, x1_pct=0.22, x2_pct=0.42)
    left_x = left_rule if (left_rule and int(w*0.22) <= left_rule <= int(w*0.42)) else left_valley

    # Right gutter: search in 58-78% of page width
    right_rule = _detect_rule_line(gray, x1_pct=0.58, x2_pct=0.78)
    right_valley = _detect_brightness_valley(gray, x1_pct=0.58, x2_pct=0.78)
    right_x = right_rule if (right_rule and int(w*0.58) <= right_rule <= int(w*0.78)) else right_valley

    # Sanity: fallback to equal thirds
    if not (int(w*0.20) <= left_x <= int(w*0.45)):
        left_x = w // 3
    if not (int(w*0.55) <= right_x <= int(w*0.80)):
        right_x = (w * 2) // 3

    return left_x, right_x


def crop_header_footer(img_rgb, header_pct, footer_pct):
    """Crop top (header) and bottom (footer) from image."""
    h, w = img_rgb.shape[:2]
    top    = int(h * header_pct / 100)
    bottom = int(h * (1 - footer_pct / 100))
    return img_rgb[top:bottom, :, :]


def split_2col(img_rgb, gutter_x, overlap=3):
    h, w = img_rgb.shape[:2]
    left  = img_rgb[:, :min(w, gutter_x + overlap), :]
    right = img_rgb[:, max(0, gutter_x - overlap):, :]
    return [left, right]


def split_3col(img_rgb, left_x, right_x, overlap=3):
    h, w = img_rgb.shape[:2]
    col1 = img_rgb[:, :min(w, left_x + overlap), :]
    col2 = img_rgb[:, max(0, left_x - overlap): min(w, right_x + overlap), :]
    col3 = img_rgb[:, max(0, right_x - overlap):, :]
    return [col1, col2, col3]


# ─────────────────────────────────────────────────────────────
# MAIN PROCESSING FUNCTION
# ─────────────────────────────────────────────────────────────

def process_pdf(pdf_path, output_dir, dpi, columns, do_deskew,
                header_pct, footer_pct, log_fn, progress_fn):
    """
    Core processing. Calls log_fn(msg) for progress text and
    progress_fn(value, max) to update progress bar.
    Raises exceptions on error (caught by caller).
    """
    pdf_path  = Path(pdf_path)
    out_dir   = Path(output_dir) / pdf_path.stem
    out_dir.mkdir(parents=True, exist_ok=True)

    log_fn(f"Processing: {pdf_path.name}")
    log_fn(f"Output    : {out_dir}")
    log_fn(f"Settings  : {columns}-column | DPI={dpi} | "
           f"Deskew={'on' if do_deskew else 'off'} | "
           f"Header={header_pct}% | Footer={footer_pct}%")
    log_fn("")

    log_fn(f"Rendering PDF at {dpi} DPI ...")
    pages = convert_from_path(str(pdf_path), dpi=dpi)
    log_fn(f"  {len(pages)} pages rendered.")
    log_fn("")

    progress_fn(0, len(pages))
    column_image_paths = []
    col_labels = ["L", "M", "R"] if columns == 3 else ["L", "R"]

    for page_idx, pil_page in enumerate(pages):
        page_num = page_idx + 1
        img  = np.array(pil_page)
        gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)

        # Deskew
        if do_deskew:
            angle = detect_skew_angle(gray)
            if abs(angle) >= 0.3:
                log_fn(f"  Page {page_num:2d}: deskew {angle:+.1f}°", end="")
                img  = deskew(img, angle)
                gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
            else:
                log_fn(f"  Page {page_num:2d}: skew negligible ({angle:+.1f}°)", end="")
        else:
            log_fn(f"  Page {page_num:2d}:", end="")

        # Header/footer crop
        if header_pct > 0 or footer_pct > 0:
            img  = crop_header_footer(img, header_pct, footer_pct)
            gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)

        # Gutter detection + split
        if columns == 2:
            gutter_x, method = detect_gutter_2col(gray)
            h, w = gray.shape
            log_fn(f"  |  gutter x={gutter_x} ({gutter_x/w*100:.1f}%)  [{method}]")
            col_imgs = split_2col(img, gutter_x)
        else:
            left_x, right_x = detect_gutters_3col(gray)
            h, w = gray.shape
            log_fn(f"  |  gutters x={left_x} ({left_x/w*100:.1f}%), "
                   f"x={right_x} ({right_x/w*100:.1f}%)")
            col_imgs = split_3col(img, left_x, right_x)

        # Save column images
        for label, col_img in zip(col_labels, col_imgs):
            out_path = out_dir / f"page_{page_num:02d}_{label}.png"
            Image.fromarray(col_img).save(str(out_path), dpi=(dpi, dpi))
            column_image_paths.append(out_path)

        progress_fn(page_num, len(pages))

    # Build output PDF
    arranged_pdf = out_dir / "column_arranged.pdf"
    log_fn(f"\nBuilding column_arranged.pdf ({len(column_image_paths)} images) ...")
    with open(str(arranged_pdf), "wb") as f:
        f.write(img2pdf.convert([str(p) for p in column_image_paths]))

    log_fn(f"\n✅  Done!  {len(column_image_paths)} column images  →  {arranged_pdf.name}")
    return arranged_pdf


# ─────────────────────────────────────────────────────────────
# GUI
# ─────────────────────────────────────────────────────────────

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("PDF Column Splitter")
        self.resizable(True, True)
        self.minsize(580, 620)
        self.configure(bg="#1e1e2e")

        # Fonts & colours
        self.BG       = "#1e1e2e"
        self.PANEL    = "#2a2a3e"
        self.ACCENT   = "#7c6af7"
        self.ACCENT2  = "#5a9cf8"
        self.FG       = "#e0e0f0"
        self.FG_DIM   = "#888899"
        self.SUCCESS  = "#50fa7b"
        self.WARN     = "#ffb86c"
        self.ERROR    = "#ff5555"
        self.FONT     = ("Segoe UI", 10)
        self.FONT_SM  = ("Segoe UI", 9)
        self.FONT_H   = ("Segoe UI Semibold", 11)
        self.MONO     = ("Consolas", 9)

        # State
        self.pdf_path    = tk.StringVar()
        self.output_dir  = tk.StringVar()
        self.dpi_var     = tk.IntVar(value=300)
        self.columns_var = tk.IntVar(value=2)
        self.deskew_var  = tk.BooleanVar(value=True)
        self.header_var  = tk.DoubleVar(value=0.0)
        self.footer_var  = tk.DoubleVar(value=0.0)

        self._build_ui()

        if not _imports_ok:
            self._log(f"⚠  Missing dependency: {_import_error}", color=self.ERROR)
            self._log("Run: pip install pdf2image pillow opencv-python-headless numpy scipy img2pdf",
                      color=self.WARN)

    # ── UI builder ────────────────────────────────────────────

    def _build_ui(self):
        pad = dict(padx=14, pady=6)

        # ── Header ───────────────────────────────────────────
        hdr = tk.Frame(self, bg=self.ACCENT, height=4)
        hdr.pack(fill="x")

        title_frame = tk.Frame(self, bg=self.BG)
        title_frame.pack(fill="x", padx=16, pady=(12, 4))
        tk.Label(title_frame, text="PDF Column Splitter",
                 font=("Segoe UI Semibold", 16), bg=self.BG, fg=self.FG).pack(side="left")
        tk.Label(title_frame, text="v1.0",
                 font=self.FONT_SM, bg=self.BG, fg=self.FG_DIM).pack(side="left", padx=(8,0))

        # ── File selection ───────────────────────────────────
        self._section("Input PDF")
        f = tk.Frame(self, bg=self.BG)
        f.pack(fill="x", **pad)
        self._entry(f, self.pdf_path, "Select a PDF file...").pack(side="left", fill="x", expand=True)
        self._btn(f, "Browse…", self._browse_pdf).pack(side="left", padx=(6,0))

        # ── Output folder ────────────────────────────────────
        self._section("Output Folder")
        f2 = tk.Frame(self, bg=self.BG)
        f2.pack(fill="x", **pad)
        self._entry(f2, self.output_dir, "Same folder as PDF (default)").pack(side="left", fill="x", expand=True)
        self._btn(f2, "Browse…", self._browse_output).pack(side="left", padx=(6,0))

        # ── Options panel ────────────────────────────────────
        self._section("Options")
        opts = tk.Frame(self, bg=self.PANEL, relief="flat")
        opts.pack(fill="x", padx=14, pady=4)

        # Row 1: Columns + DPI
        row1 = tk.Frame(opts, bg=self.PANEL)
        row1.pack(fill="x", padx=10, pady=(10,4))

        tk.Label(row1, text="Columns:", font=self.FONT, bg=self.PANEL, fg=self.FG,
                 width=10, anchor="w").pack(side="left")
        for val, label in [(2, "2 columns"), (3, "3 columns")]:
            tk.Radiobutton(row1, text=label, variable=self.columns_var, value=val,
                           bg=self.PANEL, fg=self.FG, selectcolor=self.ACCENT,
                           activebackground=self.PANEL, activeforeground=self.FG,
                           font=self.FONT).pack(side="left", padx=(0, 16))

        tk.Label(row1, text="DPI:", font=self.FONT, bg=self.PANEL, fg=self.FG,
                 width=5, anchor="w").pack(side="left", padx=(16,0))
        for val in [150, 200, 300]:
            tk.Radiobutton(row1, text=str(val), variable=self.dpi_var, value=val,
                           bg=self.PANEL, fg=self.FG, selectcolor=self.ACCENT,
                           activebackground=self.PANEL, activeforeground=self.FG,
                           font=self.FONT).pack(side="left", padx=(0, 8))

        # Row 2: Deskew
        row2 = tk.Frame(opts, bg=self.PANEL)
        row2.pack(fill="x", padx=10, pady=4)
        tk.Checkbutton(row2, text="Auto-deskew (correct scan tilt)",
                       variable=self.deskew_var,
                       bg=self.PANEL, fg=self.FG, selectcolor=self.ACCENT,
                       activebackground=self.PANEL, activeforeground=self.FG,
                       font=self.FONT).pack(side="left")

        # Row 3: Header crop
        row3 = tk.Frame(opts, bg=self.PANEL)
        row3.pack(fill="x", padx=10, pady=4)
        tk.Label(row3, text="Remove header:", font=self.FONT, bg=self.PANEL,
                 fg=self.FG, width=16, anchor="w").pack(side="left")
        self._slider(row3, self.header_var, 0, 20)
        self._pct_label(row3, self.header_var)

        # Row 4: Footer crop
        row4 = tk.Frame(opts, bg=self.PANEL)
        row4.pack(fill="x", padx=10, pady=(4, 10))
        tk.Label(row4, text="Remove footer:", font=self.FONT, bg=self.PANEL,
                 fg=self.FG, width=16, anchor="w").pack(side="left")
        self._slider(row4, self.footer_var, 0, 20)
        self._pct_label(row4, self.footer_var)

        # ── Action button ────────────────────────────────────
        btn_frame = tk.Frame(self, bg=self.BG)
        btn_frame.pack(pady=(10, 4))
        self.run_btn = tk.Button(
            btn_frame, text="▶  Split PDF",
            font=("Segoe UI Semibold", 12),
            bg=self.ACCENT, fg="white",
            activebackground="#6a5ae0", activeforeground="white",
            relief="flat", padx=28, pady=8,
            cursor="hand2",
            command=self._run
        )
        self.run_btn.pack()

        # ── Progress bar ─────────────────────────────────────
        self.progress = ttk.Progressbar(self, mode="determinate", length=400)
        style = ttk.Style()
        style.theme_use("default")
        style.configure("TProgressbar", troughcolor=self.PANEL,
                        background=self.ACCENT, thickness=6)
        self.progress.pack(pady=(6, 2))

        self.status_lbl = tk.Label(self, text="", font=self.FONT_SM,
                                   bg=self.BG, fg=self.FG_DIM)
        self.status_lbl.pack()

        # ── Log ──────────────────────────────────────────────
        self._section("Log")
        self.log_box = scrolledtext.ScrolledText(
            self, height=10, font=self.MONO,
            bg="#12121e", fg=self.FG, insertbackground=self.FG,
            relief="flat", state="disabled"
        )
        self.log_box.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self.log_box.tag_config("ok",    foreground=self.SUCCESS)
        self.log_box.tag_config("warn",  foreground=self.WARN)
        self.log_box.tag_config("error", foreground=self.ERROR)
        self.log_box.tag_config("dim",   foreground=self.FG_DIM)

    # ── Widget helpers ────────────────────────────────────────

    def _section(self, text):
        f = tk.Frame(self, bg=self.BG)
        f.pack(fill="x", padx=14, pady=(10, 2))
        tk.Label(f, text=text.upper(), font=("Segoe UI Semibold", 8),
                 bg=self.BG, fg=self.ACCENT).pack(side="left")
        tk.Frame(f, bg=self.PANEL, height=1).pack(side="left", fill="x",
                                                   expand=True, padx=(8,0))

    def _entry(self, parent, var, placeholder):
        e = tk.Entry(parent, textvariable=var,
                     font=self.FONT, bg=self.PANEL, fg=self.FG,
                     insertbackground=self.FG, relief="flat",
                     highlightthickness=1, highlightcolor=self.ACCENT,
                     highlightbackground=self.PANEL)
        if not var.get():
            e.insert(0, placeholder)
            e.config(fg=self.FG_DIM)
            def _focus_in(ev):
                if e.get() == placeholder:
                    e.delete(0, "end")
                    e.config(fg=self.FG)
            def _focus_out(ev):
                if not e.get():
                    e.insert(0, placeholder)
                    e.config(fg=self.FG_DIM)
            e.bind("<FocusIn>",  _focus_in)
            e.bind("<FocusOut>", _focus_out)
        return e

    def _btn(self, parent, text, cmd):
        return tk.Button(parent, text=text, command=cmd,
                         font=self.FONT, bg=self.PANEL, fg=self.FG,
                         activebackground=self.ACCENT, activeforeground="white",
                         relief="flat", padx=10, pady=4, cursor="hand2")

    def _slider(self, parent, var, from_, to):
        s = tk.Scale(parent, variable=var, from_=from_, to=to,
                     resolution=0.5, orient="horizontal", length=180,
                     bg=self.PANEL, fg=self.FG, troughcolor=self.BG,
                     highlightthickness=0, font=self.FONT_SM,
                     activebackground=self.ACCENT, showvalue=False)
        s.pack(side="left")
        return s

    def _pct_label(self, parent, var):
        lbl = tk.Label(parent, font=self.FONT_SM, bg=self.PANEL, fg=self.ACCENT2, width=6)
        lbl.pack(side="left", padx=(4,0))
        def _update(*_):
            lbl.config(text=f"{var.get():.1f}%")
        var.trace_add("write", _update)
        _update()

    # ── Actions ───────────────────────────────────────────────

    def _browse_pdf(self):
        path = filedialog.askopenfilename(
            title="Select PDF",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")]
        )
        if path:
            self.pdf_path.set(path)
            # Auto-set output dir to same folder
            if not self.output_dir.get():
                self.output_dir.set(str(Path(path).parent))

    def _browse_output(self):
        path = filedialog.askdirectory(title="Select Output Folder")
        if path:
            self.output_dir.set(path)

    def _log(self, msg, end="\n", color=None):
        """Thread-safe log append."""
        def _do():
            self.log_box.config(state="normal")
            tag = None
            if color == self.SUCCESS: tag = "ok"
            elif color == self.WARN:  tag = "warn"
            elif color == self.ERROR: tag = "error"
            elif color == self.FG_DIM: tag = "dim"
            if tag:
                self.log_box.insert("end", msg + end, tag)
            else:
                self.log_box.insert("end", msg + end)
            self.log_box.see("end")
            self.log_box.config(state="disabled")
        self.after(0, _do)

    def _set_progress(self, value, maximum):
        def _do():
            self.progress["maximum"] = maximum
            self.progress["value"]   = value
            self.status_lbl.config(
                text=f"Page {value} / {maximum}" if value < maximum
                     else "Complete ✓"
            )
        self.after(0, _do)

    def _set_running(self, running: bool):
        def _do():
            self.run_btn.config(
                state="disabled" if running else "normal",
                text="⏳  Processing…" if running else "▶  Split PDF"
            )
        self.after(0, _do)

    def _run(self):
        if not _imports_ok:
            messagebox.showerror("Missing Dependencies",
                                 f"Cannot run: {_import_error}\n\n"
                                 "Install with:\n"
                                 "pip install pdf2image pillow opencv-python-headless numpy scipy img2pdf")
            return

        pdf = self.pdf_path.get().strip()
        if not pdf or pdf == "Select a PDF file...":
            messagebox.showwarning("No file", "Please select a PDF file first.")
            return
        if not Path(pdf).exists():
            messagebox.showerror("Not found", f"File not found:\n{pdf}")
            return

        out = self.output_dir.get().strip()
        if not out or out == "Same folder as PDF (default)":
            out = str(Path(pdf).parent)

        # Clear log
        self.log_box.config(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.config(state="disabled")

        self._set_running(True)
        self._set_progress(0, 1)

        # Run in background thread so GUI stays responsive
        def _worker():
            try:
                result = process_pdf(
                    pdf_path=pdf,
                    output_dir=out,
                    dpi=self.dpi_var.get(),
                    columns=self.columns_var.get(),
                    do_deskew=self.deskew_var.get(),
                    header_pct=self.header_var.get(),
                    footer_pct=self.footer_var.get(),
                    log_fn=self._log,
                    progress_fn=self._set_progress,
                )
                # Success
                self.after(0, lambda: self._log(
                    f"\nOutput saved to:\n{result.parent}", color=self.SUCCESS))
                self.after(0, lambda: self._on_done(result.parent))
            except Exception as exc:
                self.after(0, lambda: self._log(
                    f"\n❌  Error: {exc}", color=self.ERROR))
            finally:
                self.after(0, lambda: self._set_running(False))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_done(self, output_folder):
        answer = messagebox.askyesno(
            "Done!",
            f"PDF split successfully!\n\nOpen output folder?",
        )
        if answer:
            if sys.platform == "win32":
                os.startfile(output_folder)
            elif sys.platform == "darwin":
                subprocess.run(["open", str(output_folder)])
            else:
                subprocess.run(["xdg-open", str(output_folder)])


# ─────────────────────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import traceback, os, sys
    try:
        app = App()
        app.mainloop()
    except Exception as e:
        # Write crash log to Desktop so it's always findable
        log_path = os.path.join(os.path.expanduser("~"), "Desktop", "pdf_splitter_crash.txt")
        try:
            with open(log_path, "w") as f:
                f.write(traceback.format_exc())
            # Also try a messagebox if tkinter is available
            try:
                import tkinter.messagebox as mb
                mb.showerror("Crash", f"Error: {e}\n\nDetails saved to:\n{log_path}")
            except Exception:
                pass
        except Exception:
            # Last resort — write next to the exe
            fallback = os.path.join(os.path.dirname(sys.executable), "crash.txt")
            with open(fallback, "w") as f:
                f.write(traceback.format_exc())