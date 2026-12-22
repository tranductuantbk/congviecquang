import streamlit as st
import pandas as pd
import openpyxl
from PIL import Image
from fpdf import FPDF
from sqlalchemy import text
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
# CSS ĐỒNG BỘ GIAO DIỆN GỌN ĐẸP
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
# KẾT NỐI NEON (POSTGRESQL)
# (Nếu bạn đã dùng db_manager.py thì có thể thay bằng load_data/save_data của db_manager)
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
        df = conn.query(f'SELECT * FROM "{TABLE_NAME}"', ttl=0)
        return df
    except Exception:
        return pd.DataFrame(columns=COLS_BAOGIA)

def load_baogia():
    df = fetch_baogia()
    if df is None or df.empty:
        return pd.DataFrame(columns=COLS_BAOGIA)
    for col in COLS_BAOGIA:
        if col not in df.columns:
            if col == "Hệ số chia":
                df[col] = 0.95
            elif col == "Hệ số nhân":
                df[col] = 2.0
            elif col in ("STT", "Giá gốc", "Đơn giá"):
                df[col] = 0
            else:
                df[col] = ""
    df = df[COLS_BAOGIA].copy()
    df["STT"] = pd.to_numeric(df["STT"], errors="coerce").fillna(0).astype(int)
    df["Giá gốc"] = pd.to_numeric(df["Giá gốc"], errors="coerce").fillna(0.0)
    df["Hệ số chia"] = pd.to_numeric(df["Hệ số chia"], errors="coerce").fillna(0.95)
    df["Hệ số nhân"] = pd.to_numeric(df["Hệ số nhân"], errors="coerce").fillna(2.0)
    df["Đơn giá"] = pd.to_numeric(df["Đơn giá"], errors="coerce").fillna(0.0)
    df["HinhAnh_B64"] = df["HinhAnh_B64"].fillna("")
    return df.sort_values("STT").reset_index(drop=True)

def save_baogia(df):
    df_save = df[COLS_BAOGIA].copy()
    df_save = df_save.sort_values("STT").reset_index(drop=True)
    df_save.to_sql(TABLE_NAME, con=conn.engine, if_exists="replace", index=False)
    fetch_baogia.clear()

# ==========================================
# TIỆN ÍCH XỬ LÝ ẢNH & CÔNG THỨC GIÁ
# ==========================================
def calc_unit_price(gia_goc, he_so_chia=0.95, he_so_nhan=2.0):
    """Đúng công thức Excel: J = I / 0.95 ; K = J * 2"""
    try:
        g = float(gia_goc)
        hs_c = float(he_so_chia) if float(he_so_chia) > 0 else 0.95
        hs_n = float(he_so_nhan) if float(he_so_nhan) > 0 else 2.0
        return round((g / hs_c) * hs_n)
    except Exception:
        return 0

def compress_image_to_b64(img_bytes, max_size=(260, 260)):
    """Nén ảnh sản phẩm gọn nhẹ để lưu DB và hiển thị sắc nét trên PDF"""
    try:
        im = Image.open(io.BytesIO(img_bytes))
        if im.mode in ("RGBA", "P"):
            bg = Image.new("RGB", im.size, (255, 255, 255))
            if im.mode == "P":
                im = im.convert("RGBA")
            bg.paste(im, mask=im.split()[-1] if im.mode == "RGBA" else None)
            im = bg
        else:
            im = im.convert("RGB")
        im.thumbnail(max_size, Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=88, optimize=True)
        return base64.b64encode(buf.getvalue()).decode("utf-8")
    except Exception:
        return ""

def b64_to_data_uri(b64_str):
    if b64_str and str(b64_str).strip():
        return f"data:image/jpeg;base64,{b64_str}"
    return None

