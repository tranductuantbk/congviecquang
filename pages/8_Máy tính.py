import ast
import io
import json
import os
import time
import uuid
from datetime import date, datetime

import pandas as pd
import streamlit as st
from fpdf import FPDF
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import text

# ==========================================
# CẤU HÌNH TRANG & KIỂM TRA ĐĂNG NHẬP
# ==========================================
st.set_page_config(page_title="Máy Tính Công Việc", page_icon="🧮", layout="wide")

if not st.session_state.get("logged_in", False) and not st.session_state.get("password_correct", False):
    st.warning("🔒 Bạn chưa đăng nhập! Vui lòng quay lại Trang Chủ để nhập mật khẩu.")
    st.stop()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLE_NAME = "wanchi_may_tinh"

# ==========================================
# CSS GIAO DIỆN GỌN ĐẸP, RÕ RÀNG
# ==========================================
st.markdown("""
<style>
    .block-container {
        padding-top: 1.4rem;
        padding-bottom: 2.2rem;
        max-width: 1380px;
    }
    .kpi-card {
        border-radius: 12px;
        padding: 14px 18px;
        border: 1px solid rgba(148, 163, 184, 0.28);
        background: rgba(248, 250, 252, 0.85);
        box-shadow: 0 1px 3px rgba(15, 23, 42, 0.05);
    }
    .kpi-plus {
        border-left: 5px solid #16a34a;
        background: linear-gradient(135deg, rgba(220, 252, 231, 0.55), rgba(240, 253, 244, 0.9));
    }
    .kpi-minus {
        border-left: 5px solid #dc2626;
        background: linear-gradient(135deg, rgba(254, 226, 226, 0.55), rgba(254, 242, 242, 0.9));
    }
    .kpi-net {
        border-left: 5px solid #2563eb;
        background: linear-gradient(135deg, rgba(219, 234, 254, 0.6), rgba(239, 246, 255, 0.95));
    }
    .kpi-net-neg {
        border-left: 5px solid #b91c1c;
        background: linear-gradient(135deg, rgba(254, 226, 226, 0.7), rgba(254, 242, 242, 0.95));
    }
    .kpi-label {
        font-size: 0.86rem;
        font-weight: 600;
        color: #475569;
        margin-bottom: 4px;
        text-transform: uppercase;
        letter-spacing: 0.02em;
    }
    .kpi-value {
        font-size: 1.55rem;
        font-weight: 800;
        font-variant-numeric: tabular-nums;
        line-height: 1.2;
    }
    .kpi-sub {
        font-size: 0.82rem;
        color: #64748b;
        margin-top: 4px;
    }
    .panel-header-plus {
        background: linear-gradient(90deg, #16a34a, #22c55e);
        color: #ffffff;
        padding: 10px 14px;
        border-radius: 10px;
        font-weight: 700;
        font-size: 1.02rem;
        margin-bottom: 10px;
        display: flex;
        justify-content: space-between;
        align-items: center;
    }
    .panel-header-minus {
        background: linear-gradient(90deg, #dc2626, #ef4444);
        color: #ffffff;
        padding: 10px 14px;
        border-radius: 10px;
        font-weight: 700;
        font-size: 1.02rem;
        margin-bottom: 10px;
        display: flex;
        justify-content: space-between;
        align-items: center;
    }
    .total-bar-plus {
        background-color: rgba(22, 163, 74, 0.10);
        border: 1px solid rgba(22, 163, 74, 0.35);
        color: #15803d;
        padding: 9px 14px;
        border-radius: 8px;
        font-weight: 700;
        display: flex;
        justify-content: space-between;
        margin-top: 6px;
        font-variant-numeric: tabular-nums;
    }
    .total-bar-minus {
        background-color: rgba(220, 38, 38, 0.10);
        border: 1px solid rgba(220, 38, 38, 0.35);
        color: #b91c1c;
        padding: 9px 14px;
        border-radius: 8px;
        font-weight: 700;
        display: flex;
        justify-content: space-between;
        margin-top: 6px;
        font-variant-numeric: tabular-nums;
    }
    .editing-banner {
        background-color: rgba(37, 99, 235, 0.08);
        border: 1px solid rgba(37, 99, 235, 0.3);
        border-radius: 8px;
        padding: 8px 14px;
        margin-bottom: 12px;
        font-size: 0.92rem;
    }
</style>
""", unsafe_allow_html=True)


# ==========================================
# HÀM XỬ LÝ SỐ TIỀN & ĐỊNH DẠNG
# ==========================================
_SAFE_OPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
}


def _eval_math_ast(node):
    """Đánh giá biểu thức số học đơn giản an toàn qua AST."""
    if isinstance(node, ast.Expression):
        return _eval_math_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        val = _eval_math_ast(node.operand)
        return val if isinstance(node.op, ast.UAdd) else -val
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
        left = _eval_math_ast(node.left)
        right = _eval_math_ast(node.right)
        if isinstance(node.op, ast.Div) and right == 0:
            raise ValueError("Chia cho 0")
        return _SAFE_OPS[type(node.op)](left, right)
    raise ValueError("Biểu thức không hợp lệ")


def _strip_grouped_separators(text_val: str) -> str:
    """Loại bỏ dấu phân cách hàng nghìn dạng 1.500.000 hoặc 1,500,000."""
    import re
    cleaned = re.sub(r"(?<=\d)[.,](?=\d{3}(?:\D|$))", "", text_val)
    return cleaned.replace(",", ".")


def parse_money_input(raw_value) -> float | None:
    """Chuyển chuỗi nhập (hỗ trợ 500.000 hoặc 150000*2) thành số tiền."""
    if raw_value is None:
        return None
    s = str(raw_value).strip().lower()
    if not s:
        return None
    for unit in ("vnđ", "vnd", "đ", " "):
        s = s.replace(unit, "")
    s = _strip_grouped_separators(s)
    try:
        tree = ast.parse(s, mode="eval")
        val = _eval_math_ast(tree)
        return round(float(val), 2)
    except Exception:
        return None


def format_vnd(amount: float | int, with_unit: bool = False) -> str:
    """Định dạng tiền tệ kiểu Việt Nam (dấu chấm phân cách hàng nghìn)."""
    try:
        val = float(amount)
    except (TypeError, ValueError):
        val = 0.0
    if abs(val - round(val)) < 1e-6:
        text_num = f"{round(val):,}".replace(",", ".")
    else:
        text_num = f"{val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{text_num} đ" if with_unit else text_num


