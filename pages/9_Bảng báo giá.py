import streamlit as st
import pandas as pd
import openpyxl
from PIL import Image, ImageDraw
from fpdf import FPDF
from datetime import datetime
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
                df[col] = 0.57  # 0.95 * 0.6 (khớp 100% PDF CTY mới nhất)
            elif col == "Hệ số nhân":
                df[col] = 1.0
            elif col in ("STT", "Giá gốc", "Đơn giá"):
                df[col] = 0
            else:
                df[col] = ""
    df = df[COLS_BAOGIA].copy()
    df["STT"] = pd.to_numeric(df["STT"], errors="coerce").fillna(0).astype(int)
    df["Giá gốc"] = pd.to_numeric(df["Giá gốc"], errors="coerce").fillna(0.0)
    df["Hệ số chia"] = pd.to_numeric(df["Hệ số chia"], errors="coerce").fillna(0.57)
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
# TIỆN ÍCH TÍNH GIÁ, ĐỊNH DẠNG & XỬ LÝ ẢNH
# ==========================================
def fmt_vnd_dot(val):
    """Định dạng số kiểu Việt Nam dùng dấu chấm giống file PDF mẫu: 1.298, 213.807"""
    try:
        return f"{round(float(val)):,.0f}".replace(",", ".")
    except Exception:
        return "0"

def calc_cty_price(gia_dai_ly, mode="cty_pdf", hs_chia=0.57, hs_nhan=1.0):
    """
    - cty_pdf: Giá Đại Lý / 0.95 / 0.6 (= Giá Đại Lý / 0.57) -> khớp 100% file CTY PDF
    - excel_x2: (Giá Đại Lý / 0.95) * 2 -> khớp file Excel công thức cũ
    - custom: (Giá Đại Lý / hs_chia) * hs_nhan
    """
    try:
        g = float(gia_dai_ly)
        if mode == "cty_pdf":
            return round((g / 0.95) / 0.6)
        elif mode == "excel_x2":
            return round((g / 0.95) * 2.0)
        else:
            c = float(hs_chia) if float(hs_chia) > 0 else 0.57
            n = float(hs_nhan) if float(hs_nhan) > 0 else 1.0
            return round((g / c) * n)
    except Exception:
        return 0

def compress_image_to_b64(img_bytes, max_size=(300, 300)):
    """Nén ảnh sản phẩm sắc nét trên nền xám nhạt #EEEEEE giống cột 1 của mẫu CTY"""
    try:
        im = Image.open(io.BytesIO(img_bytes))
        if im.mode in ("RGBA", "P"):
            bg = Image.new("RGB", im.size, (238, 238, 238))
            if im.mode == "P":
                im = im.convert("RGBA")
            bg.paste(im, mask=im.split()[-1] if im.mode == "RGBA" else None)
            im = bg
        else:
            im = im.convert("RGB")
        im.thumbnail(max_size, Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=90, optimize=True)
        return base64.b64encode(buf.getvalue()).decode("utf-8")
    except Exception:
        return ""

def b64_to_data_uri(b64_str):
    if b64_str and str(b64_str).strip():
        return f"data:image/jpeg;base64,{b64_str}"
    return None

def parse_excel_baogia(uploaded_file, sheet_name="Page 1", price_mode="cty_pdf"):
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
                        row_images[r_idx] = compress_image_to_b64(img._data())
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
            don_gia_cty = calc_cty_price(gia_dl_val, mode=price_mode)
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
            "Hệ số chia": 0.57 if price_mode == "cty_pdf" else 0.95,
            "Hệ số nhân": 1.0 if price_mode == "cty_pdf" else 2.0,
            "Đơn giá": don_gia_cty,
            "HinhAnh_B64": row_images.get(r, "")
        })
        stt += 1

    return pd.DataFrame(records, columns=COLS_BAOGIA)