def parse_excel_baogia(uploaded_file, sheet_name="Page 1"):
    """Đọc toàn bộ dữ liệu + công thức + hình ảnh nhúng từ file Excel gốc WANCHI"""
    raw_bytes = uploaded_file.getvalue()
    wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
    if sheet_name not in wb.sheetnames:
        sheet_name = wb.sheetnames[0]
    ws = wb[sheet_name]

    # 1. Gom hình ảnh theo dòng neo (anchor row, 1-indexed)
    row_images = {}
    for img in ws._images:
        try:
            anc = img.anchor
            if hasattr(anc, "_from"):
                r_idx = anc._from.row + 1
                c_idx = anc._from.col + 1
                # Bỏ qua logo/banner ở dòng 1-3, chỉ lấy ảnh sản phẩm cột A-C từ dòng 5 trở đi
                if r_idx >= 5 and c_idx <= 3:
                    img_data = img._data()
                    # Nếu cùng 1 dòng có 2 ảnh, ưu tiên ảnh chưa gán
                    if r_idx not in row_images:
                        row_images[r_idx] = compress_image_to_b64(img_data)
        except Exception:
            continue

    # 2. Đọc từng dòng sản phẩm (từ dòng 5 trở đi)
    records = []
    stt = 1
    for r in range(5, ws.max_row + 1):
        ma_sp = ws.cell(r, 1).value       # Cột A
        dien_giai = ws.cell(r, 4).value   # Cột D
        kich_thuoc = ws.cell(r, 5).value  # Cột E
        don_gia_f = ws.cell(r, 6).value   # Cột F (=K)
        loc = ws.cell(r, 7).value         # Cột G
        gia_goc_i = ws.cell(r, 9).value   # Cột I (Giá gốc)

        if dien_giai is None or str(dien_giai).strip() == "":
            continue

        ma_clean = str(ma_sp).strip() if ma_sp is not None else ""
        dg_clean = str(dien_giai).strip()
        kt_clean = str(kich_thuoc).replace("\n", " ").strip() if kich_thuoc is not None else ""
        loc_clean = str(loc).strip() if loc is not None else ""

        try:
            gia_goc_val = float(gia_goc_i) if gia_goc_i is not None else 0.0
        except Exception:
            gia_goc_val = 0.0

        if gia_goc_val > 0:
            don_gia_val = calc_unit_price(gia_goc_val, 0.95, 2.0)
        else:
            try:
                don_gia_val = round(float(don_gia_f)) if don_gia_f is not None else 0
            except Exception:
                don_gia_val = 0

        records.append({
            "STT": stt,
            "Mã SP": ma_clean,
            "Diễn giải": dg_clean,
            "Kích thước": kt_clean,
            "Lốc": loc_clean,
            "Giá gốc": gia_goc_val,
            "Hệ số chia": 0.95,
            "Hệ số nhân": 2.0,
            "Đơn giá": don_gia_val,
            "HinhAnh_B64": row_images.get(r, "")
        })
        stt += 1

    return pd.DataFrame(records, columns=COLS_BAOGIA)

# ==========================================
# HÀM XUẤT PDF GIỐNG MẪU EXCEL WANCHI
# ==========================================
def remove_accents(input_str):
    s = str(input_str).replace("Đ", "D").replace("đ", "d")
    nfkd_form = unicodedata.normalize("NFKD", s)
    return "".join([c for c in nfkd_form if not unicodedata.combining(c)])

