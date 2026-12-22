import streamlit as st
import pandas as pd
import numpy as np
import openpyxl
from PIL import Image, ImageDraw, ImageFilter
from fpdf import FPDF
from datetime import datetime
from collections import deque
import io
import os
import base64
import tempfile
import time
import unicodedata

# --- CẤU HÌNH TRANG ---
st.set_page_config(page_title="WANCHI - Bảng Báo Giá", layout="wide")

# Kiểm tra đăng nhập từ trang Home
if not st.session_state.get("logged_in", False):
    st.warning("🔒 Bạn chưa đăng nhập! Vui lòng quay lại Trang Chủ (Home) để gõ mật khẩu.")
    st.stop()

# Màu nền & kích thước chuẩn mặc định cho mọi ảnh sản phẩm khi xuất PDF
PDF_IMG_BG_RGB = (238, 238, 238)  # #EEEEEE
STANDARD_CANVAS_SIZE = (360, 240) # Khung chuẩn cố định (tỷ lệ 3:2 khớp ô ảnh PDF)
STANDARD_PADDING = 18             # Lề an toàn xung quanh sản phẩm (px)

# ==========================================
# CSS ĐỒNG BỘ GIAO DIỆN
# ==========================================
st.markdown("""
<style>
    .block-container {
        padding-top: 1.5rem;
        padding-bottom: 2rem;
        max-width: 1280px;
    }
    div[data-testid="stMetric"] {
        background-color: rgba(128, 128, 128, 0.08);
        border: 1px solid rgba(128, 128, 128, 0.2);
        padding: 12px 16px;
        border-radius: 10px;
    }
    div[data-testid="stMetricValue"] {
        font-size: 1.35rem !important;
        font-weight: 700 !important;
    }
    .price-preview {
        padding: 10px 14px;
        border-radius: 8px;
        background-color: rgba(25, 118, 210, 0.08);
        border: 1px solid rgba(25, 118, 210, 0.25);
        font-size: 0.95rem;
    }
</style>
""", unsafe_allow_html=True)

# ==========================================
# KẾT NỐI DATABASE NEON (POSTGRESQL)
# ==========================================
TABLE_NAME = "wanchi_baogia"
COLS_BAOGIA = [
    "STT", "Mã SP", "Diễn giải", "Kích thước", "Lốc",
    "Giá gốc", "Hệ số chia", "Hệ số nhân", "Đơn giá", "HinhAnh_B64"
]

try:
    conn = st.connection("postgresql", type="sql")
except Exception:
    st.error("Chưa thể kết nối Database Neon. Vui lòng kiểm tra file cấu hình Secrets.")
    st.stop()

@st.cache_data(show_spinner=False, ttl=3600)
def fetch_baogia():
    try:
        return conn.query(f'SELECT * FROM "{TABLE_NAME}"', ttl=0)
    except Exception:
        return pd.DataFrame(columns=COLS_BAOGIA)

def load_baogia():
    df = fetch_baogia()
    if df is None or df.empty:
        return pd.DataFrame(columns=COLS_BAOGIA)
    for col in COLS_BAOGIA:
        if col not in df.columns:
            if col == "Hệ số chia":
                df[col] = 0.55
            elif col == "Hệ số nhân":
                df[col] = 1.0
            elif col in ("STT", "Giá gốc", "Đơn giá"):
                df[col] = 0
            else:
                df[col] = ""
    df = df[COLS_BAOGIA].copy()
    df["STT"] = pd.to_numeric(df["STT"], errors="coerce").fillna(0).astype(int)
    df["Giá gốc"] = pd.to_numeric(df["Giá gốc"], errors="coerce").fillna(0.0)
    df["Hệ số chia"] = pd.to_numeric(df["Hệ số chia"], errors="coerce").fillna(0.55)
    df["Hệ số nhân"] = pd.to_numeric(df["Hệ số nhân"], errors="coerce").fillna(1.0)
    df["Đơn giá"] = pd.to_numeric(df["Đơn giá"], errors="coerce").fillna(0.0)
    df["HinhAnh_B64"] = df["HinhAnh_B64"].fillna("")
    return df.sort_values("STT").reset_index(drop=True)

def save_baogia(df):
    df_save = df[COLS_BAOGIA].copy()
    df_save = df_save.sort_values("STT").reset_index(drop=True)
    df_save.to_sql(TABLE_NAME, con=conn.engine, if_exists="replace", index=False)
    fetch_baogia.clear()

# ==========================================
# TIỆN ÍCH TÍNH GIÁ, ĐỊNH DẠNG & CHUẨN HÓA ẢNH
# ==========================================
def fmt_vnd_dot(val):
    """Định dạng số kiểu Việt Nam dùng dấu chấm: 1.298, 213.807"""
    try:
        return f"{round(float(val)):,.0f}".replace(",", ".")
    except Exception:
        return "0"

def calc_cty_price(gia_dai_ly):
    """Công thức chuẩn: Giá Công Ty = Giá Đại Lý / 0.55"""
    try:
        return round(float(gia_dai_ly) / 0.55)
    except Exception:
        return 0