# ==========================================
# TẠO ẢNH BANNER WANCHI SẮC NÉT (300 DPI)
# Giống mẫu CTY: Trắng + Logo trái | Dải vát chéo Xám -> Đen phải
# ==========================================
def build_cty_banner_image(logo_path="logo.png"):
    w, h = 2300, 290
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    # 3 lớp vát chéo Xám sáng -> Xám đậm -> Đen giống file CTY mẫu
    draw.polygon([(620, 0), (w, 0), (w, h), (520, h)], fill=(135, 135, 135))
    draw.polygon([(665, 0), (w, 0), (w, h), (565, h)], fill=(88, 88, 88))
    draw.polygon([(720, 0), (w, 0), (w, h), (620, h)], fill=(22, 22, 22))

    # Dán logo WANCHI vào vùng trắng bên trái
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
# MẪU 1: XUẤT PDF BẢNG GIÁ CÔNG TY (CÓ ẢNH + BANNER VÁT CHÉO)
# Khớp CTY - Bang Bao Gia WANCHI 230326.pdf
# ==========================================
class WanchiCtyPDF(FPDF):
    def __init__(self, date_label="04/2026", banner_path=None):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.date_label = date_label
        self.banner_path = banner_path
        self.font_name = "Arial"
        # Tổng = 190mm (x=10..200)
        self.col_widths = [44, 68, 32, 24, 22]

    def txt(self, s):
        return remove_accents(str(s)) if self.font_name == "Arial" else str(s)

    def header(self):
        # 1. Banner đầu trang (x=7..203, rộng 196mm, cao ~24.7mm)
        if self.banner_path and os.path.exists(self.banner_path):
            self.image(self.banner_path, x=7, y=5, w=196, h=24.7)
            if not os.path.exists("logo.png"):
                self.set_xy(13, 12)
                self.set_font(self.font_name, "B", 16)
                self.set_text_color(20, 20, 20)
                self.cell(45, 10, "WANCHI", align="L")

            # Chữ tháng/năm (VD: 04/2026) màu trắng sáng ở góc phải trên nền đen
            if self.date_label:
                self.set_xy(140, 12.5)
                self.set_font(self.font_name, "B", 17)
                self.set_text_color(238, 238, 238)
                self.cell(55, 10, self.txt(self.date_label), align="R")
                self.set_text_color(0, 0, 0)

        # 2. Tiêu đề bảng (nền trắng, chữ đen in đậm 9pt giống mẫu gốc)
        y_hdr = 34.5
        h_hdr = 13.5
        x0 = 10
        self.set_text_color(0, 0, 0)
        self.set_draw_color(210, 210, 210)
        self.set_line_width(0.25)

        # Cột 1: Hình ảnh / Mã SP (2 dòng)
        self.set_font(self.font_name, "B", 9)
        self.set_xy(x0, y_hdr + 2.0)
        self.cell(self.col_widths[0], 4.5, self.txt("Hình ảnh"), align="C")
        self.set_xy(x0, y_hdr + 6.8)
        self.cell(self.col_widths[0], 4.5, self.txt("Mã SP"), align="C")

        # Cột 2: Diễn giải
        self.set_xy(x0 + self.col_widths[0] + 3, y_hdr + 4.3)
        self.cell(self.col_widths[1] - 3, 5, self.txt("Diễn giải"), align="L")

        # Cột 3: Kích thước
        self.set_xy(x0 + self.col_widths[0] + self.col_widths[1], y_hdr + 4.3)
        self.cell(self.col_widths[2], 5, self.txt("Kích thước"), align="C")

        # Cột 4: Đơn giá
        self.set_xy(x0 + self.col_widths[0] + self.col_widths[1] + self.col_widths[2], y_hdr + 4.3)
        self.cell(self.col_widths[3], 5, self.txt("Đơn giá"), align="C")

        # Cột 5: Lốc
        self.set_font(self.font_name, "B", 8.5)
        self.set_xy(x0 + sum(self.col_widths[:4]), y_hdr + 4.3)
        self.cell(self.col_widths[4], 5, self.txt("Lốc"), align="C")

        # Đường kẻ dưới tiêu đề
        self.line(x0, y_hdr + h_hdr, x0 + sum(self.col_widths), y_hdr + h_hdr)
        self.set_y(y_hdr + h_hdr)