class WanchiQuotePDF(FPDF):
    def __init__(self, date_label="", customer_name="", font_name="Arial"):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.date_label = date_label
        self.customer_name = customer_name
        self.font_name = font_name
        self.col_widths = [38, 66, 36, 28, 22]  # Tổng = 190mm (A4 210mm - 20mm lề)
        self.headers = ["Hình ảnh / Mã SP", "Diễn giải", "Kích thước", "Đơn giá", "Lốc"]

    def txt(self, s):
        return remove_accents(str(s)) if self.font_name == "Arial" else str(s)

    def header(self):
        # Banner / Logo đầu trang
        banner_path = "banner_wanchi.png"
        logo_path = "logo.png"

        if os.path.exists(banner_path):
            self.image(banner_path, x=10, y=8, w=190)
            self.set_y(30)
            if self.date_label:
                self.set_xy(155, 13)
                self.set_font(self.font_name, "B", 13)
                self.set_text_color(255, 255, 255)
                self.cell(42, 8, self.txt(self.date_label), align="R")
                self.set_text_color(0, 0, 0)
            self.set_y(32)
        else:
            # Header chuẩn khi dùng logo.png (đồng bộ với module Khuôn Mẫu)
            if os.path.exists(logo_path):
                self.image(logo_path, x=10, y=8, w=36)
                info_x = 50
            else:
                info_x = 10

            self.set_xy(info_x, 9)
            self.set_font(self.font_name, "B", 13)
            self.set_text_color(20, 45, 90)
            self.cell(105, 6, self.txt("BẢNG BÁO GIÁ SẢN PHẨM WANCHI"), ln=False, align="L")

            # Ô ngày tháng nền đậm bên phải giống mẫu
            self.set_xy(162, 8)
            self.set_fill_color(30, 30, 30)
            self.set_text_color(255, 255, 255)
            self.set_font(self.font_name, "B", 11)
            self.cell(38, 9, self.txt(self.date_label), align="C", fill=True)
            self.set_text_color(0, 0, 0)

            self.set_xy(info_x, 16)
            self.set_font(self.font_name, "", 8.5)
            self.cell(0, 4.5, self.txt("775 Võ Hữu Lợi, Xã Lê Minh Xuân, Huyện Bình Chánh, TP.HCM  |  SĐT: 0937.572.577"), ln=True)
            if self.customer_name:
                self.set_x(info_x)
                self.set_font(self.font_name, "B", 9)
                self.cell(0, 5, self.txt(f"Kính gửi: {self.customer_name}"), ln=True)
            self.set_y(27)

        # Vẽ hàng tiêu đề bảng lặp lại ở mọi trang
        self.set_x(10)
        self.set_fill_color(30, 58, 108)  # Xanh navy chuyên nghiệp
        self.set_text_color(255, 255, 255)
        self.set_draw_color(180, 180, 180)
        self.set_font(self.font_name, "B", 9)
        for i, h in enumerate(self.headers):
            self.cell(self.col_widths[i], 9, self.txt(h), border=1, align="C", fill=True)
        self.ln()
        self.set_text_color(0, 0, 0)

    def footer(self):
        self.set_y(-12)
        self.set_font(self.font_name, "", 8)
        self.set_text_color(120, 120, 120)
        self.cell(0, 8, self.txt(f"WANCHI - Bảng báo giá {self.date_label}   |   Trang {self.page_no()}/{{nb}}"), align="C")