def process_image_match_pdf_bg(
    img_bytes,
    target_bg=PDF_IMG_BG_RGB,
    auto_match_bg=True,
    tolerance=28,
    canvas_size=STANDARD_CANVAS_SIZE,
    padding=STANDARD_PADDING
):
    """
    Xử lý ảnh sản phẩm toàn diện:
    1. Tách & khớp nền sang màu xám mặc định của PDF (#EEEEEE).
    2. Tự động cắt sát viền thừa quanh sản phẩm (Auto-Crop).
    3. Phóng to/thu nhỏ sản phẩm về cùng 1 tỷ lệ chuẩn (giữ nguyên tỷ lệ gốc)
       và đặt chính giữa khung chuẩn 360x240 để mọi ảnh đều bằng nhau, không bị ảnh to ảnh nhỏ.
    """
    try:
        im = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
        # Giới hạn kích thước xử lý ban đầu để chạy nhanh nhưng vẫn sắc nét
        im.thumbnail((800, 800), Image.Resampling.LANCZOS)
        w, h = im.size

        rgba = np.array(im)
        alpha = rgba[:, :, 3]

        corner_alphas = [alpha[0, 0], alpha[0, w - 1], alpha[h - 1, 0], alpha[h - 1, w - 1]]
        has_transparency = any(a < 240 for a in corner_alphas)

        fg_mask = None

        if has_transparency:
            bg_canvas = Image.new("RGBA", (w, h), (*target_bg, 255))
            result = Image.alpha_composite(bg_canvas, im).convert("RGB")
            fg_mask = alpha > 15
        else:
            im_rgb = im.convert("RGB")
            if auto_match_bg and tolerance > 0:
                arr = np.array(im_rgb, dtype=np.int16)

                corners = np.array([
                    arr[0, 0],
                    arr[0, w - 1],
                    arr[h - 1, 0],
                    arr[h - 1, w - 1]
                ], dtype=np.int16)
                bg_rgb = np.median(corners, axis=0)

                diff = np.max(np.abs(arr - bg_rgb), axis=2)
                cand = diff <= int(tolerance)

                visited = np.zeros((h, w), dtype=np.uint8)
                q = deque()

                for x in range(w):
                    if cand[0, x] and not visited[0, x]:
                        visited[0, x] = 255
                        q.append((0, x))
                    if cand[h - 1, x] and not visited[h - 1, x]:
                        visited[h - 1, x] = 255
                        q.append((h - 1, x))
                for y in range(1, h - 1):
                    if cand[y, 0] and not visited[y, 0]:
                        visited[y, 0] = 255
                        q.append((y, 0))
                    if cand[y, w - 1] and not visited[y, w - 1]:
                        visited[y, w - 1] = 255
                        q.append((y, w - 1))

                while q:
                    cy, cx = q.popleft()
                    if cy > 0 and not visited[cy - 1, cx] and cand[cy - 1, cx]:
                        visited[cy - 1, cx] = 255
                        q.append((cy - 1, cx))
                    if cy + 1 < h and not visited[cy + 1, cx] and cand[cy + 1, cx]:
                        visited[cy + 1, cx] = 255
                        q.append((cy + 1, cx))
                    if cx > 0 and not visited[cy, cx - 1] and cand[cy, cx - 1]:
                        visited[cy, cx - 1] = 255
                        q.append((cy, cx - 1))
                    if cx + 1 < w and not visited[cy, cx + 1] and cand[cy, cx + 1]:
                        visited[cy, cx + 1] = 255
                        q.append((cy, cx + 1))

                mask_soft = Image.fromarray(visited, mode="L").filter(ImageFilter.GaussianBlur(radius=0.8))
                bg_canvas = Image.new("RGB", (w, h), target_bg)
                result = Image.composite(bg_canvas, im_rgb, mask_soft)
                fg_mask = (visited == 0)
            else:
                result = im_rgb

        # --- BƯỚC 2: CẮT SÁT VIỀN THỪA QUANH SẢN PHẨM (AUTO-CROP) ---
        cropped = result
        if fg_mask is not None:
            ys, xs = np.where(fg_mask)
            if len(xs) > 0 and len(ys) > 0:
                x_min, x_max = int(xs.min()), int(xs.max())
                y_min, y_max = int(ys.min()), int(ys.max())
                if (x_max - x_min) >= 8 and (y_max - y_min) >= 8:
                    cropped = result.crop((x_min, y_min, x_max + 1, y_max + 1))

        # --- BƯỚC 3: CÂN KÍCH THƯỚC VỀ 1 KHUNG CHUẨN DUY NHẤT (360 x 240) ---
        cw, ch = canvas_size
        inner_w = max(10, cw - 2 * padding)
        inner_h = max(10, ch - 2 * padding)

        prod_w, prod_h = cropped.size
        scale = min(inner_w / prod_w, inner_h / prod_h)
        new_w = max(1, int(round(prod_w * scale)))
        new_h = max(1, int(round(prod_h * scale)))

        resized_prod = cropped.resize((new_w, new_h), Image.Resampling.LANCZOS)

        # Đặt sản phẩm chính giữa khung chuẩn nền #EEEEEE
        final_canvas = Image.new("RGB", (cw, ch), target_bg)
        paste_x = (cw - new_w) // 2
        paste_y = (ch - new_h) // 2
        final_canvas.paste(resized_prod, (paste_x, paste_y))

        buf = io.BytesIO()
        final_canvas.save(buf, format="JPEG", quality=95, subsampling=0, optimize=True)
        out_bytes = buf.getvalue()
        return out_bytes, base64.b64encode(out_bytes).decode("utf-8")
    except Exception:
        return None, ""

def compress_image_to_b64(img_bytes, auto_match_bg=True, tolerance=28):
    _, b64_str = process_image_match_pdf_bg(
        img_bytes,
        target_bg=PDF_IMG_BG_RGB,
        auto_match_bg=auto_match_bg,
        tolerance=tolerance
    )
    return b64_str

def b64_to_data_uri(b64_str):
    if b64_str and str(b64_str).strip():
        return f"data:image/jpeg;base64,{b64_str}"
    return None