def generate_cty_pdf(df_print, date_label="04/2026"):
    temp_files = []
    # Dùng banner_wanchi.png nếu user tự đặt, nếu không tự vẽ banner sắc nét chuẩn mẫu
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

    row_h = 22.8  # Đúng 10 sản phẩm / trang giống file CTY mẫu
    col_w = pdf.col_widths
    x0 = 10

    try:
        for _, row in df_print.reset_index(drop=True).iterrows():
            if pdf.get_y() + row_h > 282:
                pdf.add_page()

            y0 = pdf.get_y()

            # Nền xám nhạt (#EEEEEE) cho riêng Cột 1 (giống y hệt mẫu CTY)
            pdf.set_fill_color(238, 238, 238)
            pdf.rect(x0, y0, col_w[0], row_h, style="F")

            # Đường kẻ ngang mảnh ngăn cách dòng (nhẹ nhàng, tinh tế)
            pdf.set_draw_color(225, 225, 225)
            pdf.set_line_width(0.2)
            pdf.line(x0, y0 + row_h, x0 + sum(col_w), y0 + row_h)

            # --- CỘT 1: HÌNH ẢNH + MÃ SP ---
            ma_sp = str(row.get("Mã SP", "") or "").strip()
            b64_img = str(row.get("HinhAnh_B64", "") or "").strip()

            if b64_img:
                try:
                    img_raw = base64.b64decode(b64_img)
                    im_obj = Image.open(io.BytesIO(img_raw))
                    iw, ih = im_obj.size
                    max_w_mm = col_w[0] - 8
                    max_h_mm = row_h - 6.5
                    ratio = min(max_w_mm / iw, max_h_mm / ih)
                    draw_w = iw * ratio
                    draw_h = ih * ratio

                    tf = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
                    tf.write(img_raw)
                    tf.close()
                    temp_files.append(tf.name)

                    img_x = x0 + (col_w[0] - draw_w) / 2
                    img_y = y0 + 1.2 + (max_h_mm - draw_h) / 2
                    pdf.image(tf.name, x=img_x, y=img_y, w=draw_w, h=draw_h)
                except Exception:
                    pass

            # Mã SP màu xám đậm (89,89,89) in đậm 8pt nằm dưới cùng cột 1
            pdf.set_xy(x0 + 1, y0 + row_h - 4.8)
            pdf.set_font(font_name, "B", 7.8)
            pdf.set_text_color(89, 89, 89)
            pdf.cell(col_w[0] - 2.5, 4.2, pdf.txt(ma_sp), align="R")

            # --- CỘT 2: DIỄN GIẢI (Đen đậm 9pt) ---
            dien_giai = str(row.get("Diễn giải", "") or "").strip()
            pdf.set_font(font_name, "B", 9)
            pdf.set_text_color(0, 0, 0)
            dg_y = y0 + (6.5 if len(dien_giai) > 30 else 9.0)
            pdf.set_xy(x0 + col_w[0] + 3, dg_y)
            pdf.multi_cell(col_w[1] - 5, 4.8, pdf.txt(dien_giai), align="L")

            # --- CỘT 3: KÍCH THƯỚC ---
            kt = str(row.get("Kích thước", "") or "").strip()
            if kt:
                kt_disp = kt.replace(" (mm)", "\n(mm)") if "(mm)" in kt.lower() else f"{kt}\n(mm)"
                pdf.set_font(font_name, "", 8.2)
                pdf.set_xy(x0 + col_w[0] + col_w[1] + 1, y0 + 6.8)
                pdf.multi_cell(col_w[2] - 2, 4.5, pdf.txt(kt_disp), align="C")

            # --- CỘT 4: ĐƠN GIÁ CÔNG TY (Đen đậm 9pt, dấu chấm) ---
            gia_str = fmt_vnd_dot(row.get("Đơn giá", 0))
            pdf.set_font(font_name, "B", 9)
            pdf.set_xy(x0 + col_w[0] + col_w[1] + col_w[2], y0 + 8.5)
            pdf.cell(col_w[3], 6, pdf.txt(gia_str), align="C")

            # --- CỘT 5: LỐC (Đen thường 8.2pt) ---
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
# MẪU 2: XUẤT PDF BẢNG GIÁ ĐẠI LÝ (4 CỘT, KHÔNG ẢNH, NGÀY ĐỎ)
# Khớp DAI LY - Bang Bao Gia WANCHI 230326.pdf
# ==========================================
class WanchiDaiLyPDF(FPDF):
    def __init__(self, date_label="23/03/2026"):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.date_label = date_label
        self.font_name = "Arial"
        # Tổng = 186mm (x=12..198)
        self.col_widths = [38, 86, 34, 28]

    def txt(self, s):
        return remove_accents(str(s)) if self.font_name == "Arial" else str(s)

    def header(self):
        x0 = 12
        total_w = sum(self.col_widths)

        # 1. Logo WANCHI bên trái
        if os.path.exists("logo.png"):
            self.image("logo.png", x=x0, y=6, w=31)
        else:
            self.set_xy(x0, 8)
            self.set_font(self.font_name, "B", 15)
            self.set_text_color(0, 0, 0)
            self.cell(35, 8, "WANCHI", align="L")

        # 2. Tiêu đề "BẢNG GIÁ ĐẠI LÝ" cỡ lớn 20pt in đậm
        self.set_xy(x0 + 36, 8)
        self.set_font(self.font_name, "B", 19)
        self.set_text_color(0, 0, 0)
        self.cell(100, 10, self.txt("BẢNG GIÁ ĐẠI LÝ"), align="L")

        # 3. Ngày báo giá MÀU ĐỎ góc trên phải (giống mẫu Đại Lý)
        if self.date_label:
            self.set_xy(x0 + total_w - 42, 13)
            self.set_font(self.font_name, "B", 12)
            self.set_text_color(220, 0, 0)
            self.cell(42, 7, self.txt(self.date_label), align="R")
            self.set_text_color(0, 0, 0)

        # 4. Hàng tiêu đề bảng (viền trên/dưới dày xám 165,165,165, không kẻ dọc bên trong)
        y_hdr = 24.0
        h_hdr = 12.0
        self.set_draw_color(165, 165, 165)

        # Viền ngang dày trên & dưới tiêu đề
        self.set_line_width(0.85)
        self.line(x0, y_hdr, x0 + total_w, y_hdr)
        self.line(x0, y_hdr + h_hdr, x0 + total_w, y_hdr + h_hdr)

        # Viền dọc 2 mép ngoài
        self.set_line_width(0.35)
        self.line(x0, y_hdr, x0, y_hdr + h_hdr)
        self.line(x0 + total_w, y_hdr, x0 + total_w, y_hdr + h_hdr)

        # Chữ tiêu đề 4 cột in đậm 12pt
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

    row_h = 14.0  # Đúng 18 sản phẩm / trang giống file Đại Lý mẫu
    col_w = pdf.col_widths
    total_w = sum(col_w)
    x0 = 12

    for _, row in df_print.reset_index(drop=True).iterrows():
        if pdf.get_y() + row_h > 288:
            pdf.add_page()

        y0 = pdf.get_y()
        pdf.set_draw_color(165, 165, 165)
        pdf.set_line_width(0.3)

        # Viền dọc ngoài trái/phải + đường kẻ ngang đáy dòng (giống mẫu gốc)
        pdf.line(x0, y0, x0, y0 + row_h)
        pdf.line(x0 + total_w, y0, x0 + total_w, y0 + row_h)
        pdf.line(x0, y0 + row_h, x0 + total_w, y0 + row_h)

        ma_sp = str(row.get("Mã SP", "") or "").strip()
        dien_giai = str(row.get("Diễn giải", "") or "").strip()
        # Giá Đại Lý lấy trực tiếp từ Cột Giá gốc (Cột I)
        gia_dl = fmt_vnd_dot(row.get("Giá gốc", 0))
        loc_str = str(row.get("Lốc", "") or "").strip()

        pdf.set_text_color(0, 0, 0)

        # Cột 1: Mã SP (Đậm 10pt)
        pdf.set_font(font_name, "B", 10)
        pdf.set_xy(x0 + 2, y0 + 4.2)
        pdf.cell(col_w[0] - 2, 5.5, pdf.txt(ma_sp), align="L")

        # Cột 2: Diễn giải (Đậm 10pt)
        pdf.set_xy(x0 + col_w[0] + 2, y0 + (2.2 if len(dien_giai) > 36 else 4.2))
        pdf.multi_cell(col_w[1] - 4, 4.8, pdf.txt(dien_giai), align="L")

        # Cột 3: Đơn giá Đại Lý (Đậm 10pt, căn giữa, dấu chấm)
        pdf.set_font(font_name, "B", 10)
        pdf.set_xy(x0 + col_w[0] + col_w[1], y0 + 4.2)
        pdf.cell(col_w[2], 5.5, pdf.txt(gia_dl), align="C")

        # Cột 4: Lốc (Thường 10pt, căn giữa)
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
        k3.metric("⚙️ Giá CTY mặc định", "Giá Đại Lý / 0.95 / 0.6")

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

        st.caption("💡 Cột **Giá Đại Lý** dùng cho file PDF Đại Lý; cột **Giá Công Ty** dùng cho file PDF Công Ty. Sửa trực tiếp trên bảng rồi bấm Lưu.")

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

        c_act1, c_act2, c_act3, c_act4 = st.columns(4)
        with c_act1:
            if st.button("💾 Lưu & Tính Giá CTY (/0.95/0.6)", type="primary", use_container_width=True, disabled=is_filtering):
                df_save = edited_bg.drop(columns=["Chọn", "Ảnh"]).copy()
                df_save["Đơn giá"] = df_save.apply(
                    lambda r: calc_cty_price(r["Giá gốc"], mode="cty_pdf") if float(r["Giá gốc"]) > 0 else round(float(r["Đơn giá"])),
                    axis=1
                )
                save_baogia(df_save)
                st.success("✅ Đã lưu & cập nhật Giá Công Ty chuẩn mẫu PDF (/0.95/0.6)!")
                time.sleep(0.8)
                st.rerun()

        with c_act2:
            if st.button("💾 Lưu & Tính Giá CTY (/0.95×2)", use_container_width=True, disabled=is_filtering):
                df_save = edited_bg.drop(columns=["Chọn", "Ảnh"]).copy()
                df_save["Đơn giá"] = df_save.apply(
                    lambda r: calc_cty_price(r["Giá gốc"], mode="excel_x2") if float(r["Giá gốc"]) > 0 else round(float(r["Đơn giá"])),
                    axis=1
                )
                save_baogia(df_save)
                st.success("✅ Đã lưu & cập nhật Giá Công Ty theo công thức (/0.95×2)!")
                time.sleep(0.8)
                st.rerun()

        with c_act3:
            if st.button("💾 Lưu (Giữ Nguyên Giá Gõ Tay)", use_container_width=True, disabled=is_filtering):
                df_save = edited_bg.drop(columns=["Chọn", "Ảnh"]).copy()
                save_baogia(df_save)
                st.success("✅ Đã lưu toàn bộ chỉnh sửa!")
                time.sleep(0.8)
                st.rerun()

        with c_act4:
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

                # --- CỘT TRÁI: MẪU BÁO GIÁ CÔNG TY ---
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

                # --- CỘT PHẢI: MẪU BÁO GIÁ ĐẠI LÝ ---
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
# TAB 2: THÊM SẢN PHẨM MỚI HOẶC CẬP NHẬT ẢNH CHO SẢN PHẨM CŨ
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
            new_gia_dl = r3c1.number_input("Giá Đại Lý (VNĐ)", min_value=0, step=100, value=0)
            ct_mode = r3c2.selectbox(
                "Công thức tính Giá Công Ty:",
                ["Chuẩn PDF CTY (Giá ĐL / 0.95 / 0.6)", "Chuẩn Excel cũ ((Giá ĐL / 0.95) × 2)"]
            )
            mode_key = "cty_pdf" if "0.6" in ct_mode else "excel_x2"
            auto_cty = calc_cty_price(new_gia_dl, mode=mode_key)

            override_cty = st.number_input("Ghi đè Giá Công Ty (để 0 = tự tính theo công thức)", min_value=0, step=500, value=0)
            final_cty = override_cty if override_cty > 0 else auto_cty

            st.markdown(
                f"<div class='price-preview'>🏪 Giá Đại Lý: <b>{fmt_vnd_dot(new_gia_dl)} đ</b> &nbsp;|&nbsp; "
                f"🏢 Giá Công Ty: <b style='color:#1565c0; font-size:1.1rem;'>{fmt_vnd_dot(final_cty)} đ</b></div>",
                unsafe_allow_html=True
            )

            st.write("")
            new_img_file = st.file_uploader("🖼️ Ảnh sản phẩm (JPG / PNG)", type=["jpg", "jpeg", "png"], key="new_sp_img")
            if new_img_file:
                st.image(new_img_file, width=140, caption="Xem trước ảnh sản phẩm")

            if st.button("💾 LƯU SẢN PHẨM MỚI", type="primary", use_container_width=True):
                if not new_dg.strip():
                    st.error("⚠️ Vui lòng nhập Diễn giải / Tên sản phẩm.")
                else:
                    b64_str = compress_image_to_b64(new_img_file.getvalue()) if new_img_file else ""
                    new_row = pd.DataFrame([{
                        "STT": int(new_stt),
                        "Mã SP": new_ma.strip(),
                        "Diễn giải": new_dg.strip(),
                        "Kích thước": new_kt.strip(),
                        "Lốc": new_loc.strip(),
                        "Giá gốc": float(new_gia_dl),
                        "Hệ số chia": 0.57 if mode_key == "cty_pdf" else 0.95,
                        "Hệ số nhân": 1.0 if mode_key == "cty_pdf" else 2.0,
                        "Đơn giá": float(final_cty),
                        "HinhAnh_B64": b64_str
                    }])
                    df_updated = pd.concat([df_bg, new_row], ignore_index=True)
                    save_baogia(df_updated)
                    st.success(f"✅ Đã thêm sản phẩm '{new_dg.strip()}' vào bảng báo giá!")
                    time.sleep(0.8)
                    st.rerun()

    with col_img:
        with st.container(border=True):
            st.subheader("🖼️ Thay Ảnh Cho Sản Phẩm Đã Có")
            if df_bg.empty:
                st.info("Chưa có sản phẩm nào trong danh sách.")
            else:
                labels = [f"{r['STT']}. {r['Mã SP']} — {r['Diễn giải']}" for _, r in df_bg.iterrows()]
                chosen_idx = st.selectbox("Chọn sản phẩm cần đổi / thêm ảnh:", range(len(labels)), format_func=lambda i: labels[i])

                curr_b64 = df_bg.at[chosen_idx, "HinhAnh_B64"]
                if curr_b64:
                    st.image(base64.b64decode(curr_b64), width=150, caption="Ảnh hiện tại")
                else:
                    st.caption("⚠️ Sản phẩm này chưa có ảnh.")

                replace_img = st.file_uploader("Tải ảnh mới (JPG / PNG):", type=["jpg", "jpeg", "png"], key="replace_sp_img")
                if replace_img:
                    st.image(replace_img, width=150, caption="Ảnh mới sẽ thay thế")
                    if st.button("✅ Cập nhật ảnh cho sản phẩm này", type="primary", use_container_width=True):
                        df_bg.at[chosen_idx, "HinhAnh_B64"] = compress_image_to_b64(replace_img.getvalue())
                        save_baogia(df_bg)
                        st.success("✅ Đã cập nhật ảnh thành công!")
                        time.sleep(0.8)
                        st.rerun()