def generate_quote_pdf(df_print, date_label="", customer_name="", note_text=""):
    font_name = "Arial"
    pdf = WanchiQuotePDF(date_label=date_label, customer_name=customer_name, font_name="Arial")

    # Nạp font Tiếng Việt (arial.ttf & arialbd.ttf cùng thư mục chạy app)
    if os.path.exists("arial.ttf"):
        try:
            pdf.add_font("ArialVN", "", "arial.ttf", uni=True)
            if os.path.exists("arialbd.ttf"):
                pdf.add_font("ArialVN", "B", "arialbd.ttf", uni=True)
            else:
                pdf.add_font("ArialVN", "B", "arial.ttf", uni=True)
            font_name = "ArialVN"
            pdf.font_name = "ArialVN"
        except Exception:
            font_name = "Arial"
            pdf.font_name = "Arial"

    pdf.alias_nb_pages()
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    row_h = 24  # Chiều cao mỗi dòng ~ 67pt giống file Excel gốc (66.75pt)
    col_w = pdf.col_widths
    temp_files = []

    try:
        for idx, row in df_print.reset_index(drop=True).iterrows():
            # Kiểm tra tràn trang -> sang trang mới (header tự động lặp lại)
            if pdf.get_y() + row_h > 280:
                pdf.add_page()

            y0 = pdf.get_y()
            x0 = 10

            # Tô màu nền xen kẽ cực nhẹ cho dễ đọc
            if idx % 2 == 1:
                pdf.set_fill_color(247, 249, 252)
                fill_style = "DF"
            else:
                pdf.set_fill_color(255, 255, 255)
                fill_style = "DF"

            pdf.set_draw_color(195, 195, 195)

            # Vẽ khung 5 ô
            curr_x = x0
            for w in col_w:
                pdf.rect(curr_x, y0, w, row_h, style=fill_style)
                curr_x += w

            # --- CỘT 1: HÌNH ẢNH + MÃ SP ---
            ma_sp = str(row.get("Mã SP", "") or "").strip()
            b64_img = str(row.get("HinhAnh_B64", "") or "").strip()

            if b64_img:
                try:
                    img_raw = base64.b64decode(b64_img)
                    im_obj = Image.open(io.BytesIO(img_raw))
                    iw, ih = im_obj.size
                    max_w_mm = col_w[0] - 6
                    max_h_mm = row_h - 7.5  # Chừa 6mm bên dưới cho Mã SP
                    ratio = min(max_w_mm / iw, max_h_mm / ih)
                    draw_w = iw * ratio
                    draw_h = ih * ratio

                    tf = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
                    tf.write(img_raw)
                    tf.close()
                    temp_files.append(tf.name)

                    img_x = x0 + (col_w[0] - draw_w) / 2
                    img_y = y0 + 1.5 + (max_h_mm - draw_h) / 2
                    pdf.image(tf.name, x=img_x, y=img_y, w=draw_w, h=draw_h)
                except Exception:
                    pass

            # Mã SP nằm gọn phía dưới ảnh
            pdf.set_xy(x0 + 1, y0 + row_h - 5.5)
            pdf.set_font(font_name, "B", 7.5)
            pdf.set_text_color(30, 30, 30)
            pdf.cell(col_w[0] - 2, 4.5, pdf.txt(ma_sp), align="C")

            # --- CỘT 2: DIỄN GIẢI (IN ĐẬM) ---
            dien_giai = str(row.get("Diễn giải", "") or "").strip()
            pdf.set_font(font_name, "B", 8.5)
            pdf.set_text_color(0, 0, 0)
            # Căn giữa dọc ước lượng theo độ dài chữ
            dg_y = y0 + (6 if len(dien_giai) > 28 else 9.5)
            pdf.set_xy(x0 + col_w[0] + 2, dg_y)
            pdf.multi_cell(col_w[1] - 4, 4.8, pdf.txt(dien_giai), align="L")

            # --- CỘT 3: KÍCH THƯỚC ---
            kt = str(row.get("Kích thước", "") or "").strip()
            if kt and "(mm)" not in kt.lower():
                kt_disp = f"{kt}\n(mm)"
            else:
                kt_disp = kt.replace(" (mm)", "\n(mm)")
            pdf.set_font(font_name, "", 8.2)
            pdf.set_xy(x0 + col_w[0] + col_w[1] + 1, y0 + (7 if "\n" in kt_disp else 9.5))
            pdf.multi_cell(col_w[2] - 2, 4.5, pdf.txt(kt_disp), align="C")

            # --- CỘT 4: ĐƠN GIÁ (IN ĐẬM, FORMAT #,##0) ---
            try:
                gia_num = round(float(row.get("Đơn giá", 0)))
                gia_str = f"{gia_num:,.0f}"
            except Exception:
                gia_str = "0"
            pdf.set_font(font_name, "B", 9.5)
            pdf.set_text_color(15, 45, 95)
            pdf.set_xy(x0 + col_w[0] + col_w[1] + col_w[2], y0 + 8.5)
            pdf.cell(col_w[3] - 2, 7, pdf.txt(gia_str), align="R")
            pdf.set_text_color(0, 0, 0)

            # --- CỘT 5: LỐC ---
            loc_str = str(row.get("Lốc", "") or "").strip()
            pdf.set_font(font_name, "", 8.2)
            pdf.set_xy(x0 + col_w[0] + col_w[1] + col_w[2] + col_w[3], y0 + 8.5)
            pdf.cell(col_w[4], 7, pdf.txt(loc_str), align="C")

            pdf.set_y(y0 + row_h)

        # Ghi chú cuối bảng báo giá (nếu có)
        if note_text and note_text.strip():
            if pdf.get_y() + 25 > 282:
                pdf.add_page()
            pdf.ln(4)
            pdf.set_x(10)
            pdf.set_font(font_name, "B", 9)
            pdf.cell(0, 6, pdf.txt("GHI CHÚ & ĐIỀU KHOẢN BÁO GIÁ:"), ln=True)
            pdf.set_x(10)
            pdf.set_font(font_name, "", 8.5)
            pdf.multi_cell(190, 5, pdf.txt(note_text.strip()), align="L")

        out = pdf.output(dest="S")
        if isinstance(out, str):
            return out.encode("latin-1")
        return bytes(out)
    finally:
        for p in temp_files:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

# ==========================================
# KHỞI TẠO DỮ LIỆU & ĐIỀU HƯỚNG
# ==========================================
df_bg = load_baogia()

st.title("📄 Bảng Báo Giá Sản Phẩm WANCHI")