def parse_excel_baogia(uploaded_file, sheet_name="Page 1", auto_match_bg=True):
    """Đọc toàn bộ dữ liệu + Giá Đại Lý (Cột I) + hình ảnh nhúng từ Excel"""
    raw_bytes = uploaded_file.getvalue()
    wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
    if sheet_name not in wb.sheetnames:
        sheet_name = wb.sheetnames[0]
    ws = wb[sheet_name]

    row_images = {}
    for img in ws._images:
        try:
            anc = img.anchor
            if hasattr(anc, "_from"):
                r_idx = anc._from.row + 1
                c_idx = anc._from.col + 1
                if r_idx >= 5 and c_idx <= 3:
                    if r_idx not in row_images:
                        row_images[r_idx] = compress_image_to_b64(img._data(), auto_match_bg=auto_match_bg, tolerance=25)
        except Exception:
            continue

    records = []
    stt = 1
    for r in range(5, ws.max_row + 1):
        ma_sp = ws.cell(r, 1).value
        dien_giai = ws.cell(r, 4).value
        kich_thuoc = ws.cell(r, 5).value
        don_gia_f = ws.cell(r, 6).value
        loc = ws.cell(r, 7).value
        gia_dl_i = ws.cell(r, 9).value

        if dien_giai is None or str(dien_giai).strip() == "":
            continue

        ma_clean = str(ma_sp).strip() if ma_sp is not None else ""
        dg_clean = str(dien_giai).strip()
        kt_clean = str(kich_thuoc).replace("\n", " ").strip() if kich_thuoc is not None else ""
        loc_clean = str(loc).strip() if loc is not None else ""

        try:
            gia_dl_val = float(gia_dl_i) if gia_dl_i is not None else 0.0
        except Exception:
            gia_dl_val = 0.0

        if gia_dl_val > 0:
            don_gia_cty = calc_cty_price(gia_dl_val)
        else:
            try:
                don_gia_cty = round(float(don_gia_f)) if don_gia_f is not None else 0
            except Exception:
                don_gia_cty = 0

        records.append({
            "STT": stt,
            "Mã SP": ma_clean,
            "Diễn giải": dg_clean,
            "Kích thước": kt_clean,
            "Lốc": loc_clean,
            "Giá gốc": gia_dl_val,
            "Hệ số chia": 0.55,
            "Hệ số nhân": 1.0,
            "Đơn giá": don_gia_cty,
            "HinhAnh_B64": row_images.get(r, "")
        })
        stt += 1

    return pd.DataFrame(records, columns=COLS_BAOGIA)

# ==========================================
# TẠO ẢNH BANNER WANCHI SẮC NÉT (300 DPI)
# ==========================================
def build_cty_banner_image(logo_path="logo.png"):
    w, h = 2300, 290
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    draw.polygon([(620, 0), (w, 0), (w, h), (520, h)], fill=(135, 135, 135))
    draw.polygon([(665, 0), (w, 0), (w, h), (565, h)], fill=(88, 88, 88))
    draw.polygon([(720, 0), (w, 0), (w, h), (620, h)], fill=(22, 22, 22))

    if os.path.exists(logo_path):
        try:
            logo = Image.open(logo_path).convert("RGBA")
            max_lw, max_lh = 470, 175
            ratio = min(max_lw / logo.width, max_lh / logo.height)
            new_size = (int(logo.width * ratio), int(logo.height * ratio))
            logo = logo.resize(new_size, Image.Resampling.LANCZOS)
            lx = 45
            ly = (h - new_size[1]) // 2
            img.paste(logo, (lx, ly), logo)
        except Exception:
            pass

    tf = tempfile.NamedTemporaryFile(delete=False, suffix=".png")
    img.save(tf.name, format="PNG")
    tf.close()
    return tf.name

def remove_accents(input_str):
    s = str(input_str).replace("Đ", "D").replace("đ", "d")
    nfkd_form = unicodedata.normalize("NFKD", s)
    return "".join([c for c in nfkd_form if not unicodedata.combining(c)])

def load_vn_font(pdf):
    if os.path.exists("arial.ttf"):
        try:
            pdf.add_font("ArialVN", "", "arial.ttf", uni=True)
            if os.path.exists("arialbd.ttf"):
                pdf.add_font("ArialVN", "B", "arialbd.ttf", uni=True)
            else:
                pdf.add_font("ArialVN", "B", "arial.ttf", uni=True)
            return "ArialVN"
        except Exception:
            return "Arial"
    return "Arial"

# ==========================================
# MẪU 1: XUẤT PDF BẢNG GIÁ CÔNG TY
# ==========================================
class WanchiCtyPDF(FPDF):
    def __init__(self, date_label="04/2026", banner_path=None):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.date_label = date_label
        self.banner_path = banner_path
        self.font_name = "Arial"
        self.col_widths = [44, 68, 32, 24, 22]

    def txt(self, s):
        return remove_accents(str(s)) if self.font_name == "Arial" else str(s)

    def header(self):
        if self.banner_path and os.path.exists(self.banner_path):
            self.image(self.banner_path, x=7, y=5, w=196, h=24.7)
            if not os.path.exists("logo.png"):
                self.set_xy(13, 12)
                self.set_font(self.font_name, "B", 16)
                self.set_text_color(20, 20, 20)
                self.cell(45, 10, "WANCHI", align="L")

            if self.date_label:
                self.set_xy(140, 12.5)
                self.set_font(self.font_name, "B", 17)
                self.set_text_color(238, 238, 238)
                self.cell(55, 10, self.txt(self.date_label), align="R")
                self.set_text_color(0, 0, 0)

        y_hdr = 34.5
        h_hdr = 13.5
        x0 = 10
        self.set_text_color(0, 0, 0)
        self.set_draw_color(210, 210, 210)
        self.set_line_width(0.25)

        self.set_font(self.font_name, "B", 9)
        self.set_xy(x0, y_hdr + 2.0)
        self.cell(self.col_widths[0], 4.5, self.txt("Hình ảnh"), align="C")
        self.set_xy(x0, y_hdr + 6.8)
        self.cell(self.col_widths[0], 4.5, self.txt("Mã SP"), align="C")

        self.set_xy(x0 + self.col_widths[0] + 3, y_hdr + 4.3)
        self.cell(self.col_widths[1] - 3, 5, self.txt("Diễn giải"), align="L")

        self.set_xy(x0 + self.col_widths[0] + self.col_widths[1], y_hdr + 4.3)
        self.cell(self.col_widths[2], 5, self.txt("Kích thước"), align="C")

        self.set_xy(x0 + self.col_widths[0] + self.col_widths[1] + self.col_widths[2], y_hdr + 4.3)
        self.cell(self.col_widths[3], 5, self.txt("Đơn giá"), align="C")

        self.set_font(self.font_name, "B", 8.5)
        self.set_xy(x0 + sum(self.col_widths[:4]), y_hdr + 4.3)
        self.cell(self.col_widths[4], 5, self.txt("Lốc"), align="C")

        self.line(x0, y_hdr + h_hdr, x0 + sum(self.col_widths), y_hdr + h_hdr)
        self.set_y(y_hdr + h_hdr)