# ==============================================================================
# TAB 3: NẠP DỮ LIỆU + HÌNH ẢNH TỪ FILE EXCEL GỐC
# ==============================================================================
elif st.session_state["bg_nav"] == nav_tabs[2]:
    with st.container(border=True):
        st.subheader("📥 Nạp Dữ Liệu & Hình Ảnh Từ File Excel Bảng Báo Giá")
        st.write("Tải lên file **`CTY - Bang Bao Gia WANCHI 230326 ( có công thức ).xlsx`** để lấy toàn bộ sản phẩm, Giá Đại Lý (Cột I) và hình ảnh nhúng.")

        import_price_mode = st.radio(
            "Chọn công thức tính Giá Công Ty khi nạp:",
            ["Chuẩn PDF CTY (Giá Đại Lý / 0.95 / 0.6)", "Chuẩn Excel cũ ((Giá Đại Lý / 0.95) × 2)"],
            horizontal=True
        )
        p_mode = "cty_pdf" if "0.6" in import_price_mode else "excel_x2"

        up_excel = st.file_uploader("Chọn file Excel (.xlsx):", type=["xlsx"])
        if up_excel is not None:
            with st.spinner("Đang đọc dữ liệu và trích xuất hình ảnh từ Excel..."):
                df_parsed = parse_excel_baogia(up_excel, sheet_name="Page 1", price_mode=p_mode)

            if df_parsed.empty:
                st.error("⚠️ Không tìm thấy dữ liệu sản phẩm trong file Excel này.")
            else:
                so_anh = int((df_parsed["HinhAnh_B64"].astype(str).str.len() > 20).sum())
                st.success(f"🎉 Đã đọc thành công **{len(df_parsed)} sản phẩm** (trích xuất được **{so_anh} hình ảnh**)!")

                df_prev = df_parsed.copy()
                df_prev["Ảnh"] = df_prev["HinhAnh_B64"].apply(b64_to_data_uri)
                st.dataframe(
                    df_prev[["STT", "Ảnh", "Mã SP", "Diễn giải", "Kích thước", "Giá gốc", "Đơn giá", "Lốc"]],
                    hide_index=True,
                    use_container_width=True,
                    column_config={
                        "Ảnh": st.column_config.ImageColumn("Hình ảnh", width="small"),
                        "Giá gốc": st.column_config.NumberColumn("Giá Đại Lý", format="%,.0f"),
                        "Đơn giá": st.column_config.NumberColumn("Giá Công Ty", format="%,.0f"),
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