nav_tabs = [
    "📋 1. Danh Sách & Xuất PDF",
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
# TAB 1: DANH SÁCH BÁO GIÁ, CHỈNH SỬA & XUẤT PDF GỬI KHÁCH
# ==============================================================================
if st.session_state["bg_nav"] == nav_tabs[0]:
    if df_bg.empty:
        st.info("📭 Chưa có dữ liệu bảng báo giá. Hãy sang mục **📥 3. Nạp Từ File Excel** để lấy toàn bộ 65 sản phẩm + hình ảnh từ file Excel gốc của bạn chỉ trong 1 giây!")
    else:
        # Thống kê nhanh
        so_co_anh = int((df_bg["HinhAnh_B64"].astype(str).str.len() > 20).sum())
        k1, k2, k3 = st.columns(3)
        k1.metric("📦 Tổng số sản phẩm", f"{len(df_bg)} mã")
        k2.metric("🖼️ Sản phẩm đã có ảnh", f"{so_co_anh} / {len(df_bg)}")
        k3.metric("⚙️ Công thức mặc định", "(Giá gốc / 0.95) × 2")

        # Thanh tìm kiếm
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

        st.caption("💡 Sửa trực tiếp **Giá gốc** rồi bấm **💾 Lưu & Tính lại giá** để tự động cập nhật Đơn giá theo công thức Excel. Tick vào cột **Chọn** để xóa hoặc xuất PDF riêng các mẫu đã chọn.")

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
                "Giá gốc": st.column_config.NumberColumn("Giá gốc (Cột I)", format="%,.0f", width="small"),
                "Đơn giá": st.column_config.NumberColumn("Đơn giá bán", format="%,.0f đ", width="small"),
                "Lốc": st.column_config.TextColumn("Lốc", width="small"),
            },
            key="editor_baogia"
        )
        edited_bg["Chọn"] = edited_bg["Chọn"].fillna(False).astype(bool)

        is_filtering = bool(search_q.strip())
        c_act1, c_act2, c_act3 = st.columns(3)

        with c_act1:
            if st.button("💾 Lưu & Tính Lại Đơn Giá Theo Công Thức", type="primary", use_container_width=True, disabled=is_filtering):
                df_save = edited_bg.drop(columns=["Chọn", "Ảnh"]).copy()
                df_save["Đơn giá"] = df_save.apply(
                    lambda r: calc_unit_price(r["Giá gốc"], r["Hệ số chia"], r["Hệ số nhân"]) if float(r["Giá gốc"]) > 0 else round(float(r["Đơn giá"])),
                    axis=1
                )
                save_baogia(df_save)
                st.success("✅ Đã lưu và cập nhật lại toàn bộ đơn giá theo công thức!")
                time.sleep(0.8)
                st.rerun()

        with c_act2:
            if st.button("💾 Lưu (Giữ Nguyên Đơn Giá Đã Gõ Tay)", use_container_width=True, disabled=is_filtering):
                df_save = edited_bg.drop(columns=["Chọn", "Ảnh"]).copy()
                save_baogia(df_save)
                st.success("✅ Đã lưu toàn bộ chỉnh sửa!")
                time.sleep(0.8)
                st.rerun()

        with c_act3:
            if st.button("🗑️ Xóa Các Dòng Đã Chọn", use_container_width=True):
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
            st.caption("ℹ️ Xóa từ khóa trong ô tìm kiếm để bật 2 nút Lưu chỉnh sửa trực tiếp.")

        # --- KHU VỰC XUẤT FILE PDF GỬI KHÁCH ---
        st.markdown("---")
        with st.container(border=True):
            st.subheader("📤 Xuất File PDF Bảng Báo Giá Gửi Khách")
            p1, p2, p3 = st.columns([1, 1.5, 1.5])
            date_lbl = p1.text_input("Ngày / Tháng trên tiêu đề", value=datetime.now().strftime("%m/%Y"))
            cust_name = p2.text_input("Tên khách hàng (Tùy chọn)", placeholder="VD: Công ty TNHH ABC (để trống nếu báo giá chung)")
            export_scope = p3.radio(
                "Phạm vi xuất PDF:",
                ["Toàn bộ bảng báo giá", "Chỉ các sản phẩm đã tick Chọn"],
                horizontal=True
            )
            note_pdf = st.text_area(
                "Ghi chú cuối bảng báo giá (Tùy chọn):",
                value="- Đơn giá trên chưa bao gồm thuế VAT.\n- Giá có thể thay đổi theo biến động nguyên liệu nhựa mà không cần báo trước.",
                height=75
            )

            if export_scope == "Chỉ các sản phẩm đã tick Chọn":
                df_to_pdf = edited_bg[edited_bg["Chọn"] == True].drop(columns=["Chọn", "Ảnh"])
            else:
                df_to_pdf = df_bg.copy()

            if df_to_pdf.empty:
                st.warning("⚠️ Bạn đang chọn xuất theo mục đã tick nhưng chưa tick sản phẩm nào.")
            else:
                pdf_bytes = generate_quote_pdf(
                    df_to_pdf,
                    date_label=date_lbl.strip(),
                    customer_name=cust_name.strip(),
                    note_text=note_pdf
                )
                safe_date = date_lbl.replace("/", "-").strip() or datetime.now().strftime("%d-%m-%Y")
                st.download_button(
                    label=f"📄 Tải xuống PDF Bảng Báo Giá ({len(df_to_pdf)} sản phẩm)",
                    data=pdf_bytes,
                    file_name=f"Bang_Bao_Gia_WANCHI_{safe_date}.pdf",
                    mime="application/pdf",
                    type="primary",
                    use_container_width=True
                )