def generate_cty_pdf(df_print, date_label="04/2026"):
    temp_files = []
    if os.path.exists("banner_wanchi.png"):
        banner_path = "banner_wanchi.png"
    else:
        banner_path = build_cty_banner_image("logo.png")
        temp_files.append(banner_path)

    pdf = WanchiCtyPDF(date_label=date_label, banner_path=banner_path)
    font_name = load_vn_font(pdf)
    pdf.font_name = font_name
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    row_h = 22.8
    col_w = pdf.col_widths
    x0 = 10

    try:
        for _, row in df_print.reset_index(drop=True).iterrows():
            if pdf.get_y() + row_h > 282:
                pdf.add_page()

            y0 = pdf.get_y()

            # Nền mặc định cột Hình ảnh: #EEEEEE
            pdf.set_fill_color(*PDF_IMG_BG_RGB)
            pdf.rect(x0, y0, col_w[0], row_h, style="F")

            pdf.set_draw_color(225, 225, 225)
            pdf.set_line_width(0.2)
            pdf.line(x0, y0 + row_h, x0 + sum(col_w), y0 + row_h)

            ma_sp = str(row.get("Mã SP", "") or "").strip()
            b64_img = str(row.get("HinhAnh_B64", "") or "").strip()

            if b64_img:
                try:
                    img_raw = base64.b64decode(b64_img)
                    im_obj = Image.open(io.BytesIO(img_raw))
                    iw, ih = im_obj.size
                    max_w_mm = col_w[0] - 6
                    max_h_mm = row_h - 6.2
                    ratio = min(max_w_mm / iw, max_h_mm / ih)
                    draw_w = iw * ratio
                    draw_h = ih * ratio

                    tf = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
                    tf.write(img_raw)
                    tf.close()
                    temp_files.append(tf.name)

                    img_x = x0 + (col_w[0] - draw_w) / 2
                    img_y = y0 + 1.0 + (max_h_mm - draw_h) / 2
                    pdf.image(tf.name, x=img_x, y=img_y, w=draw_w, h=draw_h)
                except Exception:
                    pass

            pdf.set_xy(x0 + 1, y0 + row_h - 4.8)
            pdf.set_font(font_name, "B", 7.8)
            pdf.set_text_color(89, 89, 89)
            pdf.cell(col_w[0] - 2.5, 4.2, pdf.txt(ma_sp), align="R")

            dien_giai = str(row.get("Diễn giải", "") or "").strip()
            pdf.set_font(font_name, "B", 9)
            pdf.set_text_color(0, 0, 0)
            dg_y = y0 + (6.5 if len(dien_giai) > 30 else 9.0)
            pdf.set_xy(x0 + col_w[0] + 3, dg_y)
            pdf.multi_cell(col_w[1] - 5, 4.8, pdf.txt(dien_giai), align="L")

            kt = str(row.get("Kích thước", "") or "").strip()
            if kt:
                kt_disp = kt.replace(" (mm)", "\n(mm)") if "(mm)" in kt.lower() else f"{kt}\n(mm)"
                pdf.set_font(font_name, "", 8.2)
                pdf.set_xy(x0 + col_w[0] + col_w[1] + 1, y0 + 6.8)
                pdf.multi_cell(col_w[2] - 2, 4.5, pdf.txt(kt_disp), align="C")

            gia_str = fmt_vnd_dot(row.get("Đơn giá", 0))
            pdf.set_font(font_name, "B", 9)
            pdf.set_xy(x0 + col_w[0] + col_w[1] + col_w[2], y0 + 8.5)
            pdf.cell(col_w[3], 6, pdf.txt(gia_str), align="C")

            loc_str = str(row.get("Lốc", "") or "").strip()
            pdf.set_font(font_name, "", 8.2)
            pdf.set_xy(x0 + sum(col_w[:4]), y0 + 8.5)
            pdf.cell(col_w[4], 6, pdf.txt(loc_str), align="C")

            pdf.set_y(y0 + row_h)

        out = pdf.output(dest="S")
        return out.encode("latin-1") if isinstance(out, str) else bytes(out)
    finally:
        for p in temp_files:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

# ==========================================
# MẪU 2: XUẤT PDF BẢNG GIÁ ĐẠI LÝ
# ==========================================
class WanchiDaiLyPDF(FPDF):
    def __init__(self, date_label="23/03/2026"):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.date_label = date_label
        self.font_name = "Arial"
        self.col_widths = [38, 86, 34, 28]

    def txt(self, s):
        return remove_accents(str(s)) if self.font_name == "Arial" else str(s)

    def header(self):
        x0 = 12
        total_w = sum(self.col_widths)

        if os.path.exists("logo.png"):
            self.image("logo.png", x=x0, y=6, w=31)
        else:
            self.set_xy(x0, 8)
            self.set_font(self.font_name, "B", 15)
            self.set_text_color(0, 0, 0)
            self.cell(35, 8, "WANCHI", align="L")

        self.set_xy(x0 + 36, 8)
        self.set_font(self.font_name, "B", 19)
        self.set_text_color(0, 0, 0)
        self.cell(100, 10, self.txt("BẢNG GIÁ ĐẠI LÝ"), align="L")

        if self.date_label:
            self.set_xy(x0 + total_w - 42, 13)
            self.set_font(self.font_name, "B", 12)
            self.set_text_color(220, 0, 0)
            self.cell(42, 7, self.txt(self.date_label), align="R")
            self.set_text_color(0, 0, 0)

        y_hdr = 24.0
        h_hdr = 12.0
        self.set_draw_color(165, 165, 165)

        self.set_line_width(0.85)
        self.line(x0, y_hdr, x0 + total_w, y_hdr)
        self.line(x0, y_hdr + h_hdr, x0 + total_w, y_hdr + h_hdr)

        self.set_line_width(0.35)
        self.line(x0, y_hdr, x0, y_hdr + h_hdr)
        self.line(x0 + total_w, y_hdr, x0 + total_w, y_hdr + h_hdr)

        self.set_font(self.font_name, "B", 11.5)
        self.set_text_color(0, 0, 0)

        self.set_xy(x0 + 2, y_hdr + 3)
        self.cell(self.col_widths[0] - 2, 6, self.txt("Mã SP"), align="L")

        self.set_xy(x0 + self.col_widths[0] + 2, y_hdr + 3)
        self.cell(self.col_widths[1] - 2, 6, self.txt("Diễn giải"), align="L")

        self.set_xy(x0 + self.col_widths[0] + self.col_widths[1], y_hdr + 3)
        self.cell(self.col_widths[2], 6, self.txt("Đơn giá"), align="C")

        self.set_xy(x0 + sum(self.col_widths[:3]), y_hdr + 3)
        self.cell(self.col_widths[3], 6, self.txt("Lốc"), align="C")

        self.set_y(y_hdr + h_hdr)