def format_date_vn(date_str: str) -> str:
    """Chuyển YYYY-MM-DD sang DD/MM/YYYY."""
    try:
        return datetime.strptime(str(date_str)[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except Exception:
        return str(date_str)


def compute_running_rows(items: list[dict]) -> tuple[list[dict], float]:
    """Tính cột STT và Cộng dồn lũy kế cho danh sách các dòng."""
    running = 0.0
    rows = []
    for idx, item in enumerate(items, start=1):
        amt = float(item.get("so_tien") or 0)
        running += amt
        rows.append({
            "stt": idx,
            "noi_dung": str(item.get("noi_dung") or "").strip(),
            "so_tien": amt,
            "ghi_chu": str(item.get("ghi_chu") or "").strip(),
            "cong_don": running,
        })
    return rows, running


# ==========================================
# TẦNG LƯU TRỮ DỮ LIỆU TRỰC TUYẾN (NEON CLOUD)
# ==========================================
def _resolve_connection_name() -> str:
    """Xác định tên kết nối Neon trong secrets.toml (ưu tiên 'postgresql')."""
    try:
        conns = st.secrets.get("connections", {})
        if "postgresql" in conns:
            return "postgresql"
        if "neon" in conns:
            return "neon"
    except Exception:
        pass
    return "postgresql"


def get_neon_connection(max_retries: int = 3, delay: float = 1.5):
    """Kết nối trực tuyến tới Neon PostgreSQL (có thử lại khi DB mới khởi động)."""
    conn_name = _resolve_connection_name()
    last_err = None
    for attempt in range(max_retries):
        try:
            conn = st.connection(conn_name, type="sql")
            with conn.session as session:
                session.execute(text("SELECT 1"))
            return conn, None
        except Exception as exc:
            last_err = exc
            if attempt < max_retries - 1:
                time.sleep(delay)
    return None, str(last_err) if last_err else "Không thể kết nối tới Neon"


def ensure_neon_table(conn) -> tuple[bool, str | None]:
    """Đảm bảo bảng lưu trữ công việc đã tồn tại trên Neon."""
    if conn is None:
        return False, "Chưa có kết nối Neon"
    if st.session_state.get("mt_neon_table_ready", False):
        return True, None
    try:
        with conn.session as session:
            session.execute(text(f"""
                CREATE TABLE IF NOT EXISTS public.{TABLE_NAME} (
                    id TEXT PRIMARY KEY,
                    ten_cong_viec TEXT NOT NULL,
                    ngay TEXT NOT NULL,
                    ghi_chu_chung TEXT DEFAULT '',
                    items_cong TEXT NOT NULL,
                    items_tru TEXT NOT NULL,
                    tong_cong DOUBLE PRECISION DEFAULT 0,
                    tong_tru DOUBLE PRECISION DEFAULT 0,
                    tong_ket DOUBLE PRECISION DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
            """))
            session.commit()
        st.session_state["mt_neon_table_ready"] = True
        return True, None
    except Exception as exc:
        st.session_state["mt_neon_table_ready"] = False
        return False, str(exc)


def _normalize_job(raw: dict) -> dict:
    """Chuẩn hóa dữ liệu công việc đọc từ Neon."""
    items_cong = raw.get("items_cong", [])
    if isinstance(items_cong, str):
        try:
            items_cong = json.loads(items_cong)
        except Exception:
            items_cong = []

    items_tru = raw.get("items_tru", [])
    if isinstance(items_tru, str):
        try:
            items_tru = json.loads(items_tru)
        except Exception:
            items_tru = []

    _, tong_cong = compute_running_rows(items_cong)
    _, tong_tru = compute_running_rows(items_tru)
    return {
        "id": str(raw.get("id") or uuid.uuid4()),
        "ten_cong_viec": str(raw.get("ten_cong_viec") or "").strip(),
        "ngay": str(raw.get("ngay") or date.today().strftime("%Y-%m-%d"))[:10],
        "ghi_chu_chung": str(raw.get("ghi_chu_chung") or "").strip(),
        "items_cong": items_cong,
        "items_tru": items_tru,
        "tong_cong": tong_cong,
        "tong_tru": tong_tru,
        "tong_ket": tong_cong - tong_tru,
        "updated_at": str(raw.get("updated_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    }


def load_archived_jobs() -> tuple[list[dict], bool, str]:
    """Tải danh sách công việc đã lưu trực tiếp từ Neon PostgreSQL."""
    conn, conn_err = get_neon_connection()
    if conn is None:
        return [], False, f"Mất kết nối Neon: {conn_err}"

    ok_tbl, tbl_err = ensure_neon_table(conn)
    if not ok_tbl:
        return [], False, f"Lỗi khởi tạo bảng trên Neon: {tbl_err}"

    try:
        df = conn.query(
            f"SELECT id, ten_cong_viec, ngay, ghi_chu_chung, items_cong, items_tru, "
            f"tong_cong, tong_tru, tong_ket, updated_at FROM public.{TABLE_NAME} "
            f"ORDER BY ngay DESC, updated_at DESC",
            ttl=0,
        )
        jobs = [_normalize_job(row.to_dict()) for _, row in df.iterrows()]
        return jobs, True, "Online • Cloud (Neon)"
    except Exception as exc:
        st.session_state["mt_neon_table_ready"] = False
        return [], False, f"Lỗi đọc dữ liệu từ Neon: {exc}"


def save_archived_job(job: dict) -> tuple[bool, str]:
    """Lưu hoặc cập nhật 1 công việc trực tuyến lên Neon PostgreSQL."""
    norm = _normalize_job(job)
    norm["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn, conn_err = get_neon_connection()
    if conn is None:
        return False, f"Không thể kết nối tới Neon để lưu: {conn_err}"

    ok_tbl, tbl_err = ensure_neon_table(conn)
    if not ok_tbl:
        return False, f"Không thể khởi tạo bảng trên Neon: {tbl_err}"

    try:
        with conn.session as session:
            session.execute(
                text(f"""
                    INSERT INTO public.{TABLE_NAME} (
                        id, ten_cong_viec, ngay, ghi_chu_chung,
                        items_cong, items_tru, tong_cong, tong_tru, tong_ket, updated_at
                    ) VALUES (
                        :id, :ten_cong_viec, :ngay, :ghi_chu_chung,
                        :items_cong, :items_tru, :tong_cong, :tong_tru, :tong_ket, :updated_at
                    )
                    ON CONFLICT (id) DO UPDATE SET
                        ten_cong_viec = EXCLUDED.ten_cong_viec,
                        ngay = EXCLUDED.ngay,
                        ghi_chu_chung = EXCLUDED.ghi_chu_chung,
                        items_cong = EXCLUDED.items_cong,
                        items_tru = EXCLUDED.items_tru,
                        tong_cong = EXCLUDED.tong_cong,
                        tong_tru = EXCLUDED.tong_tru,
                        tong_ket = EXCLUDED.tong_ket,
                        updated_at = EXCLUDED.updated_at
                """),
                {
                    "id": norm["id"],
                    "ten_cong_viec": norm["ten_cong_viec"],
                    "ngay": norm["ngay"],
                    "ghi_chu_chung": norm["ghi_chu_chung"],
                    "items_cong": json.dumps(norm["items_cong"], ensure_ascii=False),
                    "items_tru": json.dumps(norm["items_tru"], ensure_ascii=False),
                    "tong_cong": norm["tong_cong"],
                    "tong_tru": norm["tong_tru"],
                    "tong_ket": norm["tong_ket"],
                    "updated_at": norm["updated_at"],
                },
            )
            session.commit()
        return True, "Đã lưu dữ liệu trực tuyến lên Neon!"
    except Exception as exc:
        return False, f"Lỗi khi lưu dữ liệu lên Neon: {exc}"


def delete_archived_job(job_id: str) -> tuple[bool, str]:
    """Xóa 1 công việc khỏi Neon PostgreSQL."""
    conn, conn_err = get_neon_connection()
    if conn is None:
        return False, f"Không thể kết nối tới Neon để xóa: {conn_err}"

    ok_tbl, tbl_err = ensure_neon_table(conn)
    if not ok_tbl:
        return False, f"Không thể kiểm tra bảng trên Neon: {tbl_err}"

    try:
        with conn.session as session:
            session.execute(
                text(f"DELETE FROM public.{TABLE_NAME} WHERE id = :id"),
                {"id": str(job_id)},
            )
            session.commit()
        return True, "Đã xóa công việc trên Neon!"
    except Exception as exc:
        return False, f"Lỗi khi xóa công việc trên Neon: {exc}"


# ==========================================
# TÌM FONT TIẾNG VIỆT & XUẤT FILE (PNG / PDF)
# ==========================================
def find_unicode_fonts() -> tuple[str | None, str | None]:
    """Tìm cặp font (Regular, Bold) hỗ trợ đầy đủ tiếng Việt trên Windows/Linux."""
    candidates = [
        (os.path.join(BASE_DIR, "arial.ttf"), os.path.join(BASE_DIR, "arialbd.ttf")),
        (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf"),
        (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
        (r"C:\Windows\Fonts\tahoma.ttf", r"C:\Windows\Fonts\tahomabd.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    ]
    for reg, bold in candidates:
        if os.path.exists(reg):
            return reg, (bold if os.path.exists(bold) else reg)

    try:
        import matplotlib
        mpl_font_dir = os.path.join(os.path.dirname(matplotlib.__file__), "mpl-data", "fonts", "ttf")
        reg = os.path.join(mpl_font_dir, "DejaVuSans.ttf")
        bold = os.path.join(mpl_font_dir, "DejaVuSans-Bold.ttf")
        if os.path.exists(reg):
            return reg, (bold if os.path.exists(bold) else reg)
    except Exception:
        pass
    return None, None


def _load_pil_font(font_path: str | None, size: int):
    if font_path and os.path.exists(font_path):
        try:
            return ImageFont.truetype(font_path, size)
        except Exception:
            pass
    return ImageFont.load_default()


def _wrap_text_pil(draw: ImageDraw.ImageDraw, text_str: str, font, max_width: int) -> list[str]:
    """Ngắt dòng tự động theo pixel để chữ không tràn ô khi vẽ ảnh."""
    if not text_str:
        return [""]
    lines = []
    for paragraph in str(text_str).splitlines():
        words = paragraph.split(" ")
        current = ""
        for word in words:
            candidate = word if not current else f"{current} {word}"
            bbox = draw.textbbox((0, 0), candidate, font=font)
            if (bbox[2] - bbox[0]) <= max_width:
                current = candidate
            else:
                if current:
                    lines.append(current)
                    current = word
                else:
                    # Cắt từ quá dài không có khoảng trắng
                    chunk = ""
                    for ch in word:
                        test = chunk + ch
                        b = draw.textbbox((0, 0), test, font=font)
                        if (b[2] - b[0]) <= max_width or not chunk:
                            chunk = test
                        else:
                            lines.append(chunk)
                            chunk = ch
                    current = chunk
        if current or not paragraph:
            lines.append(current)
    return lines or [""]


def _draw_aligned_text(draw: ImageDraw.ImageDraw, box, text_str: str, font, fill, align="left", padding_x=10, padding_y=9, line_gap=4):
    """Vẽ văn bản nhiều dòng căn trái / phải / giữa trong một ô."""
    x0, y0, x1, _ = box
    max_w = max(10, (x1 - x0) - 2 * padding_x)
    lines = _wrap_text_pil(draw, text_str, font, max_w)
    sample_bbox = draw.textbbox((0, 0), "Ág", font=font)
    line_h = (sample_bbox[3] - sample_bbox[1]) + line_gap

    curr_y = y0 + padding_y
    for ln in lines:
        bbox = draw.textbbox((0, 0), ln, font=font)
        text_w = bbox[2] - bbox[0]
        if align == "right":
            tx = x1 - padding_x - text_w
        elif align == "center":
            tx = x0 + ((x1 - x0) - text_w) / 2
        else:
            tx = x0 + padding_x
        draw.text((tx, curr_y), ln, font=font, fill=fill)
        curr_y += line_h
    return len(lines) * line_h + 2 * padding_y


def _measure_row_height(draw, row_vals, fonts, col_widths, aligns, padding_x=10, padding_y=9, line_gap=4) -> int:
    max_lines = 1
    sample_bbox = draw.textbbox((0, 0), "Ág", font=fonts[0])
    line_h = (sample_bbox[3] - sample_bbox[1]) + line_gap
    for val, cw, font in zip(row_vals, col_widths, fonts):
        lines = _wrap_text_pil(draw, str(val), font, max(10, cw - 2 * padding_x))
        if len(lines) > max_lines:
            max_lines = len(lines)
    return max(38, max_lines * line_h + 2 * padding_y)


def export_job_to_png(job: dict) -> bytes:
    """Xuất bảng tính Cộng/Trừ sang hình ảnh PNG độ nét cao, thể hiện rõ tổng số."""
    norm = _normalize_job(job)
    rows_cong, tong_cong = compute_running_rows(norm["items_cong"])
    rows_tru, tong_tru = compute_running_rows(norm["items_tru"])
    tong_ket = tong_cong - tong_tru

    reg_path, bold_path = find_unicode_fonts()
    f_title = _load_pil_font(bold_path, 30)
    f_sub = _load_pil_font(reg_path, 17)
    f_job = _load_pil_font(bold_path, 22)
    f_kpi_lbl = _load_pil_font(bold_path, 15)
    f_kpi_val = _load_pil_font(bold_path, 28)
    f_sec = _load_pil_font(bold_path, 19)
    f_th = _load_pil_font(bold_path, 15)
    f_td = _load_pil_font(reg_path, 15)
    f_td_bold = _load_pil_font(bold_path, 15)
    f_grand_lbl = _load_pil_font(bold_path, 18)
    f_grand_val = _load_pil_font(bold_path, 28)

    width = 1600
    margin = 40
    gap = 36
    half_w = (width - 2 * margin - gap) // 2  # 742 px mỗi bảng

    # Khởi tạo ImageDraw tạm để đo chiều cao & độ rộng cột số tiền chính xác
    tmp_img = Image.new("RGB", (width, 200), "#F8FAFC")
    tmp_draw = ImageDraw.Draw(tmp_img)

    all_rows = rows_cong + rows_tru
    max_money_w = max(
        [tmp_draw.textbbox((0, 0), "Số tiền", font=f_th)[2]]
        + [tmp_draw.textbbox((0, 0), format_vnd(r["so_tien"]), font=f_td_bold)[2] for r in all_rows]
    )
    max_cum_w = max(
        [tmp_draw.textbbox((0, 0), "Cộng dồn", font=f_th)[2]]
        + [tmp_draw.textbbox((0, 0), format_vnd(r["cong_don"]), font=f_td_bold)[2] for r in all_rows]
        + [tmp_draw.textbbox((0, 0), f"+ {format_vnd(tong_cong)}", font=f_td_bold)[2]]
        + [tmp_draw.textbbox((0, 0), f"- {format_vnd(tong_tru)}", font=f_td_bold)[2]]
    )
    stt_w = 50
    money_w = min(max(140, max_money_w + 26), 210)
    cum_w = min(max(145, max_cum_w + 26), 220)
    nd_w = half_w - stt_w - money_w - cum_w

    # Cột trong mỗi bảng: STT | Nội dung (co giãn) | Số tiền | Cộng dồn
    col_widths = [stt_w, nd_w, money_w, cum_w]  # Tổng = half_w (742)
    aligns = ["center", "left", "right", "right"]
    headers = ["STT", "Nội dung", "Số tiền", "Cộng dồn"]

    def prepare_table_rows(rows_data):
        if not rows_data:
            return [{"vals": ["-", "Chưa có khoản nào", "0", "0"], "h": 44, "empty": True}]
        out = []
        for r in rows_data:
            vals = [
                str(r["stt"]),
                r["noi_dung"] or "-",
                format_vnd(r["so_tien"]),
                format_vnd(r["cong_don"]),
            ]
            fonts = [f_td, f_td, f_td_bold, f_td_bold]
            h = _measure_row_height(tmp_draw, vals, fonts, col_widths, aligns)
            out.append({"vals": vals, "h": h, "empty": False})
        return out

    prep_cong = prepare_table_rows(rows_cong)
    prep_tru = prepare_table_rows(rows_tru)

    note_lines = _wrap_text_pil(tmp_draw, f"Ghi chú: {norm['ghi_chu_chung']}", f_sub, width - 2 * margin - 40) if norm["ghi_chu_chung"] else []
    job_banner_h = 84 + (len(note_lines) * 24 if note_lines else 0)

    header_h = 104
    kpi_h = 108
    sec_hdr_h = 46
    th_h = 42
    tfoot_h = 46
    cong_body_h = sum(r["h"] for r in prep_cong)
    tru_body_h = sum(r["h"] for r in prep_tru)
    tables_h = max(cong_body_h, tru_body_h) + sec_hdr_h + th_h + tfoot_h
    grand_h = 98
    footer_h = 42

    total_h = (
        margin
        + header_h + 18
        + job_banner_h + 20
        + kpi_h + 24
        + tables_h + 24
        + grand_h + 18
        + footer_h
        + margin
    )

    img = Image.new("RGB", (width, total_h), "#F8FAFC")
    draw = ImageDraw.Draw(img)

    y = margin

    # 1. HEADER BAR
    draw.rounded_rectangle([margin, y, width - margin, y + header_h], radius=14, fill="#FFFFFF", outline="#CBD5E1", width=2)
    text_x = margin + 24

    draw.text((text_x, y + 20), "BẢNG TÍNH CÔNG VIỆC", font=f_title, fill="#0F172A")
    draw.text((text_x, y + 60), "Hệ thống của Quang", font=f_sub, fill="#64748B")

    date_txt = f"Ngày thực hiện: {format_date_vn(norm['ngay'])}"
    exp_txt = f"Xuất lúc: {datetime.now().strftime('%d/%m/%Y %H:%M')}"
    db1 = draw.textbbox((0, 0), date_txt, font=f_td_bold)
    db2 = draw.textbbox((0, 0), exp_txt, font=f_sub)
    draw.text((width - margin - 24 - (db1[2] - db1[0]), y + 26), date_txt, font=f_td_bold, fill="#1E293B")
    draw.text((width - margin - 24 - (db2[2] - db2[0]), y + 56), exp_txt, font=f_sub, fill="#64748B")
    y += header_h + 18

    # 2. THÔNG TIN CÔNG VIỆC
    draw.rounded_rectangle([margin, y, width - margin, y + job_banner_h], radius=12, fill="#EEF2FF", outline="#C7D2FE", width=2)
    job_name = norm["ten_cong_viec"] or "(Chưa đặt tên công việc)"
    draw.text((margin + 22, y + 18), f"CÔNG VIỆC: {job_name}", font=f_job, fill="#1E1B4B")
    draw.text((margin + 22, y + 50), f"Ngày: {format_date_vn(norm['ngay'])}   |   Số mục Cộng: {len(rows_cong)}   |   Số mục Trừ: {len(rows_tru)}", font=f_sub, fill="#4338CA")
    if note_lines:
        ny = y + 78
        for nln in note_lines:
            draw.text((margin + 22, ny), nln, font=f_sub, fill="#334155")
            ny += 24
    y += job_banner_h + 20

    # 3. 3 Ô TỔNG HỢP SỐ (KPI STRIP)
    kpi_w = (width - 2 * margin - 2 * 24) // 3
    kpis = [
        ("TỔNG CỘNG (+)", f"+ {format_vnd(tong_cong, True)}", f"{len(rows_cong)} khoản cộng", "#DCFCE7", "#86EFAC", "#15803D"),
        ("TỔNG TRỪ (-)", f"- {format_vnd(tong_tru, True)}", f"{len(rows_tru)} khoản trừ", "#FEE2E2", "#FCA5A5", "#B91C1C"),
        (
            "TỔNG KẾT (CỘNG - TRỪ)",
            format_vnd(tong_ket, True),
            "Dương (+)" if tong_ket >= 0 else "Âm (-)",
            "#DBEAFE" if tong_ket >= 0 else "#FEE2E2",
            "#93C5FD" if tong_ket >= 0 else "#FCA5A5",
            "#1D4ED8" if tong_ket >= 0 else "#B91C1C",
        ),
    ]
    for i, (lbl, val, sub, bg, border, fg) in enumerate(kpis):
        kx = margin + i * (kpi_w + 24)
        draw.rounded_rectangle([kx, y, kx + kpi_w, y + kpi_h], radius=12, fill=bg, outline=border, width=2)
        draw.text((kx + 20, y + 14), lbl, font=f_kpi_lbl, fill="#334155")
        draw.text((kx + 20, y + 40), val, font=f_kpi_val, fill=fg)
        draw.text((kx + 20, y + 78), sub, font=f_sub, fill="#475569")
    y += kpi_h + 24

    # 4. HAI BẢNG CỘNG (TRÁI) & TRỪ (PHẢI)
    def draw_side_table(start_x, start_y, title, prep_rows, total_val, header_bg, total_bg, total_fg, sign_prefix):
        cur_y = start_y
        # Banner tiêu đề bảng
        draw.rounded_rectangle([start_x, cur_y, start_x + half_w, cur_y + sec_hdr_h], radius=10, fill=header_bg)
        draw.text((start_x + 16, cur_y + 11), title, font=f_sec, fill="#FFFFFF")
        cnt_txt = f"{sign_prefix} {format_vnd(total_val, True)}"
        cb = draw.textbbox((0, 0), cnt_txt, font=f_sec)
        draw.text((start_x + half_w - 16 - (cb[2] - cb[0]), cur_y + 11), cnt_txt, font=f_sec, fill="#FFFFFF")
        cur_y += sec_hdr_h + 6

        # Header cột
        cx = start_x
        for h_txt, cw, al in zip(headers, col_widths, aligns):
            draw.rectangle([cx, cur_y, cx + cw, cur_y + th_h], fill="#E2E8F0", outline="#CBD5E1", width=1)
            _draw_aligned_text(draw, (cx, cur_y, cx + cw, cur_y + th_h), h_txt, f_th, "#0F172A", align="center" if al != "right" else "right", padding_y=11)
            cx += cw
        cur_y += th_h

        # Dữ liệu từng dòng
        for r_idx, row in enumerate(prep_rows):
            rh = row["h"]
            row_bg = "#FFFFFF" if r_idx % 2 == 0 else "#F8FAFC"
            cx = start_x
            row_fonts = [f_td, f_td, f_td_bold, f_td_bold]
            for c_idx, (val, cw, al, fn) in enumerate(zip(row["vals"], col_widths, aligns, row_fonts)):
                draw.rectangle([cx, cur_y, cx + cw, cur_y + rh], fill=row_bg, outline="#CBD5E1", width=1)
                txt_color = "#94A3B8" if row["empty"] else ("#15803D" if (c_idx in (2, 3) and sign_prefix == "+") else ("#B91C1C" if (c_idx in (2, 3) and sign_prefix == "-") else "#0F172A"))
                _draw_aligned_text(draw, (cx, cur_y, cx + cw, cur_y + rh), val, fn, txt_color, align=al)
                cx += cw
            cur_y += rh

        # Dòng tổng ở cuối bảng
        lbl_w = sum(col_widths[:3])
        draw.rectangle([start_x, cur_y, start_x + lbl_w, cur_y + tfoot_h], fill=total_bg, outline="#CBD5E1", width=1)
        draw.rectangle([start_x + lbl_w, cur_y, start_x + half_w, cur_y + tfoot_h], fill=total_bg, outline="#CBD5E1", width=1)
        lbl_foot = "TỔNG CỘNG (+):" if sign_prefix == "+" else "TỔNG TRỪ (-):"
        _draw_aligned_text(draw, (start_x, cur_y, start_x + lbl_w, cur_y + tfoot_h), lbl_foot, f_td_bold, total_fg, align="right", padding_y=12)
        _draw_aligned_text(draw, (start_x + lbl_w, cur_y, start_x + half_w, cur_y + tfoot_h), f"{sign_prefix} {format_vnd(total_val)}", f_td_bold, total_fg, align="right", padding_y=12)
        return cur_y + tfoot_h

    end_y_cong = draw_side_table(margin, y, "BÊN CỘNG (+)", prep_cong, tong_cong, "#16A34A", "#DCFCE7", "#15803D", "+")
    end_y_tru = draw_side_table(margin + half_w + gap, y, "BÊN TRỪ (-)", prep_tru, tong_tru, "#DC2626", "#FEE2E2", "#B91C1C", "-")
    y = max(end_y_cong, end_y_tru) + 24

    # 5. THANH TỔNG KẾT CUỐI CÙNG
    net_bg = "#EFF6FF" if tong_ket >= 0 else "#FEF2F2"
    net_border = "#2563EB" if tong_ket >= 0 else "#DC2626"
    net_fg = "#1D4ED8" if tong_ket >= 0 else "#B91C1C"
    draw.rounded_rectangle([margin, y, width - margin, y + grand_h], radius=14, fill=net_bg, outline=net_border, width=3)
    draw.text((margin + 28, y + 18), "TỔNG HỢP SỐ TIỀN CUỐI CÙNG", font=f_grand_lbl, fill="#0F172A")
    detail_line = f"Tổng Cộng (+):  {format_vnd(tong_cong, True)}     |     Tổng Trừ (-):  {format_vnd(tong_tru, True)}"
    draw.text((margin + 28, y + 54), detail_line, font=f_sub, fill="#334155")

    grand_val_txt = f"TỔNG CÒN LẠI:  {format_vnd(tong_ket, True)}"
    gb = draw.textbbox((0, 0), grand_val_txt, font=f_grand_val)
    draw.text((width - margin - 28 - (gb[2] - gb[0]), y + 32), grand_val_txt, font=f_grand_val, fill=net_fg)
    y += grand_h + 18

    # Footer
    foot_txt = "Tài liệu được xuất tự động từ Module Máy Tính - Hệ thống của Quang"
    fb = draw.textbbox((0, 0), foot_txt, font=f_sub)
    draw.text(((width - (fb[2] - fb[0])) // 2, y + 6), foot_txt, font=f_sub, fill="#94A3B8")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def export_job_to_pdf(job: dict) -> bytes:
    """Xuất bảng tính Cộng/Trừ sang file PDF A4 rõ đẹp, hỗ trợ nhiều trang."""
    norm = _normalize_job(job)
    rows_cong, tong_cong = compute_running_rows(norm["items_cong"])
    rows_tru, tong_tru = compute_running_rows(norm["items_tru"])
    tong_ket = tong_cong - tong_tru

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    reg_path, bold_path = find_unicode_fonts()
    if reg_path:
        pdf.add_font("VNFont", "", reg_path)
        pdf.add_font("VNFont", "B", bold_path or reg_path)
        fn = "VNFont"
    else:
        fn = "Helvetica"

    # Header
    start_x = 10
    pdf.set_xy(start_x, 11)
    pdf.set_font(fn, "B", 15)
    pdf.cell(0, 7, text="BẢNG TÍNH CÔNG VIỆC", new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(start_x)
    pdf.set_font(fn, "", 10)
    pdf.set_text_color(100, 116, 139)
    pdf.cell(0, 5, text=f"Hệ thống của Quang   |   Ngày xuất: {datetime.now().strftime('%d/%m/%Y %H:%M')}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)

    # Thông tin công việc
    pdf.set_text_color(15, 23, 42)
    pdf.set_fill_color(238, 242, 255)
    pdf.set_draw_color(199, 210, 254)
    pdf.set_font(fn, "B", 12)
    pdf.cell(190, 8, text=f"  Công việc: {norm['ten_cong_viec'] or '(Chưa đặt tên)'}", border="TLR", fill=True, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(fn, "", 10)
    pdf.cell(190, 7, text=f"  Ngày thực hiện: {format_date_vn(norm['ngay'])}", border="LR" if norm["ghi_chu_chung"] else "BLR", fill=True, new_x="LMARGIN", new_y="NEXT")
    if norm["ghi_chu_chung"]:
        pdf.multi_cell(190, 6, text=f"  Ghi chú chung: {norm['ghi_chu_chung']}", border="BLR", fill=True)
    pdf.ln(4)

    # Tóm tắt 3 ô tổng số
    box_w = 61
    gap_w = 3.5
    y_kpi = pdf.get_y()
    kpi_specs = [
        ("TỔNG CỘNG (+)", f"+ {format_vnd(tong_cong, True)}", (220, 252, 231), (21, 128, 61)),
        ("TỔNG TRỪ (-)", f"- {format_vnd(tong_tru, True)}", (254, 226, 226), (185, 28, 28)),
        ("TỔNG KẾT", format_vnd(tong_ket, True), (219, 234, 254) if tong_ket >= 0 else (254, 226, 226), (29, 78, 216) if tong_ket >= 0 else (185, 28, 28)),
    ]
    for idx, (lbl, val, bg, fg) in enumerate(kpi_specs):
        bx = 10 + idx * (box_w + gap_w)
        pdf.set_fill_color(*bg)
        pdf.set_draw_color(203, 213, 225)
        pdf.rect(bx, y_kpi, box_w, 16, style="DF")
        pdf.set_xy(bx + 3, y_kpi + 2)
        pdf.set_font(fn, "B", 8)
        pdf.set_text_color(71, 85, 105)
        pdf.cell(box_w - 6, 5, text=lbl)
        pdf.set_xy(bx + 3, y_kpi + 8)
        pdf.set_font(fn, "B", 11)
        pdf.set_text_color(*fg)
        pdf.cell(box_w - 6, 6, text=val)
    pdf.set_y(y_kpi + 21)

    def render_pdf_table(title, rows_data, total_val, hdr_rgb, foot_bg, foot_fg, sign_prefix):
        pdf.set_text_color(255, 255, 255)
        pdf.set_fill_color(*hdr_rgb)
        pdf.set_font(fn, "B", 10)
        pdf.cell(130, 8, text=f"  {title}", border=0, fill=True)
        pdf.cell(60, 8, text=f"{sign_prefix} {format_vnd(total_val, True)}  ", border=0, fill=True, align="R", new_x="LMARGIN", new_y="NEXT")

        pdf.set_font(fn, "B", 9)
        max_m_w = max([pdf.get_string_width("Số tiền")] + [pdf.get_string_width(format_vnd(r["so_tien"])) for r in rows_data])
        max_c_w = max(
            [pdf.get_string_width("Cộng dồn"), pdf.get_string_width(f"{sign_prefix} {format_vnd(total_val)}")]
            + [pdf.get_string_width(format_vnd(r["cong_don"])) for r in rows_data]
        )
        stt_w = 14
        money_w = min(max(36, max_m_w + 6), 54)
        cum_w = min(max(38, max_c_w + 6), 56)
        nd_w = 190 - stt_w - money_w - cum_w
        widths = [stt_w, nd_w, money_w, cum_w]  # Tổng = 190 mm
        cols = ["STT", "Nội dung", "Số tiền", "Cộng dồn"]
        aligns = ["C", "L", "R", "R"]

        def draw_table_header():
            pdf.set_fill_color(226, 232, 240)
            pdf.set_draw_color(203, 213, 225)
            pdf.set_text_color(15, 23, 42)
            pdf.set_font(fn, "B", 9)
            for cw, col_lbl, al in zip(widths, cols, aligns):
                pdf.cell(cw, 7, text=col_lbl, border=1, fill=True, align="C" if al != "R" else "R")
            pdf.ln()

        draw_table_header()

        if not rows_data:
            pdf.set_font(fn, "", 9)
            pdf.set_text_color(148, 163, 184)
            pdf.cell(190, 8, text="Chưa có khoản nào", border=1, align="C", new_x="LMARGIN", new_y="NEXT")
        else:
            line_h = 5.2
            for idx_r, r in enumerate(rows_data):
                vals = [
                    str(r["stt"]),
                    r["noi_dung"] or "-",
                    format_vnd(r["so_tien"]),
                    format_vnd(r["cong_don"]),
                ]
                pdf.set_font(fn, "", 9)
                max_lines = 1
                for val, cw in zip(vals, widths):
                    wrapped = pdf.multi_cell(cw - 2, line_h, text=val, dry_run=True, output="LINES")
                    max_lines = max(max_lines, len(wrapped))
                row_h = max(7, max_lines * line_h + 2)

                if pdf.get_y() + row_h > 276:
                    pdf.add_page()
                    draw_table_header()

                ry = pdf.get_y()
                rx = 10
                fill_rgb = (255, 255, 255) if idx_r % 2 == 0 else (248, 250, 252)
                for c_i, (val, cw, al) in enumerate(zip(vals, widths, aligns)):
                    pdf.set_fill_color(*fill_rgb)
                    pdf.set_draw_color(203, 213, 225)
                    pdf.rect(rx, ry, cw, row_h, style="DF")
                    pdf.set_xy(rx + 1, ry + 1)
                    if c_i in (2, 3):
                        pdf.set_font(fn, "B", 9)
                        pdf.set_text_color(*foot_fg)
                    else:
                        pdf.set_font(fn, "", 9)
                        pdf.set_text_color(15, 23, 42)
                    pdf.multi_cell(cw - 2, line_h, text=val, border=0, align=al)
                    rx += cw
                pdf.set_y(ry + row_h)

        # Tổng bảng
        pdf.set_fill_color(*foot_bg)
        pdf.set_text_color(*foot_fg)
        pdf.set_font(fn, "B", 9.5)
        lbl_foot = "TỔNG CỘNG (+):  " if sign_prefix == "+" else "TỔNG TRỪ (-):  "
        pdf.cell(sum(widths[:3]), 8, text=lbl_foot, border=1, fill=True, align="R")
        pdf.cell(widths[3], 8, text=f"{sign_prefix} {format_vnd(total_val)}", border=1, fill=True, align="R", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(5)

    render_pdf_table("BÊN CỘNG (+)", rows_cong, tong_cong, (22, 163, 74), (220, 252, 231), (21, 128, 61), "+")
    render_pdf_table("BÊN TRỪ (-)", rows_tru, tong_tru, (220, 38, 38), (254, 226, 226), (185, 28, 28), "-")

    # Tổng hợp cuối trang
    if pdf.get_y() + 18 > 276:
        pdf.add_page()
    pdf.set_fill_color(239, 246, 255) if tong_ket >= 0 else pdf.set_fill_color(254, 242, 242)
    pdf.set_draw_color(37, 99, 235) if tong_ket >= 0 else pdf.set_draw_color(220, 38, 38)
    pdf.set_text_color(29, 78, 216) if tong_ket >= 0 else pdf.set_text_color(185, 28, 28)
    pdf.set_font(fn, "B", 12)
    pdf.cell(120, 11, text="  TỔNG KẾT CUỐI CÙNG (CỘNG - TRỪ):", border="TBL", fill=True)
    pdf.cell(70, 11, text=f"{format_vnd(tong_ket, True)}  ", border="TBR", fill=True, align="R", new_x="LMARGIN", new_y="NEXT")

    return bytes(pdf.output())


# ==========================================
# KHỞI TẠO SESSION STATE CHO MÁY TÍNH
# ==========================================
def init_calculator_state():
    defaults = {
        "mt_job_id": None,
        "mt_ten_cong_viec": "",
        "mt_ngay": date.today(),
        "mt_ghi_chu_chung": "",
        "mt_cong": [],
        "mt_tru": [],
        "mt_editor_ver": 0,
        "mt_switch_to_calc_msg": None,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


def reset_calculator_state():
    st.session_state.mt_job_id = None
    st.session_state.mt_ten_cong_viec = ""
    st.session_state.mt_ngay = date.today()
    st.session_state.mt_ghi_chu_chung = ""
    st.session_state.mt_cong = []
    st.session_state.mt_tru = []
    st.session_state.mt_editor_ver += 1


def load_job_into_calculator(job: dict):
    norm = _normalize_job(job)
    st.session_state.mt_job_id = norm["id"]
    st.session_state.mt_ten_cong_viec = norm["ten_cong_viec"]
    try:
        st.session_state.mt_ngay = datetime.strptime(norm["ngay"], "%Y-%m-%d").date()
    except Exception:
        st.session_state.mt_ngay = date.today()
    st.session_state.mt_ghi_chu_chung = norm["ghi_chu_chung"]
    st.session_state.mt_cong = [dict(x) for x in norm["items_cong"]]
    st.session_state.mt_tru = [dict(x) for x in norm["items_tru"]]
    st.session_state.mt_editor_ver += 1
    st.session_state.mt_switch_to_calc_msg = f"Đã nạp công việc **{norm['ten_cong_viec']}** vào tab Máy tính để chỉnh sửa."


init_calculator_state()


# ==========================================
# COMPONENT HIỂN THỊ BÊN CỘNG / BÊN TRỪ
# ==========================================
def _calc_content_col_width(rows: list[dict], min_px: int = 95, max_px: int = 240) -> int:
    """Tính độ rộng cột Nội dung co giãn theo độ dài chữ để luôn đủ chỗ hiển thị Số tiền."""
    max_len = max((len(str(r.get("noi_dung") or "")) for r in rows), default=8)
    return min(max(min_px, max_len * 8 + 24), max_px)


def render_side_panel(side_key: str, state_key: str, title: str, is_plus: bool):
    """Vẽ khung nhập nhanh + bảng cộng dồn cho Bên Cộng hoặc Bên Trừ."""
    items = st.session_state[state_key]
    rows, total_amt = compute_running_rows(items)
    sign = "+" if is_plus else "-"
    header_cls = "panel-header-plus" if is_plus else "panel-header-minus"
    total_cls = "total-bar-plus" if is_plus else "total-bar-minus"

    st.markdown(
        f"<div class='{header_cls}'><span>{title}</span>"
        f"<span>{sign} {format_vnd(total_amt, True)}</span></div>",
        unsafe_allow_html=True,
    )

    # Khung nhập nhanh: nhập số tiền, nội dung -> bấm Enter là tự cộng dồn
    with st.form(key=f"quick_add_{side_key}", clear_on_submit=True):
        c1, c2 = st.columns([1.15, 1.85])
        raw_money = c1.text_input(
            f"Số tiền ({sign})",
            placeholder="VD: 500000 hoặc 150000*2",
        )
        noi_dung = c2.text_input(
            "Nội dung",
            placeholder="VD: Khách chuyển / Chi vật tư...",
        )
        submitted = st.form_submit_button(
            f"{'➕ Thêm vào Cộng' if is_plus else '➖ Thêm vào Trừ'}",
            type="primary" if is_plus else "secondary",
            width="stretch",
        )

    if submitted:
        parsed_val = parse_money_input(raw_money)
        if parsed_val is None or parsed_val <= 0:
            st.warning("⚠️ Vui lòng nhập số tiền hợp lệ lớn hơn 0 (VD: 500000 hoặc 150000*2).")
        else:
            st.session_state[state_key].append({
                "noi_dung": noi_dung.strip(),
                "so_tien": parsed_val,
            })
            st.session_state.mt_editor_ver += 1
            st.rerun()

    # Bảng hiển thị & chỉnh sửa trực tiếp (có cột Cộng dồn tự động)
    if rows:
        df_side = pd.DataFrame([
            {
                "Xóa": False,
                "STT": r["stt"],
                "Nội dung": r["noi_dung"],
                "Số tiền": float(r["so_tien"]),
                "Cộng dồn": format_vnd(r["cong_don"]),
            }
            for r in rows
        ])
        ver = st.session_state.mt_editor_ver
        nd_col_w = _calc_content_col_width(rows, min_px=95, max_px=240)
        edited_df = st.data_editor(
            df_side,
            hide_index=True,
            width="stretch",
            key=f"editor_{side_key}_{ver}",
            disabled=["STT", "Cộng dồn"],
            column_config={
                "Xóa": st.column_config.CheckboxColumn("Xóa", width=46),
                "STT": st.column_config.NumberColumn("STT", width=46),
                "Nội dung": st.column_config.TextColumn("Nội dung", width=nd_col_w),
                "Số tiền": st.column_config.NumberColumn("Số tiền", min_value=0.0, format="%,.0f", width=None),
                "Cộng dồn": st.column_config.TextColumn("Cộng dồn", width=None),
            },
        )

        # Kiểm tra nếu người dùng sửa trực tiếp ô Nội dung / Số tiền -> cập nhật ngay cột Cộng dồn
        new_items = []
        changed = False
        for idx, erow in edited_df.iterrows():
            nd = "" if pd.isna(erow["Nội dung"]) else str(erow["Nội dung"]).strip()
            try:
                st_val = float(erow["Số tiền"]) if pd.notnull(erow["Số tiền"]) else 0.0
            except Exception:
                st_val = 0.0
            new_items.append({"noi_dung": nd, "so_tien": st_val})

            orig = items[idx]
            if (
                nd != str(orig.get("noi_dung") or "").strip()
                or abs(st_val - float(orig.get("so_tien") or 0)) > 1e-6
            ):
                changed = True

        if changed:
            st.session_state[state_key] = new_items
            st.session_state.mt_editor_ver += 1
            st.rerun()

        # Nút xóa dòng đã chọn / xóa hết bên này
        selected_del = edited_df["Xóa"].fillna(False).astype(bool)
        b1, b2 = st.columns(2)
        if b1.button(
            f"🗑️ Xóa dòng đã chọn ({int(selected_del.sum())})",
            key=f"del_sel_{side_key}",
            disabled=not bool(selected_del.any()),
            width="stretch",
        ):
            st.session_state[state_key] = [
                it for keep, it in zip(~selected_del, items) if keep
            ]
            st.session_state.mt_editor_ver += 1
            st.rerun()

        if b2.button(
            "🧹 Xóa trắng bảng này",
            key=f"clear_{side_key}",
            width="stretch",
        ):
            st.session_state[state_key] = []
            st.session_state.mt_editor_ver += 1
            st.rerun()
    else:
        st.info(f"Chưa có dòng nào ở {'Bên Cộng (+)' if is_plus else 'Bên Trừ (-)'}. Nhập số tiền ở trên để bắt đầu cộng dồn.")

    st.markdown(
        f"<div class='{total_cls}'><span>{'TỔNG CỘNG (+)' if is_plus else 'TỔNG TRỪ (-)'} "
        f"({len(rows)} mục)</span><span>{sign} {format_vnd(total_amt, True)}</span></div>",
        unsafe_allow_html=True,
    )


def render_export_section(job_data: dict, key_prefix: str, default_preview: bool = False):
    """Khu vực chọn xuất Hình ảnh (mặc định) hoặc PDF."""
    fmt_choice = st.radio(
        "Chọn định dạng xuất file:",
        ["🖼️ Hình ảnh (PNG)", "📄 File PDF"],
        index=0,  # Mặc định là Hình ảnh
        horizontal=True,
        key=f"{key_prefix}_fmt",
    )

    safe_name = (job_data.get("ten_cong_viec") or "Bang_Tinh").strip()
    safe_name = "".join(ch if ch.isalnum() or ch in (" ", "_", "-") else "_" for ch in safe_name).strip().replace(" ", "_")
    date_tag = str(job_data.get("ngay") or date.today().strftime("%Y-%m-%d"))
    file_base = f"MayTinh_{safe_name}_{date_tag}"

    if fmt_choice.startswith("🖼️"):
        png_bytes = export_job_to_png(job_data)
        c_dl, c_prev = st.columns([1.2, 1.8])
        c_dl.download_button(
            label="⬇️ Tải xuống Hình ảnh (.PNG)",
            data=png_bytes,
            file_name=f"{file_base}.png",
            mime="image/png",
            type="primary",
            width="stretch",
            key=f"{key_prefix}_dl_png",
        )
        show_prev = c_prev.checkbox("👁️ Xem trước hình ảnh xuất ra", value=default_preview, key=f"{key_prefix}_prev_chk")
        if show_prev:
            st.image(png_bytes, caption=f"Xem trước: {job_data.get('ten_cong_viec') or 'Bảng tính'}", width="stretch")
    else:
        pdf_bytes = export_job_to_pdf(job_data)
        st.download_button(
            label="⬇️ Tải xuống File PDF (.PDF)",
            data=pdf_bytes,
            file_name=f"{file_base}.pdf",
            mime="application/pdf",
            type="primary",
            width="stretch",
            key=f"{key_prefix}_dl_pdf",
        )


# ==========================================
# TIÊU ĐỀ CHÍNH & TABS
# ==========================================
archived_jobs, neon_connected, storage_status = load_archived_jobs()

hdr_left, hdr_right = st.columns([3.0, 1.2])
with hdr_left:
    st.title("🧮 Máy Tính Công Việc (Cộng & Trừ)")
with hdr_right:
    badge_color = "#15803d" if neon_connected else "#b91c1c"
    badge_icon = "🟢" if neon_connected else "🔴"
    badge_text = "Online • Cloud (Neon)" if neon_connected else "Mất kết nối Neon"
    st.markdown(
        f"<div style='text-align:right; padding-top: 18px; font-size:0.88rem; color:{badge_color};'>"
        f"{badge_icon} Lưu trữ: <b>{badge_text}</b></div>",
        unsafe_allow_html=True,
    )

if not neon_connected:
    err_c1, err_c2 = st.columns([3.5, 1])
    err_c1.error(f"🚨 Chưa kết nối được cơ sở dữ liệu Neon ({storage_status}). Không thể tải/lưu dữ liệu trực tuyến lúc này.")
    if err_c2.button("🔄 Kết nối lại Neon", width="stretch"):
        st.session_state["mt_neon_table_ready"] = False
        st.rerun()

if st.session_state.get("mt_flash_success"):
    st.success(st.session_state.mt_flash_success)
    st.session_state.mt_flash_success = None

if st.session_state.get("mt_switch_to_calc_msg"):
    st.info(st.session_state.mt_switch_to_calc_msg)
    st.session_state.mt_switch_to_calc_msg = None

tab_calc, tab_archive = st.tabs(["🧮 Máy tính công việc", f"🗂️ Lưu trữ công việc ({len(archived_jobs)})"])

# ==========================================
# TAB 1: MÁY TÍNH CÔNG VIỆC
# ==========================================
with tab_calc:
    if st.session_state.mt_job_id:
        eb1, eb2 = st.columns([3.5, 1])
        eb1.markdown(
            f"<div class='editing-banner'>✏️ Đang chỉnh sửa công việc đã lưu: "
            f"<b>{st.session_state.mt_ten_cong_viec or '(Chưa có tên)'}</b> — "
            f"Ngày <b>{st.session_state.mt_ngay.strftime('%d/%m/%Y')}</b></div>",
            unsafe_allow_html=True,
        )
        if eb2.button("➕ Tạo công việc mới", width="stretch"):
            reset_calculator_state()
            st.rerun()

    # Thông tin công việc
    info_c1, info_c2 = st.columns([2.6, 1.2])
    st.session_state.mt_ten_cong_viec = info_c1.text_input(
        "Tên công việc (*)",
        value=st.session_state.mt_ten_cong_viec,
        placeholder="VD: Quyết toán đơn hàng A, Chi phí xưởng ngày...",
    )
    st.session_state.mt_ngay = info_c2.date_input(
        "Chọn ngày",
        value=st.session_state.mt_ngay,
        format="DD/MM/YYYY",
    )
    st.session_state.mt_ghi_chu_chung = ""

    # Thẻ tổng hợp KPI ở trên cùng
    _, tong_cong = compute_running_rows(st.session_state.mt_cong)
    _, tong_tru = compute_running_rows(st.session_state.mt_tru)
    tong_ket = tong_cong - tong_tru

    k1, k2, k3 = st.columns(3)
    k1.markdown(
        f"<div class='kpi-card kpi-plus'>"
        f"<div class='kpi-label'>➕ Tổng Cộng</div>"
        f"<div class='kpi-value' style='color:#15803d;'>+ {format_vnd(tong_cong, True)}</div>"
        f"<div class='kpi-sub'>{len(st.session_state.mt_cong)} khoản cộng vào</div>"
        f"</div>",
        unsafe_allow_html=True,
    )
    k2.markdown(
        f"<div class='kpi-card kpi-minus'>"
        f"<div class='kpi-label'>➖ Tổng Trừ</div>"
        f"<div class='kpi-value' style='color:#b91c1c;'>- {format_vnd(tong_tru, True)}</div>"
        f"<div class='kpi-sub'>{len(st.session_state.mt_tru)} khoản trừ ra</div>"
        f"</div>",
        unsafe_allow_html=True,
    )
    net_cls = "kpi-net" if tong_ket >= 0 else "kpi-net-neg"
    net_color = "#1d4ed8" if tong_ket >= 0 else "#b91c1c"
    k3.markdown(
        f"<div class='kpi-card {net_cls}'>"
        f"<div class='kpi-label'>💰 Tổng Kết (Cộng - Trừ)</div>"
        f"<div class='kpi-value' style='color:{net_color};'>{format_vnd(tong_ket, True)}</div>"
        f"<div class='kpi-sub'>{'Số dư dương (+)' if tong_ket >= 0 else 'Số dư âm (-)'}</div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    st.write("")

    # Hai cột song song: Bên Cộng & Bên Trừ
    col_plus, col_minus = st.columns(2, gap="large")
    with col_plus:
        render_side_panel("cong", "mt_cong", "➕ BẢNG CỘNG (THU / CỘNG DỒN)", is_plus=True)
    with col_minus:
        render_side_panel("tru", "mt_tru", "➖ BẢNG TRỪ (CHI / TRỪ DỒN)", is_plus=False)

    st.markdown("---")

    # Khu vực Lưu trữ & Xuất file
    act_left, act_right = st.columns([1.15, 1.85], gap="large")

    with act_left:
        st.subheader("💾 Lưu Công Việc (Neon Cloud)")
        save_label = "💾 Cập nhật lên Neon" if st.session_state.mt_job_id else "💾 Lưu lên Neon"
        if st.button(save_label, type="primary", width="stretch", disabled=not neon_connected):
            if not st.session_state.mt_ten_cong_viec.strip():
                st.error("⚠️ Vui lòng nhập **Tên công việc** trước khi lưu!")
            elif not st.session_state.mt_cong and not st.session_state.mt_tru:
                st.warning("⚠️ Bảng Cộng và Bảng Trừ đều đang trống. Hãy nhập ít nhất 1 khoản trước khi lưu.")
            else:
                job_payload = {
                    "id": st.session_state.mt_job_id or str(uuid.uuid4()),
                    "ten_cong_viec": st.session_state.mt_ten_cong_viec.strip(),
                    "ngay": st.session_state.mt_ngay.strftime("%Y-%m-%d"),
                    "ghi_chu_chung": st.session_state.mt_ghi_chu_chung.strip(),
                    "items_cong": st.session_state.mt_cong,
                    "items_tru": st.session_state.mt_tru,
                }
                ok, msg = save_archived_job(job_payload)
                if ok:
                    st.session_state.mt_job_id = job_payload["id"]
                    st.session_state.mt_flash_success = f"✅ {msg}"
                    st.rerun()
                else:
                    st.error(f"❌ {msg}")

        if st.session_state.mt_job_id:
            if st.button("📄 Lưu thành bản mới trên Neon", width="stretch", disabled=not neon_connected):
                if not st.session_state.mt_ten_cong_viec.strip():
                    st.error("⚠️ Vui lòng nhập **Tên công việc**.")
                else:
                    new_payload = {
                        "id": str(uuid.uuid4()),
                        "ten_cong_viec": st.session_state.mt_ten_cong_viec.strip(),
                        "ngay": st.session_state.mt_ngay.strftime("%Y-%m-%d"),
                        "ghi_chu_chung": st.session_state.mt_ghi_chu_chung.strip(),
                        "items_cong": st.session_state.mt_cong,
                        "items_tru": st.session_state.mt_tru,
                    }
                    ok, msg = save_archived_job(new_payload)
                    if ok:
                        st.session_state.mt_job_id = new_payload["id"]
                        st.session_state.mt_flash_success = f"✅ Đã lưu thành bản mới! ({msg})"
                        st.rerun()
                    else:
                        st.error(f"❌ {msg}")

    with act_right:
        st.subheader("📤 Xuất File (Hình Ảnh / PDF)")
        current_job_for_export = {
            "id": st.session_state.mt_job_id or "preview",
            "ten_cong_viec": st.session_state.mt_ten_cong_viec.strip() or "Bảng tính công việc",
            "ngay": st.session_state.mt_ngay.strftime("%Y-%m-%d"),
            "ghi_chu_chung": st.session_state.mt_ghi_chu_chung.strip(),
            "items_cong": st.session_state.mt_cong,
            "items_tru": st.session_state.mt_tru,
        }
        render_export_section(current_job_for_export, key_prefix="calc_exp", default_preview=False)


# ==========================================
# TAB 2: LƯU TRỮ CÔNG VIỆC ĐÃ LÀM
# ==========================================
with tab_archive:
    st.subheader("🗂️ Danh Sách Công Việc Đã Lưu Trữ")

    if not neon_connected:
        st.warning("⚠️ Chưa kết nối được tới Neon nên không thể tải danh sách công việc đã lưu.")
    elif not archived_jobs:
        st.info("📭 Chưa có công việc nào được lưu trữ trên Neon. Hãy nhập bảng tính ở tab **Máy tính công việc** và bấm **Lưu lên Neon**.")
    else:
        # Thanh tìm kiếm & lọc
        f1, f2, f3 = st.columns([2.2, 1.2, 1.2])
        kw = f1.text_input("🔍 Tìm kiếm công việc / nội dung:", placeholder="Nhập từ khóa...")
        all_months = sorted({j["ngay"][:7] for j in archived_jobs if len(j["ngay"]) >= 7}, reverse=True)
        month_filter = f2.selectbox("📅 Lọc theo tháng:", ["Tất cả"] + all_months)
        sort_opt = f3.selectbox("↕️ Sắp xếp:", ["Mới nhất trước", "Cũ nhất trước", "Tổng kết cao → thấp"])

        filtered = []
        kw_low = kw.strip().lower()
        for j in archived_jobs:
            if month_filter != "Tất cả" and not j["ngay"].startswith(month_filter):
                continue
            if kw_low:
                haystack = " ".join([
                    j["ten_cong_viec"],
                    j["ghi_chu_chung"],
                    " ".join(f"{x.get('noi_dung', '')} {x.get('ghi_chu', '')}" for x in j["items_cong"]),
                    " ".join(f"{x.get('noi_dung', '')} {x.get('ghi_chu', '')}" for x in j["items_tru"]),
                ]).lower()
                if kw_low not in haystack:
                    continue
            filtered.append(j)

        if sort_opt == "Cũ nhất trước":
            filtered.sort(key=lambda x: (x["ngay"], x["updated_at"]))
        elif sort_opt == "Tổng kết cao → thấp":
            filtered.sort(key=lambda x: x["tong_ket"], reverse=True)

        # Thống kê nhanh theo bộ lọc
        sum_c = sum(j["tong_cong"] for j in filtered)
        sum_t = sum(j["tong_tru"] for j in filtered)
        sum_k = sum(j["tong_ket"] for j in filtered)
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Số công việc", f"{len(filtered)}")
        m2.metric("Tổng Cộng tích lũy", f"+ {format_vnd(sum_c, True)}")
        m3.metric("Tổng Trừ tích lũy", f"- {format_vnd(sum_t, True)}")
        m4.metric("Tổng Kết tích lũy", format_vnd(sum_k, True))

        if not filtered:
            st.warning("Không tìm thấy công việc phù hợp với bộ lọc.")
        else:
            df_arch = pd.DataFrame([
                {
                    "Ngày": format_date_vn(j["ngay"]),
                    "Tên công việc": j["ten_cong_viec"],
                    "Mục Cộng": len(j["items_cong"]),
                    "Tổng Cộng (+)": format_vnd(j["tong_cong"], True),
                    "Mục Trừ": len(j["items_tru"]),
                    "Tổng Trừ (-)": format_vnd(j["tong_tru"], True),
                    "Tổng Kết": format_vnd(j["tong_ket"], True),
                    "Cập nhật": j["updated_at"],
                }
                for j in filtered
            ])
            st.dataframe(df_arch, width="stretch", hide_index=True)

            st.markdown("---")
            st.subheader("🔎 Xem Chi Tiết / Mở Sửa / Xuất File Công Việc Đã Lưu")

            option_labels = [
                f"{format_date_vn(j['ngay'])} — {j['ten_cong_viec']} (Tổng kết: {format_vnd(j['tong_ket'], True)})"
                for j in filtered
            ]
            sel_idx = st.selectbox(
                "Chọn công việc:",
                range(len(filtered)),
                format_func=lambda i: option_labels[i],
                key="arch_select_job",
            )
            sel_job = filtered[sel_idx]

            # Nút thao tác nhanh
            ab1, ab2, ab3 = st.columns([1.4, 1.4, 1.2])
            if ab1.button("✏️ Mở vào Máy tính để sửa", type="primary", width="stretch", key="btn_open_edit"):
                load_job_into_calculator(sel_job)
                st.rerun()

            confirm_del = ab3.checkbox("Xác nhận xóa", key=f"chk_del_{sel_job['id']}")
            if ab2.button(
                "🗑️ Xóa công việc này",
                disabled=not confirm_del or not neon_connected,
                width="stretch",
                key=f"btn_del_{sel_job['id']}",
            ):
                ok, msg = delete_archived_job(sel_job["id"])
                if ok:
                    if st.session_state.mt_job_id == sel_job["id"]:
                        st.session_state.mt_job_id = None
                    st.session_state.mt_flash_success = f"✅ {msg}"
                    st.rerun()
                else:
                    st.error(f"❌ {msg}")

            # Chi tiết 2 bảng Cộng & Trừ của công việc đang chọn
            dc1, dc2 = st.columns(2, gap="large")
            r_c, t_c = compute_running_rows(sel_job["items_cong"])
            r_t, t_t = compute_running_rows(sel_job["items_tru"])

            with dc1:
                st.markdown(f"**➕ Bên Cộng (+): `{format_vnd(t_c, True)}`**")
                if r_c:
                    st.dataframe(
                        pd.DataFrame([
                            {
                                "STT": r["stt"],
                                "Nội dung": r["noi_dung"],
                                "Số tiền": format_vnd(r["so_tien"]),
                                "Cộng dồn": format_vnd(r["cong_don"]),
                            }
                            for r in r_c
                        ]),
                        width="stretch",
                        hide_index=True,
                        column_config={
                            "STT": st.column_config.NumberColumn("STT", width=48),
                            "Nội dung": st.column_config.TextColumn("Nội dung", width=_calc_content_col_width(r_c, min_px=100, max_px=270)),
                            "Số tiền": st.column_config.TextColumn("Số tiền", width=None),
                            "Cộng dồn": st.column_config.TextColumn("Cộng dồn", width=None),
                        },
                    )
                else:
                    st.caption("Không có mục Cộng.")

            with dc2:
                st.markdown(f"**➖ Bên Trừ (-): `{format_vnd(t_t, True)}`**")
                if r_t:
                    st.dataframe(
                        pd.DataFrame([
                            {
                                "STT": r["stt"],
                                "Nội dung": r["noi_dung"],
                                "Số tiền": format_vnd(r["so_tien"]),
                                "Cộng dồn": format_vnd(r["cong_don"]),
                            }
                            for r in r_t
                        ]),
                        width="stretch",
                        hide_index=True,
                        column_config={
                            "STT": st.column_config.NumberColumn("STT", width=48),
                            "Nội dung": st.column_config.TextColumn("Nội dung", width=_calc_content_col_width(r_t, min_px=100, max_px=270)),
                            "Số tiền": st.column_config.TextColumn("Số tiền", width=None),
                            "Cộng dồn": st.column_config.TextColumn("Cộng dồn", width=None),
                        },
                    )
                else:
                    st.caption("Không có mục Trừ.")

            st.markdown("#### 📤 Xuất nhanh Hình ảnh / PDF từ Lưu trữ")
            render_export_section(sel_job, key_prefix=f"arch_exp_{sel_job['id']}", default_preview=True)