# ==============================================================================
# TAB 2: THÊM SẢN PHẨM MỚI HOẶC CẬP NHẬT ẢNH CHO SẢN PHẨM CŨ
# ==============================================================================
elif st.session_state["bg_nav"] == nav_tabs[1]:
    col_add, col_img = st.columns([1.2, 1], gap="medium")

    # --- KHỐI TRÁI: THÊM SẢN PHẨM MỚI ---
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

            r3c1, r3c2, r3c3 = st.columns(3)
            new_gia_goc = r3c1.number_input("Giá gốc (Cột I - VNĐ)", min_value=0, step=100, value=0)
            new_hs_chia = r3c2.number_input("Hệ số chia (mặc định 0.95)", min_value=0.01, value=0.95, step=0.01, format="%.2f")
            new_hs_nhan = r3c3.number_input("Hệ số nhân (mặc định 2.0)", min_value=0.1, value=2.0, step=0.1, format="%.2f")

            auto_price = calc_unit_price(new_gia_goc, new_hs_chia, new_hs_nhan)
            override_price = st.number_input("Ghi đè Đơn giá bán (để 0 = tự tính theo công thức)", min_value=0, step=500, value=0)
            final_price = override_price if override_price > 0 else auto_price

            st.markdown(
                f"<div class='price-preview'>💰 Giá sau chia ({new_hs_chia}): <b>{round(new_gia_goc / new_hs_chia):,} đ</b> &nbsp;|&nbsp; "
                f"Đơn giá lên báo giá: <b style='color:#1565c0; font-size:1.1rem;'>{final_price:,} đ</b></div>",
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
                        "Giá gốc": float(new_gia_goc),
                        "Hệ số chia": float(new_hs_chia),
                        "Hệ số nhân": float(new_hs_nhan),
                        "Đơn giá": float(final_price),
                        "HinhAnh_B64": b64_str
                    }])
                    df_updated = pd.concat([df_bg, new_row], ignore_index=True)
                    save_baogia(df_updated)
                    st.success(f"✅ Đã thêm sản phẩm '{new_dg.strip()}' vào bảng báo giá!")
                    time.sleep(0.8)
                    st.rerun()

    # --- KHỐI PHẢI: CẬP NHẬT / THAY ẢNH CHO SẢN PHẨM ĐÃ CÓ ---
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
        st.write("Tải lên file **`CTY - Bang Bao Gia WANCHI 230326 ( có công thức ).xlsx`** — hệ thống sẽ tự động lấy toàn bộ sản phẩm, công thức tính giá và trích xuất hình ảnh nhúng từ sheet `Page 1`.")

        up_excel = st.file_uploader("Chọn file Excel (.xlsx):", type=["xlsx"])
        if up_excel is not None:
            with st.spinner("Đang đọc dữ liệu và trích xuất hình ảnh từ Excel..."):
                df_parsed = parse_excel_baogia(up_excel, sheet_name="Page 1")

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
                        "Giá gốc": st.column_config.NumberColumn("Giá gốc (I)", format="%,.0f"),
                        "Đơn giá": st.column_config.NumberColumn("Đơn giá bán", format="%,.0f đ"),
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
                    st.success("✅ Đã lưu toàn bộ dữ liệu và hình ảnh thành công! Bạn có thể sang Tab 1 để xem và xuất PDF ngay.")
                    time.sleep(1)
                    st.session_state["bg_nav"] = nav_tabs[0]
                    st.rerun()