def generate_daily_pdf(df_print, date_label="23/03/2026"):
    pdf = WanchiDaiLyPDF(date_label=date_label)
    font_name = load_vn_font(pdf)
    pdf.font_name = font_name
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    row_h = 14.0
    col_w = pdf.col_widths
    total_w = sum(col_w)
    x0 = 12

    for _, row in df_print.reset_index(drop=True).iterrows():
        if pdf.get_y() + row_h > 288:
            pdf.add_page()

        y0 = pdf.get_y()
        pdf.set_draw_color(165, 165, 165)
        pdf.set_line_width(0.3)

        pdf.line(x0, y0, x0, y0 + row_h)
        pdf.line(x0 + total_w, y0, x0 + total_w, y0 + row_h)
        pdf.line(x0, y0 + row_h, x0 + total_w, y0 + row_h)

        ma_sp = str(row.get("Mã SP", "") or "").strip()
        dien_giai = str(row.get("Diễn giải", "") or "").strip()
        gia_dl = fmt_vnd_dot(row.get("Giá gốc", 0))
        loc_str = str(row.get("Lốc", "") or "").strip()

        pdf.set_text_color(0, 0, 0)

        pdf.set_font(font_name, "B", 10)
        pdf.set_xy(x0 + 2, y0 + 4.2)
        pdf.cell(col_w[0] - 2, 5.5, pdf.txt(ma_sp), align="L")

        pdf.set_xy(x0 + col_w[0] + 2, y0 + (2.2 if len(dien_giai) > 36 else 4.2))
        pdf.multi_cell(col_w[1] - 4, 4.8, pdf.txt(dien_giai), align="L")

        pdf.set_font(font_name, "B", 10)
        pdf.set_xy(x0 + col_w[0] + col_w[1], y0 + 4.2)
        pdf.cell(col_w[2], 5.5, pdf.txt(gia_dl), align="C")

        pdf.set_font(font_name, "", 10)
        pdf.set_xy(x0 + sum(col_w[:3]), y0 + 4.2)
        pdf.cell(col_w[3], 5.5, pdf.txt(loc_str), align="C")

        pdf.set_y(y0 + row_h)

    out = pdf.output(dest="S")
    return out.encode("latin-1") if isinstance(out, str) else bytes(out)

# ==========================================
# KHỞI TẠO DỮ LIỆU & ĐIỀU HƯỚNG
# ==========================================
df_bg = load_baogia()

st.title("📄 Bảng Báo Giá Sản Phẩm WANCHI")

nav_tabs = [
    "📋 1. Danh Sách & Xuất 2 Mẫu PDF",
    "➕ 2. Thêm / Đổi Ảnh SP",
    "📥 3. Nạp Từ File Excel"
]
if "bg_nav" not in st.session_state or st.session_state["bg_nav"] not in nav_tabs:
    st.session_state["bg_nav"] = nav_tabs[0]

nc = st.columns(3)
for idx, label in enumerate(nav_tabs):
    b_type = "primary" if st.session_state["bg_nav"] == label else "secondary"
    if nc[idx].button(label, use_container_width=True, type=b_type, key=f"bg_nav_{idx}"):
        st.session_state["bg_nav"] = label
        st.rerun()

st.markdown("---")

# ==============================================================================
# TAB 1: DANH SÁCH BÁO GIÁ & XUẤT 2 MẪU PDF (CÔNG TY + ĐẠI LÝ)
# ==============================================================================
if st.session_state["bg_nav"] == nav_tabs[0]:
    if df_bg.empty:
        st.info("📭 Chưa có dữ liệu bảng báo giá. Hãy sang mục **📥 3. Nạp Từ File Excel** để lấy toàn bộ sản phẩm + hình ảnh từ file Excel gốc!")
    else:
        so_co_anh = int((df_bg["HinhAnh_B64"].astype(str).str.len() > 20).sum())
        k1, k2, k3 = st.columns(3)
        k1.metric("📦 Tổng số sản phẩm", f"{len(df_bg)} mã")
        k2.metric("🖼️ Đã có hình ảnh", f"{so_co_anh} / {len(df_bg)}")
        k3.metric("⚙️ Công thức Giá CTY", "Giá Đại Lý / 0.55")

        search_q = st.text_input("🔍 Tìm nhanh theo Mã SP, Diễn giải hoặc Kích thước:", placeholder="VD: KW-CN-200, RON, 18650...")
        df_view = df_bg.copy()
        if search_q.strip():
            q = search_q.strip().lower()
            mask = (
                df_view["Mã SP"].astype(str).str.lower().str.contains(q, na=False) |
                df_view["Diễn giải"].astype(str).str.lower().str.contains(q, na=False) |
                df_view["Kích thước"].astype(str).str.lower().str.contains(q, na=False)
            )
            df_view = df_view[mask].copy()

        df_view["Ảnh"] = df_view["HinhAnh_B64"].apply(b64_to_data_uri)
        df_view.insert(0, "Chọn", False)

        st.caption("💡 Tất cả các ô trong bảng đều có thể **tự sửa trực tiếp**. Sửa xong bấm **Lưu & Cập Nhật Giá Đại Lý** hoặc **Lưu & Tính Giá Công Ty (Giá ĐL / 0.55)**.")

        edited_bg = st.data_editor(
            df_view,
            hide_index=True,
            use_container_width=True,
            column_order=["Chọn", "STT", "Ảnh", "Mã SP", "Diễn giải", "Kích thước", "Giá gốc", "Đơn giá", "Lốc"],
            disabled=["Ảnh"],
            column_config={
                "Chọn": st.column_config.CheckboxColumn("Chọn", width="small"),
                "STT": st.column_config.NumberColumn("STT", width="small", format="%d"),
                "Ảnh": st.column_config.ImageColumn("Hình ảnh", width="small"),
                "Mã SP": st.column_config.TextColumn("Mã SP", width="small"),
                "Diễn giải": st.column_config.TextColumn("Diễn giải", width="large"),
                "Kích thước": st.column_config.TextColumn("Kích thước (mm)", width="medium"),
                "Giá gốc": st.column_config.NumberColumn("Giá Đại Lý", format="%,.0f", width="small"),
                "Đơn giá": st.column_config.NumberColumn("Giá Công Ty", format="%,.0f", width="small"),
                "Lốc": st.column_config.TextColumn("Lốc", width="small"),
            },
            key="editor_baogia"
        )
        edited_bg["Chọn"] = edited_bg["Chọn"].fillna(False).astype(bool)

        is_filtering = bool(search_q.strip())

        c_act1, c_act2, c_act3 = st.columns(3)
        with c_act1:
            if st.button("💾 Lưu & Cập Nhật Giá Đại Lý", use_container_width=True, disabled=is_filtering):
                df_save = edited_bg.drop(columns=["Chọn", "Ảnh"]).copy()
                save_baogia(df_save)
                st.success("✅ Đã lưu toàn bộ chỉnh sửa & Giá Đại Lý tự nhập!")
                time.sleep(0.8)
                st.rerun()

        with c_act2:
            if st.button("💾 Lưu & Tính Giá Công Ty (Giá ĐL / 0.55)", type="primary", use_container_width=True, disabled=is_filtering):
                df_save = edited_bg.drop(columns=["Chọn", "Ảnh"]).copy()
                df_save["Đơn giá"] = df_save.apply(
                    lambda r: calc_cty_price(r["Giá gốc"]) if float(r["Giá gốc"]) > 0 else round(float(r["Đơn giá"])),
                    axis=1
                )
                df_save["Hệ số chia"] = 0.55
                df_save["Hệ số nhân"] = 1.0
                save_baogia(df_save)
                st.success("✅ Đã lưu & tự động tính lại Giá Công Ty = Giá Đại Lý / 0.55!")
                time.sleep(0.8)
                st.rerun()

        with c_act3:
            if st.button("🗑️ Xóa Dòng Đã Chọn", use_container_width=True):
                if not edited_bg["Chọn"].any():
                    st.warning("⚠️ Hãy tick vào cột 'Chọn' ở dòng bạn muốn xóa.")
                else:
                    if not is_filtering:
                        df_rem = edited_bg[edited_bg["Chọn"] == False].drop(columns=["Chọn", "Ảnh"]).copy()
                    else:
                        stt_drop = edited_bg[edited_bg["Chọn"] == True]["STT"].tolist()
                        df_rem = df_bg[~df_bg["STT"].isin(stt_drop)].copy()
                    save_baogia(df_rem)
                    st.success("✅ Đã xóa các sản phẩm đã chọn!")
                    time.sleep(0.8)
                    st.rerun()

        if is_filtering:
            st.caption("ℹ️ Xóa từ khóa tìm kiếm để bật các nút Lưu trực tiếp trên bảng.")

        # ==========================================================
        # KHU VỰC XUẤT 2 MẪU PDF CHUẨN WANCHI
        # ==========================================================
        st.markdown("---")
        with st.container(border=True):
            st.subheader("📤 Xuất File PDF Gửi Khách (Chuẩn 2 Mẫu WANCHI)")

            export_scope = st.radio(
                "Phạm vi sản phẩm đưa vào file PDF:",
                ["Toàn bộ bảng báo giá", "Chỉ các sản phẩm đã tick Chọn"],
                horizontal=True
            )

            if export_scope == "Chỉ các sản phẩm đã tick Chọn":
                df_to_pdf = edited_bg[edited_bg["Chọn"] == True].drop(columns=["Chọn", "Ảnh"])
            else:
                df_to_pdf = df_bg.copy()

            if df_to_pdf.empty:
                st.warning("⚠️ Chưa có sản phẩm nào được tick Chọn.")
            else:
                col_cty, col_dl = st.columns(2, gap="medium")

                with col_cty:
                    with st.container(border=True):
                        st.markdown("#### 🏢 1. Mẫu Bảng Báo Giá CÔNG TY")
                        st.caption("5 cột có Hình ảnh + Kích thước + Banner WANCHI vát chéo (10 SP/trang).")
                        date_cty = st.text_input("Tháng / Năm in góc phải banner:", value=datetime.now().strftime("%m/%Y"), key="dt_cty")
                        pdf_cty_bytes = generate_cty_pdf(df_to_pdf, date_label=date_cty.strip())
                        safe_dt_cty = date_cty.replace("/", "").strip() or datetime.now().strftime("%m%Y")
                        st.download_button(
                            label=f"📄 Tải PDF Báo Giá CÔNG TY ({len(df_to_pdf)} SP)",
                            data=pdf_cty_bytes,
                            file_name=f"CTY - Bang Bao Gia WANCHI {safe_dt_cty}.pdf",
                            mime="application/pdf",
                            type="primary",
                            use_container_width=True
                        )

                with col_dl:
                    with st.container(border=True):
                        st.markdown("#### 🏪 2. Mẫu Bảng Giá ĐẠI LÝ")
                        st.caption("4 cột gọn (không ảnh, không kích thước) + Ngày màu đỏ (18 SP/trang).")
                        date_dl = st.text_input("Ngày báo giá (in màu đỏ góc phải):", value=datetime.now().strftime("%d/%m/%Y"), key="dt_dl")
                        pdf_dl_bytes = generate_daily_pdf(df_to_pdf, date_label=date_dl.strip())
                        safe_dt_dl = date_dl.replace("/", "").strip() or datetime.now().strftime("%d%m%Y")
                        st.download_button(
                            label=f"📄 Tải PDF Bảng Giá ĐẠI LÝ ({len(df_to_pdf)} SP)",
                            data=pdf_dl_bytes,
                            file_name=f"DAI LY - Bang Bao Gia WANCHI {safe_dt_dl}.pdf",
                            mime="application/pdf",
                            type="primary",
                            use_container_width=True
                        )

# ==============================================================================
# TAB 2: THÊM SẢN PHẨM MỚI HOẶC ĐỔI ẢNH (TỰ KHỚP NỀN & CÂN KÍCH THƯỚC CHUẨN)
# ==============================================================================
elif st.session_state["bg_nav"] == nav_tabs[1]:
    col_add, col_img = st.columns([1.2, 1], gap="medium")

    with col_add:
        with st.container(border=True):
            st.subheader("➕ Thêm Sản Phẩm Mới Vào Báo Giá")
            next_stt = int(df_bg["STT"].max()) + 1 if not df_bg.empty else 1

            r1c1, r1c2 = st.columns([1, 2])
            new_stt = r1c1.number_input("Số thứ tự (STT)", min_value=1, value=next_stt, step=1)
            new_ma = r1c2.text_input("Mã sản phẩm (*)", placeholder="VD: KW-CN-400")

            new_dg = st.text_input("Diễn giải / Tên sản phẩm (*)", placeholder="VD: CHỮ NHẬT 400 TRẮNG")

            r2c1, r2c2 = st.columns(2)
            new_kt = r2c1.text_input("Kích thước (mm)", placeholder="VD: 400 x 280 x 130")
            new_loc = r2c2.text_input("Quy cách Lốc", placeholder="VD: 1 cái, 50 cái, 100 cái...")

            r3c1, r3c2 = st.columns(2)
            new_gia_dl = r3c1.number_input("Giá Đại Lý (tự nhập - VNĐ)", min_value=0, step=100, value=0)
            auto_cty = calc_cty_price(new_gia_dl)
            custom_cty = r3c2.number_input("Giá Công Ty (để 0 = tự tính Giá ĐL / 0.55)", min_value=0, step=500, value=0)
            final_cty = custom_cty if custom_cty > 0 else auto_cty

            st.markdown(
                f"<div class='price-preview'>🏪 Giá Đại Lý: <b>{fmt_vnd_dot(new_gia_dl)} đ</b> &nbsp;|&nbsp; "
                f"🏢 Giá Công Ty (/ 0.55): <b style='color:#1565c0; font-size:1.1rem;'>{fmt_vnd_dot(final_cty)} đ</b></div>",
                unsafe_allow_html=True
            )

            st.write("")
            new_img_file = st.file_uploader("🖼️ Ảnh sản phẩm (JPG / PNG)", type=["jpg", "jpeg", "png"], key="new_sp_img")
            new_auto_bg = st.checkbox("✨ Tự khớp nền PDF (#EEEEEE) & cân kích thước chuẩn (360×240)", value=True, key="new_auto_bg")
            new_tol = st.slider("Độ nhạy tách nền (kéo nhỏ hơn nếu hộp màu trắng):", 5, 70, 28, key="new_tol", disabled=not new_auto_bg)

            new_b64_ready = ""
            if new_img_file:
                proc_bytes, new_b64_ready = process_image_match_pdf_bg(
                    new_img_file.getvalue(),
                    auto_match_bg=new_auto_bg,
                    tolerance=new_tol
                )
                pv1, pv2 = st.columns(2)
                pv1.image(new_img_file, width=150, caption="Ảnh gốc tải lên")
                if proc_bytes:
                    pv2.image(proc_bytes, width=150, caption="Chuẩn 360×240 + nền PDF")

            if st.button("💾 LƯU SẢN PHẨM MỚI", type="primary", use_container_width=True):
                if not new_dg.strip():
                    st.error("⚠️ Vui lòng nhập Diễn giải / Tên sản phẩm.")
                else:
                    new_row = pd.DataFrame([{
                        "STT": int(new_stt),
                        "Mã SP": new_ma.strip(),
                        "Diễn giải": new_dg.strip(),
                        "Kích thước": new_kt.strip(),
                        "Lốc": new_loc.strip(),
                        "Giá gốc": float(new_gia_dl),
                        "Hệ số chia": 0.55,
                        "Hệ số nhân": 1.0,
                        "Đơn giá": float(final_cty),
                        "HinhAnh_B64": new_b64_ready
                    }])
                    df_updated = pd.concat([df_bg, new_row], ignore_index=True)
                    save_baogia(df_updated)
                    st.success(f"✅ Đã thêm sản phẩm '{new_dg.strip()}' vào bảng báo giá!")
                    time.sleep(0.8)
                    st.rerun()

    with col_img:
        with st.container(border=True):
            st.subheader("🖼️ Thay Ảnh & Chuẩn Hóa Kích Thước")
            if df_bg.empty:
                st.info("Chưa có sản phẩm nào trong danh sách.")
            else:
                labels = [f"{r['STT']}. {r['Mã SP']} — {r['Diễn giải']}" for _, r in df_bg.iterrows()]
                chosen_idx = st.selectbox("Chọn sản phẩm cần đổi / cân ảnh:", range(len(labels)), format_func=lambda i: labels[i])

                curr_b64 = df_bg.at[chosen_idx, "HinhAnh_B64"]
                if curr_b64:
                    st.image(base64.b64decode(curr_b64), width=160, caption="Ảnh hiện tại")
                else:
                    st.caption("⚠️ Sản phẩm này chưa có ảnh.")

                rep_auto_bg = st.checkbox("✨ Tự khớp nền PDF (#EEEEEE) & cân kích thước chuẩn (360×240)", value=True, key="rep_auto_bg")
                rep_tol = st.slider("Độ nhạy tách nền (kéo nhỏ hơn nếu hộp màu trắng):", 5, 70, 28, key="rep_tol", disabled=not rep_auto_bg)

                replace_img = st.file_uploader("Tải ảnh mới (JPG / PNG):", type=["jpg", "jpeg", "png"], key="replace_sp_img")
                if replace_img:
                    rep_bytes, rep_b64 = process_image_match_pdf_bg(
                        replace_img.getvalue(),
                        auto_match_bg=rep_auto_bg,
                        tolerance=rep_tol
                    )
                    rp1, rp2 = st.columns(2)
                    rp1.image(replace_img, width=140, caption="Ảnh gốc")
                    if rep_bytes:
                        rp2.image(rep_bytes, width=140, caption="Chuẩn 360×240 + nền PDF")

                    if st.button("✅ Cập nhật ảnh mới cho sản phẩm này", type="primary", use_container_width=True):
                        df_bg.at[chosen_idx, "HinhAnh_B64"] = rep_b64
                        save_baogia(df_bg)
                        st.success("✅ Đã cập nhật ảnh (đã cân kích thước & nền chuẩn PDF)!")
                        time.sleep(0.8)
                        st.rerun()
                elif curr_b64:
                    st.markdown("---")
                    if st.button("🎨 Cân lại kích thước & nền cho ảnh hiện tại", use_container_width=True):
                        _, fixed_b64 = process_image_match_pdf_bg(
                            base64.b64decode(curr_b64),
                            auto_match_bg=True,
                            tolerance=rep_tol
                        )
                        if fixed_b64:
                            df_bg.at[chosen_idx, "HinhAnh_B64"] = fixed_b64
                            save_baogia(df_bg)
                            st.success("✅ Đã cân lại kích thước & nền ảnh khớp chuẩn PDF!")
                            time.sleep(0.8)
                            st.rerun()

                st.markdown("---")
                if st.button("✨ Chuẩn hóa kích thước & nền cho TẤT CẢ ảnh hiện có", use_container_width=True):
                    with st.spinner("Đang tự động cắt viền, cân kích thước chuẩn 360×240 và đồng bộ nền #EEEEEE cho toàn bộ sản phẩm..."):
                        updated_cnt = 0
                        for i in range(len(df_bg)):
                            b64_i = str(df_bg.at[i, "HinhAnh_B64"] or "").strip()
                            if len(b64_i) > 20:
                                _, new_b64_i = process_image_match_pdf_bg(
                                    base64.b64decode(b64_i),
                                    auto_match_bg=True,
                                    tolerance=25
                                )
                                if new_b64_i:
                                    df_bg.at[i, "HinhAnh_B64"] = new_b64_i
                                    updated_cnt += 1
                        save_baogia(df_bg)
                    st.success(f"✅ Đã chuẩn hóa xong {updated_cnt} ảnh về cùng kích thước chuẩn 360×240!")
                    time.sleep(1)
                    st.rerun()

# ==============================================================================
# TAB 3: NẠP DỮ LIỆU + HÌNH ẢNH TỪ FILE EXCEL GỐC
# ==============================================================================
elif st.session_state["bg_nav"] == nav_tabs[2]:
    with st.container(border=True):
        st.subheader("📥 Nạp Dữ Liệu & Hình Ảnh Từ File Excel Bảng Báo Giá")
        st.write("Tải lên file **`CTY - Bang Bao Gia WANCHI 230326 ( có công thức ).xlsx`** — hệ thống sẽ tự lấy Giá Đại Lý (Cột I), tính Giá Công Ty (`= Giá Đại Lý / 0.55`) và trích xuất, cân kích thước chuẩn cho toàn bộ hình ảnh nhúng.")

        excel_match_bg = st.checkbox("✨ Tự khớp nền PDF (#EEEEEE) & cân kích thước chuẩn (360×240)", value=True)
        up_excel = st.file_uploader("Chọn file Excel (.xlsx):", type=["xlsx"])
        if up_excel is not None:
            with st.spinner("Đang đọc dữ liệu và chuẩn hóa hình ảnh từ Excel..."):
                df_parsed = parse_excel_baogia(up_excel, sheet_name="Page 1", auto_match_bg=excel_match_bg)

            if df_parsed.empty:
                st.error("⚠️ Không tìm thấy dữ liệu sản phẩm trong file Excel này.")
            else:
                so_anh = int((df_parsed["HinhAnh_B64"].astype(str).str.len() > 20).sum())
                st.success(f"🎉 Đã đọc thành công **{len(df_parsed)} sản phẩm** (trích xuất & chuẩn hóa được **{so_anh} hình ảnh**)!")

                df_prev = df_parsed.copy()
                df_prev["Ảnh"] = df_prev["HinhAnh_B64"].apply(b64_to_data_uri)
                st.dataframe(
                    df_prev[["STT", "Ảnh", "Mã SP", "Diễn giải", "Kích thước", "Giá gốc", "Đơn giá", "Lốc"]],
                    hide_index=True,
                    use_container_width=True,
                    column_config={
                        "Ảnh": st.column_config.ImageColumn("Hình ảnh", width="small"),
                        "Giá gốc": st.column_config.NumberColumn("Giá Đại Lý", format="%,.0f"),
                        "Đơn giá": st.column_config.NumberColumn("Giá Công Ty (/0.55)", format="%,.0f"),
                    }
                )

                mode_import = st.radio(
                    "Chế độ lưu vào Database:",
                    ["Ghi đè toàn bộ bảng báo giá hiện tại", "Nối thêm vào cuối bảng hiện tại"],
                    horizontal=True
                )

                if st.button("🚀 XÁC NHẬN LƯU LÊN DATABASE NEON", type="primary", use_container_width=True):
                    with st.spinner("Đang lưu lên đám mây Neon..."):
                        if mode_import.startswith("Nối thêm") and not df_bg.empty:
                            max_stt = int(df_bg["STT"].max())
                            df_parsed["STT"] = range(max_stt + 1, max_stt + 1 + len(df_parsed))
                            df_final = pd.concat([df_bg, df_parsed], ignore_index=True)
                        else:
                            df_final = df_parsed
                        save_baogia(df_final)
                    st.success("✅ Đã lưu toàn bộ dữ liệu thành công!")
                    time.sleep(1)
                    st.session_state["bg_nav"] = nav_tabs[0]
                    st.rerun()
