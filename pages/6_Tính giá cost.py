import streamlit as st
import pandas as pd
from datetime import datetime
import os
import sys
import io
import time
import math
import json
import unicodedata
from sqlalchemy import text
from fpdf import FPDF

# Đảm bảo Python luôn tìm thấy các module ở thư mục gốc (khi file nằm trong pages/)
ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

st.set_page_config(page_title="Phân Tích Giá Cost & Khả Thi Dự Án", layout="wide")

# --- KHÓA BẢO MẬT TỪ TRANG CHỦ ---
if not st.session_state.get("logged_in", False):
    st.warning("🔒 Bạn chưa đăng nhập! Vui lòng quay lại Trang Chủ (Home) để gõ mật khẩu.")
    st.stop()

# === KÍCH HOẠT CHẾ ĐỘ SONG SONG ONLINE / OFFLINE (TỰ DỰ PHÒNG NẾU THIẾU db_manager) ===
try:
    from db_manager import load_data, save_data, append_data, render_connection_sidebar, get_neon_conn
    render_connection_sidebar()
    st.session_state["db_load_success"] = True
    try:
        conn = get_neon_conn()
    except Exception:
        conn = None
except ModuleNotFoundError:
    def get_neon_conn():
        try:
            return st.connection("neon", type="sql")
        except Exception:
            return None

    conn = get_neon_conn()

    def render_connection_sidebar():
        pass

    @st.cache_data(show_spinner=False, ttl=3600)
    def _fallback_fetch(table_name):
        if conn is None:
            return pd.DataFrame()
        try:
            with conn.session as session:
                exists = session.execute(
                    text("SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_schema = 'public' AND table_name = :t)"),
                    {"t": table_name}
                ).scalar()
            if not exists:
                return pd.DataFrame()
            return conn.query(f'SELECT * FROM "{table_name}"', ttl=0)
        except Exception:
            return None

    def load_data(table_name, columns):
        if conn is None:
            mem_key = f"_local_tbl_{table_name}"
            df_mem = st.session_state.get(mem_key, pd.DataFrame(columns=columns))
            for col in columns:
                if col not in df_mem.columns:
                    df_mem[col] = None
            return df_mem.copy()
        df = _fallback_fetch(table_name)
        if df is None or df.empty:
            return pd.DataFrame(columns=columns)
        for col in columns:
            if col not in df.columns:
                df[col] = None
        return df

    def save_data(df, table_name):
        if conn is None:
            st.session_state[f"_local_tbl_{table_name}"] = df.copy()
            return
        try:
            with conn.session as session:
                session.execute(text(f'TRUNCATE TABLE "{table_name}"'))
                session.commit()
            if not df.empty:
                df.to_sql(table_name, con=conn.engine, if_exists="append", index=False, method="multi")
            _fallback_fetch.clear()
        except Exception:
            try:
                df.to_sql(table_name, con=conn.engine, if_exists="replace", index=False, method="multi")
                _fallback_fetch.clear()
            except Exception as e:
                st.error(f"⚠️ Lỗi lưu dữ liệu: {e}")

    def append_data(new_row_dict, table_name, df_current):
        if conn is None:
            df_new = pd.concat([df_current, pd.DataFrame([new_row_dict])], ignore_index=True)
            st.session_state[f"_local_tbl_{table_name}"] = df_new
            return
        try:
            pd.DataFrame([new_row_dict]).to_sql(table_name, con=conn.engine, if_exists="append", index=False)
            _fallback_fetch.clear()
        except Exception:
            try:
                df_combined = pd.concat([df_current, pd.DataFrame([new_row_dict])], ignore_index=True)
                df_combined.to_sql(table_name, con=conn.engine, if_exists="replace", index=False, method="multi")
                _fallback_fetch.clear()
            except Exception as e2:
                st.error(f"⚠️ Lỗi thêm dữ liệu: {e2}")

    st.session_state["db_load_success"] = True
# =======================================================================================


def verify_database_connection(conn_obj, max_retries=3, delay=2):
    if conn_obj is None:
        return False
    for attempt in range(max_retries):
        try:
            with conn_obj.session as session:
                session.execute(text("SELECT 1"))
            return True
        except Exception:
            if attempt < max_retries - 1:
                time.sleep(delay)
            else:
                return False


if "db_load_success" not in st.session_state:
    st.session_state["db_load_success"] = False

is_connected = verify_database_connection(conn)
st.session_state["db_load_success"] = is_connected if conn is not None else True


def remove_accents(input_str):
    s = str(input_str).replace("Đ", "D").replace("đ", "d")
    nfkd_form = unicodedata.normalize("NFKD", s)
    return "".join([c for c in nfkd_form if not unicodedata.combining(c)])


def fmt_vnd(val):
    try:
        return f"{float(val):,.0f} đ".replace(",", ".")
    except Exception:
        return "0 đ"


def fmt_num(val, decimals=0):
    try:
        if decimals == 0:
            return f"{float(val):,.0f}".replace(",", ".")
        return f"{float(val):,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return "0"


# ==========================================
# BỘ MẪU NGÀNH NGHỀ 3 LỚP (CAPEX / OPEX / COGS)
# ==========================================
DEFAULT_TEMPLATES_V2 = {
    "1. F&B (Quán Cà Phê / Trà Sữa / Nhà Hàng)": {
        "mode": "monthly",
        "don_vi_sp": "Ly",
        "capex": [
            "Cọc mặt bằng & Sang nhượng",
            "Sửa chữa, Decor & Điện nước",
            "Máy móc thiết bị (Máy pha, Máy xay, Tủ mát...)",
            "Bàn ghế, Quầy bar & Bảng hiệu",
            "Dụng cụ pha chế, Ly tách & Phần mềm POS",
            "Giấy phép kinh doanh & Vốn dự phòng ban đầu"
        ],
        "opex": [
            "Thuê mặt bằng hàng tháng",
            "Lương nhân viên & Quản lý",
            "Điện, Nước, Internet, Rác",
            "Marketing, Khuyến mãi & Quảng cáo",
            "Phần mềm POS, Bảo trì máy & Chi phí khác"
        ],
        "cogs": [
            "Nguyên liệu chính (Cà phê hạt/bột, Trà, Sữa...)",
            "Nguyên liệu phụ (Đường, Đá viên, Syrup, Topping...)",
            "Bao bì mang về (Ly, Nắp, Ống hút, Túi, Tem)",
            "Điện nước tiêu hao trực tiếp / sản phẩm",
            "Chi phí trực tiếp khác"
        ]
    },
    "2. Sản Xuất Hàng Loạt (Ép Nhựa, May Mặc...)": {
        "mode": "monthly",
        "don_vi_sp": "Cái",
        "capex": [
            "Khuôn mẫu / Đồ gá chuyên dùng",
            "Máy móc, Thiết bị sản xuất",
            "Cải tạo nhà xưởng, Điện 3 pha",
            "Thiết bị phụ trợ & Kiểm tra chất lượng"
        ],
        "opex": [
            "Thuê nhà xưởng / Kho bãi",
            "Lương quản lý, Kỹ thuật & Gián tiếp",
            "Điện nước cố định, Internet, Bảo vệ",
            "Bảo trì máy móc định kỳ",
            "Chi phí bán hàng & Quản lý chung"
        ],
        "cogs": [
            "Nguyên vật liệu chính (Hạt nhựa, Vải...)",
            "Nguyên vật liệu phụ & Phụ kiện",
            "Bao bì, Thùng carton, Tem nhãn",
            "Nhân công trực tiếp đứng máy / lắp ráp",
            "Điện chạy máy trực tiếp / sản phẩm",
            "Vận chuyển giao hàng trực tiếp"
        ]
    },
    "3. Gia Công & Chế Tạo Khuôn Mẫu": {
        "mode": "project",
        "don_vi_sp": "Bộ",
        "capex": [
            "Dao cụ chuyên dùng / Đồ gá mới",
            "Thiết kế 3D / Lập trình CAM"
        ],
        "opex": [
            "Quản lý dự án & Giám sát kỹ thuật",
            "Thử khuôn (Trial) & Tinh chỉnh",
            "Vận chuyển & Bàn giao"
        ],
        "cogs": [
            "Phôi thép / Nguyên liệu chính",
            "Linh kiện tiêu chuẩn (Vỏ khuôn, Ty đẩy, Bạc dẫn...)",
            "Giờ máy gia công (Phay CNC, Cắt dây, Bắn điện EDM)",
            "Nhân công nguội, Đánh bóng & Lắp ráp",
            "Nhiệt luyện / Xử lý bề mặt"
        ]
    },
    "4. Thương Mại / Bán Lẻ / E-commerce": {
        "mode": "monthly",
        "don_vi_sp": "Đơn",
        "capex": [
            "Cọc mặt bằng / Setup cửa hàng hoặc Gian hàng",
            "Kệ trưng bày, Máy in bill, Máy tính",
            "Chụp ảnh sản phẩm, Quay video, Thiết kế thương hiệu",
            "Vốn nhập lô hàng đầu tiên (nếu tính vốn ban đầu)"
        ],
        "opex": [
            "Thuê cửa hàng / Kho lưu trữ",
            "Lương nhân viên bán hàng / Đóng gói / CSKH",
            "Điện, Nước, Internet, Phần mềm quản lý bán hàng",
            "Chi phí Marketing nền tảng / Branding cố định"
        ],
        "cogs": [
            "Giá vốn nhập hàng hóa",
            "Vận chuyển nhập kho",
            "Bao bì, Hộp carton, Chống sốc, Băng keo",
            "Chi phí quảng cáo trực tiếp trên 1 đơn (Ads/đơn)",
            "Dự phòng hàng hoàn / Đổi trả"
        ]
    },
    "5. Công Trình / Nội Thất / Xây Dựng": {
        "mode": "project",
        "don_vi_sp": "m²",
        "capex": [
            "Khảo sát, Thiết kế bản vẽ 2D/3D",
            "Dụng cụ thi công chuyên dụng (nếu mua mới)"
        ],
        "opex": [
            "Quản lý công trình & Giám sát hiện trường",
            "Vận chuyển vật tư & Dọn dẹp bàn giao",
            "Chi phí bảo hành & Dự phòng phát sinh"
        ],
        "cogs": [
            "Vật tư thô (Gỗ, Thép, Xi măng...)",
            "Vật tư hoàn thiện & Phụ kiện (Bản lề, Ray, Sơn...)",
            "Nhân công sản xuất tại xưởng",
            "Nhân công lắp đặt tại công trình",
            "Chi phí ca máy / Thuê thiết bị"
        ]
    },
    "6. Du Lịch / Tổ Chức Sự Kiện / Dịch Vụ": {
        "mode": "project",
        "don_vi_sp": "Khách",
        "capex": [
            "Thiết kế ấn phẩm, Backdrop, Kịch bản",
            "Đặt cọc & Khảo sát địa điểm"
        ],
        "opex": [
            "Thuê địa điểm / Hội trường / Âm thanh ánh sáng",
            "Nhân sự cố định (MC, HDV, Điều hành, Media)",
            "Xe đưa đón cố định / Vận chuyển thiết bị"
        ],
        "cogs": [
            "Lưu trú (Khách sạn, Resort) / khách",
            "Ăn uống, Tiệc, Teabreak / khách",
            "Vé tham quan / Bảo hiểm / Quà tặng / khách",
            "Chi phí phát sinh theo đầu khách"
        ]
    }
}

# ==========================================
# VÍ DỤ MẪU THỰC TẾ: MỞ QUÁN CÀ PHÊ (LY CÀ PHÊ ĐEN)
# ==========================================
COFFEE_SHOP_DEMO = {
    "ten_du_an": "Mở Quán Cà Phê Nhỏ - Phân Tích Ly Cà Phê Đen",
    "nganh_nghe": "1. F&B (Quán Cà Phê / Trà Sữa / Nhà Hàng)",
    "mode": "monthly",
    "don_vi_sp": "Ly",
    "sl_ngay": 100.0,
    "so_ngay_thang": 30,
    "thang_khau_hao": 24,
    "gia_ban": 28000.0,
    "ty_le_hao_hut": 5.0,
    "ty_le_phi_ban_hang": 1.5,
    "tinh_khau_hao_vao_opex": True,
    "capex": [
        {"Nhóm hạng mục": "Cọc mặt bằng & Sang nhượng", "Tên chi tiết": "Đặt cọc mặt bằng (2 tháng)", "Số lượng": 2.0, "Đơn giá": 12000000, "Thành tiền": 24000000, "Ghi chú": "Tiền cọc giữ chỗ"},
        {"Nhóm hạng mục": "Sửa chữa, Decor & Điện nước", "Tên chi tiết": "Sơn sửa, đèn, điện nước, trang trí quán", "Số lượng": 1.0, "Đơn giá": 35000000, "Thành tiền": 35000000, "Ghi chú": "Gói cơ bản 30m2"},
        {"Nhóm hạng mục": "Máy móc thiết bị (Máy pha, Máy xay, Tủ mát...)", "Tên chi tiết": "Máy pha 1 group + Máy xay cà phê", "Số lượng": 1.0, "Đơn giá": 42000000, "Thành tiền": 42000000, "Ghi chú": "Máy mới tầm trung"},
        {"Nhóm hạng mục": "Máy móc thiết bị (Máy pha, Máy xay, Tủ mát...)", "Tên chi tiết": "Tủ mát, máy ép, bình đun, máy lọc nước", "Số lượng": 1.0, "Đơn giá": 15000000, "Thành tiền": 15000000, "Ghi chú": ""},
        {"Nhóm hạng mục": "Bàn ghế, Quầy bar & Bảng hiệu", "Tên chi tiết": "Quầy pha chế + 10 bộ bàn ghế + Bảng hiệu", "Số lượng": 1.0, "Đơn giá": 28000000, "Thành tiền": 28000000, "Ghi chú": ""},
        {"Nhóm hạng mục": "Dụng cụ pha chế, Ly tách & Phần mềm POS", "Tên chi tiết": "Ly thủy tinh, phin, ca đánh sữa, máy in bill", "Số lượng": 1.0, "Đơn giá": 10000000, "Thành tiền": 10000000, "Ghi chú": ""},
        {"Nhóm hạng mục": "Giấy phép kinh doanh & Vốn dự phòng ban đầu", "Tên chi tiết": "Giấy phép hộ KD, nguyên liệu mở quán đợt đầu", "Số lượng": 1.0, "Đơn giá": 16000000, "Thành tiền": 16000000, "Ghi chú": ""}
    ],
    "opex": [
        {"Nhóm chi phí": "Thuê mặt bằng hàng tháng", "Tên chi tiết": "Tiền thuê mặt bằng quán", "ĐVT": "Tháng", "Số lượng": 1.0, "Đơn giá": 12000000, "Thành tiền": 12000000},
        {"Nhóm chi phí": "Lương nhân viên & Quản lý", "Tên chi tiết": "Nhân viên pha chế & phục vụ (2 ca)", "ĐVT": "Người", "Số lượng": 2.0, "Đơn giá": 6500000, "Thành tiền": 13000000},
        {"Nhóm chi phí": "Điện, Nước, Internet, Rác", "Tên chi tiết": "Tiền điện, nước, wifi, thu gom rác", "ĐVT": "Tháng", "Số lượng": 1.0, "Đơn giá": 3500000, "Thành tiền": 3500000},
        {"Nhóm chi phí": "Marketing, Khuyến mãi & Quảng cáo", "Tên chi tiết": "Chạy quảng cáo địa phương / Khuyến mãi", "ĐVT": "Tháng", "Số lượng": 1.0, "Đơn giá": 2000000, "Thành tiền": 2000000},
        {"Nhóm chi phí": "Phần mềm POS, Bảo trì máy & Chi phí khác", "Tên chi tiết": "Phí phần mềm bán hàng, vệ sinh, lặt vặt", "ĐVT": "Tháng", "Số lượng": 1.0, "Đơn giá": 1500000, "Thành tiền": 1500000}
    ],
    "cogs": [
        {"Nhóm chi phí": "Nguyên liệu chính (Cà phê hạt/bột, Trà, Sữa...)", "Tên chi tiết": "Cà phê hạt/bột nguyên chất (25g / ly)", "ĐVT": "kg", "Định mức": 0.025, "Đơn giá": 220000, "Thành tiền": 5500},
        {"Nhóm chi phí": "Nguyên liệu phụ (Đường, Đá viên, Syrup, Topping...)", "Tên chi tiết": "Đường nước / Đường cát (15g)", "ĐVT": "kg", "Định mức": 0.015, "Đơn giá": 24000, "Thành tiền": 360},
        {"Nhóm chi phí": "Nguyên liệu phụ (Đường, Đá viên, Syrup, Topping...)", "Tên chi tiết": "Đá viên sạch + Nước lọc pha chế", "ĐVT": "Ly", "Định mức": 1.0, "Đơn giá": 700, "Thành tiền": 700},
        {"Nhóm chi phí": "Bao bì mang về (Ly, Nắp, Ống hút, Túi, Tem)", "Tên chi tiết": "Ly nhựa + Nắp + Ống hút + Túi chữ T + Khăn", "ĐVT": "Bộ", "Định mức": 1.0, "Đơn giá": 1350, "Thành tiền": 1350},
        {"Nhóm chi phí": "Điện nước tiêu hao trực tiếp / sản phẩm", "Tên chi tiết": "Điện máy pha & rửa ly trực tiếp", "ĐVT": "Ly", "Định mức": 1.0, "Đơn giá": 300, "Thành tiền": 300}
    ]
}


# ==========================================
# TẢI DỮ LIỆU NGÀNH NGHỀ & LỊCH SỬ
# ==========================================
df_templates = load_data("wanchi_templates_v2", ["Tên ngành nghề", "Cấu trúc JSON"])

if df_templates.empty and st.session_state.get("db_load_success", False):
    rows = [
        {"Tên ngành nghề": k, "Cấu trúc JSON": json.dumps(v, ensure_ascii=False)}
        for k, v in DEFAULT_TEMPLATES_V2.items()
    ]
    df_templates = pd.DataFrame(rows)
    try:
        save_data(df_templates, "wanchi_templates_v2")
    except Exception:
        pass

dynamic_templates = {}
if not df_templates.empty:
    for _, row in df_templates.iterrows():
        ten = str(row.get("Tên ngành nghề", "")).strip()
        if not ten:
            continue
        try:
            parsed = json.loads(row["Cấu trúc JSON"])
            if isinstance(parsed, dict):
                dynamic_templates[ten] = {
                    "mode": parsed.get("mode", "monthly"),
                    "don_vi_sp": parsed.get("don_vi_sp", "SP"),
                    "capex": parsed.get("capex", ["Đầu tư ban đầu"]),
                    "opex": parsed.get("opex", ["Chi phí cố định"]),
                    "cogs": parsed.get("cogs", ["Nguyên vật liệu chính"])
                }
        except Exception:
            pass

if not dynamic_templates:
    dynamic_templates = DEFAULT_TEMPLATES_V2.copy()

list_nganh_nghe = sorted(list(dynamic_templates.keys()))

cols_Costing = [
    "Ngày", "Tên dự án", "Ngành nghề", "Quy mô",
    "Tổng Cost", "Giá bán", "Lợi nhuận", "Margin (%)",
    "Đánh giá", "Chi tiết BOM"
]
df_Costing = load_data("wanchi_costing_v2", cols_Costing)
df_Costing = df_Costing.loc[:, ~df_Costing.columns.duplicated()]


# ==========================================
# KHỞI TẠO SESSION STATE CHO BẢNG TÍNH 3 LỚP
# ==========================================
CAPEX_COLS = ["Nhóm hạng mục", "Tên chi tiết", "Số lượng", "Đơn giá", "Thành tiền", "Ghi chú"]
OPEX_COLS = ["Nhóm chi phí", "Tên chi tiết", "ĐVT", "Số lượng", "Đơn giá", "Thành tiền"]
COGS_COLS = ["Nhóm chi phí", "Tên chi tiết", "ĐVT", "Định mức", "Đơn giá", "Thành tiền"]


def init_empty_template(ten_nganh):
    tpl = dynamic_templates.get(ten_nganh, {
        "mode": "monthly", "don_vi_sp": "SP",
        "capex": ["Đầu tư ban đầu"], "opex": ["Chi phí cố định"], "cogs": ["Nguyên vật liệu chính"]
    })
    st.session_state["cost_mode"] = tpl.get("mode", "monthly")
    st.session_state["don_vi_sp"] = tpl.get("don_vi_sp", "SP")
    st.session_state["capex_df"] = pd.DataFrame([
        {"Nhóm hạng mục": g, "Tên chi tiết": "", "Số lượng": 1.0, "Đơn giá": 0, "Thành tiền": 0, "Ghi chú": ""}
        for g in tpl.get("capex", [])
    ], columns=CAPEX_COLS)
    st.session_state["opex_df"] = pd.DataFrame([
        {"Nhóm chi phí": g, "Tên chi tiết": "", "ĐVT": "Tháng" if tpl.get("mode") == "monthly" else "Gói", "Số lượng": 1.0, "Đơn giá": 0, "Thành tiền": 0}
        for g in tpl.get("opex", [])
    ], columns=OPEX_COLS)
    st.session_state["cogs_df"] = pd.DataFrame([
        {"Nhóm chi phí": g, "Tên chi tiết": "", "ĐVT": "", "Định mức": 0.0, "Đơn giá": 0, "Thành tiền": 0}
        for g in tpl.get("cogs", [])
    ], columns=COGS_COLS)


def load_coffee_demo():
    st.session_state["ten_du_an_input"] = COFFEE_SHOP_DEMO["ten_du_an"]
    if COFFEE_SHOP_DEMO["nganh_nghe"] in list_nganh_nghe:
        st.session_state["select_nganh"] = COFFEE_SHOP_DEMO["nganh_nghe"]
    st.session_state["cost_mode"] = COFFEE_SHOP_DEMO["mode"]
    st.session_state["don_vi_sp"] = COFFEE_SHOP_DEMO["don_vi_sp"]
    st.session_state["sl_ngay_input"] = COFFEE_SHOP_DEMO["sl_ngay"]
    st.session_state["so_ngay_thang_input"] = COFFEE_SHOP_DEMO["so_ngay_thang"]
    st.session_state["thang_khau_hao_input"] = COFFEE_SHOP_DEMO["thang_khau_hao"]
    st.session_state["gia_ban_input"] = COFFEE_SHOP_DEMO["gia_ban"]
    st.session_state["ty_le_hao_hut_input"] = COFFEE_SHOP_DEMO["ty_le_hao_hut"]
    st.session_state["ty_le_phi_ban_hang_input"] = COFFEE_SHOP_DEMO["ty_le_phi_ban_hang"]
    st.session_state["tinh_khau_hao_vao_opex"] = COFFEE_SHOP_DEMO["tinh_khau_hao_vao_opex"]
    st.session_state["capex_df"] = pd.DataFrame(COFFEE_SHOP_DEMO["capex"], columns=CAPEX_COLS)
    st.session_state["opex_df"] = pd.DataFrame(COFFEE_SHOP_DEMO["opex"], columns=OPEX_COLS)
    st.session_state["cogs_df"] = pd.DataFrame(COFFEE_SHOP_DEMO["cogs"], columns=COGS_COLS)


def load_record_to_editor(row_info):
    """Nạp lại một hồ sơ đã lưu vào bảng tính để chỉnh sửa / mô phỏng tiếp."""
    try:
        payload = json.loads(str(row_info.get("Chi tiết BOM", "")))
    except Exception:
        return False

    st.session_state["ten_du_an_input"] = str(row_info.get("Tên dự án", ""))
    nganh = str(row_info.get("Ngành nghề", ""))
    if nganh in list_nganh_nghe:
        st.session_state["select_nganh"] = nganh

    if isinstance(payload, dict) and payload.get("version") == 2:
        params = payload.get("params", {})
        st.session_state["cost_mode"] = params.get("mode", "monthly")
        st.session_state["don_vi_sp"] = params.get("don_vi_sp", "SP")
        st.session_state["sl_ngay_input"] = float(params.get("sl_ngay", 50.0))
        st.session_state["so_ngay_thang_input"] = int(params.get("so_ngay_thang", 30))
        st.session_state["sl_du_an_input"] = float(params.get("tong_san_luong", 100.0))
        st.session_state["thang_khau_hao_input"] = int(params.get("thang_khau_hao", 24))
        st.session_state["gia_ban_input"] = float(params.get("gia_ban", 0.0))
        st.session_state["ty_le_hao_hut_input"] = float(params.get("ty_le_hao_hut", 0.0))
        st.session_state["ty_le_phi_ban_hang_input"] = float(params.get("ty_le_phi_ban_hang", 0.0))
        st.session_state["tinh_khau_hao_vao_opex"] = bool(params.get("tinh_khau_hao_vao_opex", True))
        st.session_state["capex_df"] = pd.DataFrame(payload.get("capex", []), columns=CAPEX_COLS)
        st.session_state["opex_df"] = pd.DataFrame(payload.get("opex", []), columns=OPEX_COLS)
        st.session_state["cogs_df"] = pd.DataFrame(payload.get("cogs", []), columns=COGS_COLS)
        return True
    elif isinstance(payload, list):
        # Tương thích dữ liệu cũ v1
        st.session_state["cost_mode"] = "project"
        st.session_state["don_vi_sp"] = "SP"
        st.session_state["sl_du_an_input"] = float(row_info.get("Quy mô", 1) or 1)
        st.session_state["gia_ban_input"] = float(row_info.get("Giá bán", 0) or 0)
        st.session_state["capex_df"] = pd.DataFrame(columns=CAPEX_COLS)
        st.session_state["opex_df"] = pd.DataFrame(columns=OPEX_COLS)
        df_old = pd.DataFrame(payload)
        for c in COGS_COLS:
            if c not in df_old.columns:
                df_old[c] = "" if c in ["Nhóm chi phí", "Tên chi tiết", "ĐVT"] else 0
        st.session_state["cogs_df"] = df_old[COGS_COLS].copy()
        return True
    return False


# Khởi tạo mặc định lần đầu
if "capex_df" not in st.session_state:
    load_coffee_demo()
if "sl_du_an_input" not in st.session_state:
    st.session_state["sl_du_an_input"] = 100.0


# ==========================================
# ĐỘNG CƠ TÍNH TOÁN TÀI CHÍNH CHUẨN (CORE ENGINE)
# ==========================================
def calculate_financial_model(
    mode,
    tong_capex,
    tong_opex_tien_mat,
    tong_cogs_goc,
    tong_san_luong,
    so_ngay_thang,
    thang_khau_hao,
    gia_ban,
    ty_le_hao_hut,
    ty_le_phi_ban_hang,
    tinh_khau_hao_vao_opex
):
    """Tính toàn bộ chỉ số Unit Economics, Break-Even, Payback, ROI và Scorecard Go/No-Go."""
    sl = max(float(tong_san_luong), 0.0)
    ngay = max(int(so_ngay_thang), 1)
    kh_thang = max(int(thang_khau_hao), 1)
    p = max(float(gia_ban), 0.0)

    # 1. Biến phí trên 1 đơn vị sản phẩm
    hao_hut_sp = tong_cogs_goc * (ty_le_hao_hut / 100.0)
    phi_ban_hang_sp = p * (ty_le_phi_ban_hang / 100.0)
    tong_bien_phi_sp = tong_cogs_goc + hao_hut_sp + phi_ban_hang_sp

    # 2. Định phí & Khấu hao
    if mode == "monthly":
        khau_hao_ky = (tong_capex / kh_thang) if (tong_capex > 0 and tinh_khau_hao_vao_opex) else 0.0
    else:
        khau_hao_ky = tong_capex if (tong_capex > 0 and tinh_khau_hao_vao_opex) else 0.0

    tong_dinh_phi_toan_phan = tong_opex_tien_mat + khau_hao_ky
    dinh_phi_phan_bo_sp = (tong_dinh_phi_toan_phan / sl) if sl > 0 else 0.0

    # 3. Tổng giá thành (Full Cost) & Lợi nhuận trên 1 sản phẩm
    full_cost_sp = tong_bien_phi_sp + dinh_phi_phan_bo_sp
    lai_gop_sp = p - tong_bien_phi_sp  # Contribution Margin
    margin_gop_pct = (lai_gop_sp / p * 100.0) if p > 0 else 0.0

    lai_rong_sp = p - full_cost_sp
    margin_rong_pct = (lai_rong_sp / p * 100.0) if p > 0 else 0.0

    # 4. Tổng kết quy mô (theo Tháng hoặc cả Dự án)
    doanh_thu_ky = p * sl
    tong_bien_phi_ky = tong_bien_phi_sp * sl
    tong_chi_phi_ky = tong_bien_phi_ky + tong_dinh_phi_toan_phan
    lai_gop_ky = doanh_thu_ky - tong_bien_phi_ky
    lai_rong_ky = doanh_thu_ky - tong_chi_phi_ky
    dong_tien_thuan_ky = lai_rong_ky + khau_hao_ky  # Cashflow trước khấu hao

    # 5. Điểm hòa vốn (Break-Even Point)
    if lai_gop_sp > 0:
        bep_sl_tien_mat = math.ceil(tong_opex_tien_mat / lai_gop_sp) if tong_opex_tien_mat > 0 else 0
        bep_sl_toan_phan = math.ceil(tong_dinh_phi_toan_phan / lai_gop_sp) if tong_dinh_phi_toan_phan > 0 else 0
        bep_sl_ngay_tien_mat = bep_sl_tien_mat / ngay
        bep_sl_ngay_toan_phan = bep_sl_toan_phan / ngay
        bep_doanh_thu = bep_sl_toan_phan * p
        bien_an_toan_pct = ((sl - bep_sl_toan_phan) / sl * 100.0) if sl > 0 else -100.0
    else:
        bep_sl_tien_mat = None
        bep_sl_toan_phan = None
        bep_sl_ngay_tien_mat = None
        bep_sl_ngay_toan_phan = None
        bep_doanh_thu = None
        bien_an_toan_pct = -100.0

    # 6. Hoàn vốn & ROI
    if mode == "monthly":
        if tong_capex > 0 and dong_tien_thuan_ky > 0:
            payback_months = tong_capex / dong_tien_thuan_ky
            roi_nam_pct = (lai_rong_ky * 12.0 / tong_capex) * 100.0
        elif tong_capex == 0 and lai_rong_ky > 0:
            payback_months = 0.0
            roi_nam_pct = None
        else:
            payback_months = None
            roi_nam_pct = None
    else:
        payback_months = None
        roi_nam_pct = (lai_rong_ky / tong_chi_phi_ky * 100.0) if tong_chi_phi_ky > 0 else None

    # 7. Gợi ý giá bán theo biên lợi nhuận ròng mục tiêu
    # Công thức: P * (1 - phi_ban_hang% - target_margin%) = (cogs_goc + hao_hut + dinh_phi_phan_bo)
    chi_phi_co_dinh_gia = tong_cogs_goc + hao_hut_sp + dinh_phi_phan_bo_sp
    pricing_suggestions = []
    for label, target_m in [
        ("Hòa vốn (Lãi ròng 0%)", 0.0),
        ("An toàn tối thiểu (Lãi ròng 15%)", 15.0),
        ("Khá tốt (Lãi ròng 25%)", 25.0),
        ("Hấp dẫn (Lãi ròng 35%)", 35.0),
    ]:
        denom = 1.0 - (ty_le_phi_ban_hang / 100.0) - (target_m / 100.0)
        if denom > 0 and chi_phi_co_dinh_gia > 0:
            suggested_p = math.ceil((chi_phi_co_dinh_gia / denom) / 500.0) * 500
        else:
            suggested_p = 0
        pricing_suggestions.append({
            "Mục tiêu lợi nhuận": label,
            "Giá bán gợi ý / 1 SP": suggested_p,
            "Chênh lệch so với giá hiện tại": suggested_p - p
        })

    # 8. Chấm điểm Go / No-Go (Thang 100) & Cảnh báo rủi ro
    score = 0
    warnings = []
    strengths = []

    if p <= 0 or (full_cost_sp <= 0 and tong_capex <= 0):
        decision = "Chưa đủ dữ liệu"
        decision_level = "info"
    elif lai_gop_sp <= 0:
        score = 0
        decision = "LỖ TRỰC TIẾP - TUYỆT ĐỐI KHÔNG LÀM"
        decision_level = "error"
        warnings.append("Giá bán đang thấp hơn hoặc bằng chi phí nguyên liệu + phí bán hàng. Càng bán càng lỗ!")
    elif lai_rong_ky <= 0:
        score = 15
        decision = "LỖ VẬN HÀNH - KHÔNG NÊN LÀM (Cần sửa mô hình)"
        decision_level = "error"
        warnings.append("Doanh thu dự kiến chưa đủ bù đắp chi phí cố định và khấu hao.")
    else:
        # Tiêu chí 1: Biên lãi gộp (tối đa 25đ)
        if margin_gop_pct >= 60:
            score += 25
            strengths.append(f"Biên lãi gộp tốt ({margin_gop_pct:.1f}%), đủ dư địa gánh chi phí cố định.")
        elif margin_gop_pct >= 40:
            score += 18
        elif margin_gop_pct >= 25:
            score += 10
            warnings.append(f"Biên lãi gộp trung bình ({margin_gop_pct:.1f}%), cần quản chặt hao hụt nguyên liệu.")
        else:
            score += 4
            warnings.append(f"Biên lãi gộp quá mỏng ({margin_gop_pct:.1f}%), rất khó gánh chi phí cố định.")

        # Tiêu chí 2: Biên lãi ròng (tối đa 30đ)
        if margin_rong_pct >= 25:
            score += 30
            strengths.append(f"Biên lợi nhuận ròng cao ({margin_rong_pct:.1f}%).")
        elif margin_rong_pct >= 15:
            score += 22
            strengths.append(f"Biên lợi nhuận ròng đạt mức ổn định ({margin_rong_pct:.1f}%).")
        elif margin_rong_pct >= 8:
            score += 12
            warnings.append(f"Biên lãi ròng mỏng ({margin_rong_pct:.1f}%), dễ bị ăn mòn khi chi phí phát sinh.")
        else:
            score += 5
            warnings.append(f"Biên lãi ròng rất thấp ({margin_rong_pct:.1f}%), rủi ro cao.")

        # Tiêu chí 3: Biên an toàn hòa vốn (tối đa 25đ)
        if bien_an_toan_pct >= 35:
            score += 25
            strengths.append(f"Biên an toàn tốt ({bien_an_toan_pct:.1f}%): sản lượng có thể giảm mạnh mà vẫn không lỗ.")
        elif bien_an_toan_pct >= 20:
            score += 17
        elif bien_an_toan_pct >= 10:
            score += 9
            warnings.append(f"Biên an toàn hẹp ({bien_an_toan_pct:.1f}%): chỉ cần khách giảm nhẹ là chạm mức lỗ.")
        else:
            score += 3
            warnings.append(f"Rất sát điểm hòa vốn (biên an toàn chỉ {bien_an_toan_pct:.1f}%).")

        # Tiêu chí 4: Tốc độ hoàn vốn / Hiệu quả vốn (tối đa 20đ)
        if mode == "monthly":
            if tong_capex == 0:
                score += 20
            elif payback_months is not None and payback_months <= 12:
                score += 20
                strengths.append(f"Hoàn vốn nhanh ({payback_months:.1f} tháng).")
            elif payback_months is not None and payback_months <= 18:
                score += 15
            elif payback_months is not None and payback_months <= 24:
                score += 9
                warnings.append(f"Thời gian hoàn vốn khá dài ({payback_months:.1f} tháng).")
            else:
                score += 3
                warnings.append(f"Thời gian hoàn vốn quá lâu ({payback_months:.1f} tháng > 2 năm), rủi ro chôn vốn.")
        else:
            if roi_nam_pct is not None and roi_nam_pct >= 30:
                score += 20
            elif roi_nam_pct is not None and roi_nam_pct >= 18:
                score += 14
            else:
                score += 7

        if score >= 75:
            decision = "RẤT KHẢ THI - NÊN TRIỂN KHAI NGAY"
            decision_level = "success"
        elif score >= 55:
            decision = "KHẢ THI - CÓ THỂ LÀM (Theo dõi sát chi phí)"
            decision_level = "warning"
        else:
            decision = "RỦI RO CAO - CÂN NHẮC TỐI ƯU LẠI TRƯỚC KHI LÀM"
            decision_level = "error"

    # 9. Phân tích 3 Kịch bản (Thận trọng 65% / Cơ sở 100% / Lạc quan 130%)
    scenarios = []
    for ten_kb, factor in [
        ("📉 Thận trọng (65% sản lượng)", 0.65),
        ("🎯 Cơ sở (100% dự kiến)", 1.00),
        ("🚀 Lạc quan (130% sản lượng)", 1.30),
    ]:
        sl_kb = sl * factor
        dt_kb = p * sl_kb
        lr_kb = dt_kb - (tong_bien_phi_sp * sl_kb) - tong_dinh_phi_toan_phan
        cf_kb = lr_kb + khau_hao_ky
        pb_kb = f"{(tong_capex / cf_kb):.1f} tháng" if (mode == "monthly" and tong_capex > 0 and cf_kb > 0) else ("Không hoàn vốn" if (mode == "monthly" and tong_capex > 0) else "-")
        trang_thai = "✅ Có lãi" if lr_kb > 0 else ("⚖️ Hòa vốn" if lr_kb == 0 else "🔴 Bị lỗ")
        scenarios.append({
            "Kịch bản": ten_kb,
            "Sản lượng / ngày": round(sl_kb / ngay, 1) if mode == "monthly" else round(sl_kb, 1),
            "Tổng sản lượng": round(sl_kb, 0),
            "Doanh thu": dt_kb,
            "Lợi nhuận ròng": lr_kb,
            "Hoàn vốn": pb_kb,
            "Trạng thái": trang_thai
        })

    return {
        "tong_capex": tong_capex,
        "tong_opex_tien_mat": tong_opex_tien_mat,
        "khau_hao_ky": khau_hao_ky,
        "tong_dinh_phi_toan_phan": tong_dinh_phi_toan_phan,
        "tong_cogs_goc": tong_cogs_goc,
        "hao_hut_sp": hao_hut_sp,
        "phi_ban_hang_sp": phi_ban_hang_sp,
        "tong_bien_phi_sp": tong_bien_phi_sp,
        "dinh_phi_phan_bo_sp": dinh_phi_phan_bo_sp,
        "full_cost_sp": full_cost_sp,
        "lai_gop_sp": lai_gop_sp,
        "margin_gop_pct": margin_gop_pct,
        "lai_rong_sp": lai_rong_sp,
        "margin_rong_pct": margin_rong_pct,
        "doanh_thu_ky": doanh_thu_ky,
        "tong_bien_phi_ky": tong_bien_phi_ky,
        "tong_chi_phi_ky": tong_chi_phi_ky,
        "lai_gop_ky": lai_gop_ky,
        "lai_rong_ky": lai_rong_ky,
        "dong_tien_thuan_ky": dong_tien_thuan_ky,
        "bep_sl_tien_mat": bep_sl_tien_mat,
        "bep_sl_toan_phan": bep_sl_toan_phan,
        "bep_sl_ngay_tien_mat": bep_sl_ngay_tien_mat,
        "bep_sl_ngay_toan_phan": bep_sl_ngay_toan_phan,
        "bep_doanh_thu": bep_doanh_thu,
        "bien_an_toan_pct": bien_an_toan_pct,
        "payback_months": payback_months,
        "roi_nam_pct": roi_nam_pct,
        "pricing_suggestions": pricing_suggestions,
        "scenarios": scenarios,
        "score": score,
        "decision": decision,
        "decision_level": decision_level,
        "warnings": warnings,
        "strengths": strengths
    }


# ==========================================
# HÀM XUẤT BÁO CÁO PDF CHUYÊN NGHIỆP (3 LỚP)
# ==========================================
def export_feasibility_pdf(summary_row, payload_v2):
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    try:
        pdf.add_font("ArialVN", "", "arial.ttf", uni=True)
        pdf.add_font("ArialVN", "B", "arialbd.ttf", uni=True)
        font_name = "ArialVN"
    except Exception:
        font_name = "Arial"

    def txt(s):
        return remove_accents(str(s)) if font_name == "Arial" else str(s)

    # Header công ty
    pdf.set_font(font_name, "B", 13)
    pdf.cell(0, 6, txt=txt("TUẤN QUANG"), ln=True, align="L")
    pdf.set_font(font_name, "", 9)
    pdf.cell(0, 5, txt=txt("Liên hệ: 0937572577"), ln=True, align="L")
    pdf.ln(4)

    # Tiêu đề phiếu
    pdf.set_font(font_name, "B", 15)
    pdf.cell(0, 9, txt=txt("BÁO CÁO PHÂN TÍCH GIÁ COST & TÍNH KHẢ THI DỰ ÁN"), ln=True, align="C")
    pdf.ln(3)

    params = payload_v2.get("params", {}) if isinstance(payload_v2, dict) else {}
    metrics = payload_v2.get("metrics", {}) if isinstance(payload_v2, dict) else {}
    don_vi = params.get("don_vi_sp", "SP")
    mode = params.get("mode", "project")
    ky_label = "Tháng" if mode == "monthly" else "Dự án"

    # Thông tin chung
    pdf.set_font(font_name, "", 10)
    pdf.cell(0, 6, txt=txt(f"Ngày phân tích: {summary_row.get('Ngày', '')}    |    Lĩnh vực: {summary_row.get('Ngành nghề', '')}"), ln=True)
    pdf.cell(0, 6, txt=txt(f"Tên Dự án / Sản phẩm: {summary_row.get('Tên dự án', '')}"), ln=True)
    pdf.cell(0, 6, txt=txt(f"Mô hình: {'Kinh doanh định kỳ theo Tháng' if mode == 'monthly' else 'Dự án / Lô hàng 1 lần'}    |    Quy mô: {fmt_num(summary_row.get('Quy mô', 0))} {don_vi}/{ky_label}"), ln=True)
    pdf.ln(4)

    def render_table(title, df_tbl, col_specs):
        if df_tbl is None or df_tbl.empty:
            return
        df_valid = df_tbl[pd.to_numeric(df_tbl["Thành tiền"], errors="coerce").fillna(0) > 0]
        if df_valid.empty:
            return
        pdf.set_font(font_name, "B", 10)
        pdf.cell(0, 7, txt=txt(title), ln=True)
        pdf.set_font(font_name, "B", 8)
        pdf.set_fill_color(230, 235, 242)
        for header, width, _ in col_specs:
            pdf.cell(width, 7, txt=txt(header), border=1, fill=True, align="C")
        pdf.ln()

        pdf.set_font(font_name, "", 8)
        for _, r in df_valid.iterrows():
            vals = []
            for header, width, align in col_specs:
                raw = r.get(header, "")
                if header in ["Đơn giá", "Thành tiền"]:
                    vals.append(fmt_num(raw, 0))
                elif header in ["Số lượng", "Định mức"]:
                    vals.append(fmt_num(raw, 3))
                else:
                    vals.append(txt(raw))

            line_h = 5
            max_lines = 1
            for i, (_, width, _) in enumerate(col_specs):
                if col_specs[i][2] == "L":
                    est = int(pdf.get_string_width(vals[i]) / max(width - 2, 1)) + 1
                    max_lines = max(max_lines, est)
            row_h = max_lines * line_h

            if pdf.get_y() + row_h > 275:
                pdf.add_page()
            x0, y0 = pdf.get_x(), pdf.get_y()
            for i, (_, width, align) in enumerate(col_specs):
                pdf.set_xy(x0, y0)
                pdf.multi_cell(width, line_h, txt=vals[i], border=0, align=align)
                pdf.set_xy(x0, y0)
                pdf.cell(width, row_h, border=1)
                x0 += width
            pdf.set_y(y0 + row_h)
        pdf.ln(4)

    if isinstance(payload_v2, dict) and payload_v2.get("version") == 2:
        render_table(
            "I. CHI PHÍ ĐẦU TƯ BAN ĐẦU (CAPEX - BỎ VỐN 1 LẦN):",
            pd.DataFrame(payload_v2.get("capex", [])),
            [("Nhóm hạng mục", 48, "L"), ("Tên chi tiết", 64, "L"), ("Số lượng", 18, "R"), ("Đơn giá", 30, "R"), ("Thành tiền", 30, "R")]
        )
        render_table(
            f"II. CHI PHÍ VẬN HÀNH CỐ ĐỊNH (OPEX / {ky_label.upper()}):",
            pd.DataFrame(payload_v2.get("opex", [])),
            [("Nhóm chi phí", 46, "L"), ("Tên chi tiết", 56, "L"), ("ĐVT", 16, "C"), ("Số lượng", 16, "R"), ("Đơn giá", 28, "R"), ("Thành tiền", 28, "R")]
        )
        render_table(
            f"III. GIÁ VỐN TRỰC TIẾP / BIẾN PHÍ CHO 1 {don_vi.upper()} (COGS):",
            pd.DataFrame(payload_v2.get("cogs", [])),
            [("Nhóm chi phí", 46, "L"), ("Tên chi tiết", 56, "L"), ("ĐVT", 16, "C"), ("Định mức", 16, "R"), ("Đơn giá", 28, "R"), ("Thành tiền", 28, "R")]
        )

        # Tổng kết tài chính
        if pdf.get_y() > 210:
            pdf.add_page()
        pdf.set_font(font_name, "B", 10)
        pdf.cell(0, 7, txt=txt("IV. TỔNG HỢP GIÁ COST, ĐIỂM HÒA VỐN & HIỆU QUẢ ĐẦU TƯ:"), ln=True)
        pdf.set_font(font_name, "", 9)

        summary_rows = [
            ("1. Tổng vốn đầu tư ban đầu (CAPEX)", fmt_vnd(metrics.get("tong_capex", 0))),
            (f"2. Tổng định phí toàn phần / {ky_label} (gồm khấu hao)", fmt_vnd(metrics.get("tong_dinh_phi_toan_phan", 0))),
            (f"3. Biến phí trực tiếp / 1 {don_vi} (gồm hao hụt & phí bán hàng)", fmt_vnd(metrics.get("tong_bien_phi_sp", 0))),
            (f"4. Định phí phân bổ / 1 {don_vi}", fmt_vnd(metrics.get("dinh_phi_phan_bo_sp", 0))),
            (f"5. TỔNG GIÁ COST TOÀN PHẦN (Full Cost) / 1 {don_vi}", fmt_vnd(metrics.get("full_cost_sp", 0))),
            (f"6. Giá bán dự kiến / 1 {don_vi}", fmt_vnd(summary_row.get("Giá bán", 0))),
            (f"7. Lãi gộp / 1 {don_vi} (Contribution Margin)", f"{fmt_vnd(metrics.get('lai_gop_sp', 0))} ({metrics.get('margin_gop_pct', 0):.1f}%)"),
            (f"8. Lãi ròng / 1 {don_vi} (Net Profit)", f"{fmt_vnd(metrics.get('lai_rong_sp', 0))} ({metrics.get('margin_rong_pct', 0):.1f}%)"),
            (f"9. Doanh thu dự kiến / {ky_label}", fmt_vnd(metrics.get("doanh_thu_ky", 0))),
            (f"10. Lợi nhuận ròng dự kiến / {ky_label}", fmt_vnd(metrics.get("lai_rong_ky", 0))),
        ]
        bep_tp = metrics.get("bep_sl_toan_phan")
        if bep_tp is not None:
            bep_str = f"{fmt_num(bep_tp)} {don_vi}/{ky_label}"
            if mode == "monthly":
                bep_str += f" (~{metrics.get('bep_sl_ngay_toan_phan', 0):.1f} {don_vi}/ngày)"
            summary_rows.append(("11. Điểm hòa vốn toàn phần (Break-Even)", bep_str))
        if mode == "monthly" and metrics.get("payback_months") is not None:
            summary_rows.append(("12. Thời gian hoàn vốn đầu tư (Payback)", f"{metrics.get('payback_months', 0):.1f} tháng"))

        for label, val in summary_rows:
            is_bold = label.startswith("5.") or label.startswith("10.")
            pdf.set_font(font_name, "B" if is_bold else "", 9)
            pdf.cell(110, 7, txt=txt(label), border=1)
            pdf.cell(80, 7, txt=txt(val), border=1, align="R", ln=True)

        pdf.ln(3)
        pdf.set_font(font_name, "B", 11)
        pdf.set_fill_color(240, 240, 240)
        pdf.cell(75, 10, txt=txt(f"ĐIỂM KHẢ THI: {metrics.get('score', 0)}/100"), border=1, fill=True, align="C")
        pdf.cell(115, 10, txt=txt(f"KẾT LUẬN: {summary_row.get('Đánh giá', '')}"), border=1, fill=True, align="C", ln=True)
    else:
        # Dự phòng cho bản ghi cũ v1
        df_old = pd.DataFrame(payload_v2) if isinstance(payload_v2, list) else pd.DataFrame()
        render_table(
            "I. BẢNG BÓC TÁCH CHI PHÍ:",
            df_old,
            [("Nhóm chi phí", 46, "L"), ("Tên chi tiết", 56, "L"), ("ĐVT", 16, "C"), ("Định mức", 16, "R"), ("Đơn giá", 28, "R"), ("Thành tiền", 28, "R")]
        )
        pdf.set_font(font_name, "B", 10)
        pdf.cell(90, 8, txt=txt("Tổng Cost:"), border=1)
        pdf.cell(100, 8, txt=txt(fmt_vnd(summary_row.get("Tổng Cost", 0))), border=1, align="R", ln=True)
        pdf.cell(90, 8, txt=txt("Giá Bán:"), border=1)
        pdf.cell(100, 8, txt=txt(fmt_vnd(summary_row.get("Giá bán", 0))), border=1, align="R", ln=True)
        pdf.cell(90, 8, txt=txt("Lợi Nhuận:"), border=1)
        pdf.cell(100, 8, txt=txt(fmt_vnd(summary_row.get("Lợi nhuận", 0))), border=1, align="R", ln=True)
        pdf.cell(90, 8, txt=txt("Kết luận:"), border=1)
        pdf.cell(100, 8, txt=txt(summary_row.get("Đánh giá", "")), border=1, align="C", ln=True)

    temp_filename = f"temp_analysis_{datetime.now().strftime('%H%M%S_%f')}.pdf"
    pdf.output(temp_filename)
    with open(temp_filename, "rb") as f:
        pdf_bytes = f.read()
    if os.path.exists(temp_filename):
        os.remove(temp_filename)
    return pdf_bytes


# ==========================================
# GIAO DIỆN CHÍNH
# ==========================================
st.title("⚖️ Bảng Tính Giá Cost, Điểm Hòa Vốn & Đánh Giá Khả Thi Dự Án")
st.caption("Tách bạch 3 lớp chi phí (Đầu tư ban đầu → Định phí vận hành → Biến phí 1 sản phẩm) để tính chính xác Giá Cost toàn phần, Điểm hòa vốn, Hoàn vốn và ra quyết định Có nên làm hay không.")

tab_TinhCost, tab_LichSu, tab_CauHinh = st.tabs([
    "🧩 PHÂN TÍCH GIÁ COST & KHẢ THI",
    "🗂️ LỊCH SỬ & SO SÁNH DỰ ÁN",
    "⚙️ CẤU HÌNH NGÀNH NGHỀ"
])

# ==========================================
# TAB 1: PHÂN TÍCH GIÁ COST 3 LỚP
# ==========================================
with tab_TinhCost:
    # Thanh thao tác nhanh
    c_quick1, c_quick2, c_quick3 = st.columns([2.4, 1.3, 1.3])
    nganh_chon = c_quick1.selectbox(
        "Chọn Ngành Nghề / Lĩnh Vực:",
        list_nganh_nghe,
        key="select_nganh"
    )
    if c_quick2.button("☕ Nạp Ví Dụ: Quán Cà Phê", use_container_width=True, help="Điền sẵn số liệu thực tế mở quán cà phê & tính cost 1 ly cà phê đen để tham khảo cách dùng"):
        load_coffee_demo()
        st.rerun()
    if c_quick3.button("✨ Tạo Khung Trống Theo Ngành", use_container_width=True, help="Xóa số liệu cũ và tạo sẵn các đầu mục chuẩn của ngành đang chọn"):
        init_empty_template(nganh_chon)
        st.session_state["ten_du_an_input"] = ""
        st.session_state["gia_ban_input"] = 0.0
        st.rerun()

    # ------------------------------------------
    # BƯỚC 1: THIẾT LẬP MÔ HÌNH & QUY MÔ
    # ------------------------------------------
    with st.container(border=True):
        st.subheader("Bước 1: Thiết Lập Dự Án, Quy Mô & Giá Bán Dự Kiến")

        mode_options = {
            "monthly": "🏢 Kinh doanh định kỳ theo Tháng (Quán Cafe, Shop, Xưởng...)",
            "project": "📦 Dự án / Lô hàng làm 1 lần (Khuôn mẫu, Công trình, Sự kiện...)"
        }
        cur_mode = st.session_state.get("cost_mode", "monthly")
        selected_mode = st.radio(
            "Loại hình công việc:",
            options=list(mode_options.keys()),
            format_func=lambda x: mode_options[x],
            index=0 if cur_mode == "monthly" else 1,
            horizontal=True,
            key="radio_mode_select"
        )
        st.session_state["cost_mode"] = selected_mode

        r1c1, r1c2, r1c3 = st.columns([2.5, 1, 1.2])
        ten_du_an = r1c1.text_input(
            "Tên Công việc / Sản phẩm cần thẩm định:",
            key="ten_du_an_input",
            placeholder="VD: Mở quán cà phê - Ly cà phê đen, Lô 5.000 hộp nhựa..."
        )
        don_vi_sp = r1c2.text_input(
            "Đơn vị tính 1 SP:",
            key="don_vi_sp",
            placeholder="Ly, Cái, Bộ, m²..."
        ) or "SP"
        gia_ban_du_kien = r1c3.number_input(
            f"Giá bán dự kiến / 1 {don_vi_sp} (VNĐ):",
            min_value=0.0,
            step=1000.0,
            format="%.0f",
            key="gia_ban_input",
            help="Giá bạn dự định bán cho khách hàng hoặc giá thị trường khu vực."
        )

        if selected_mode == "monthly":
            r2c1, r2c2, r2c3, r2c4, r2c5 = st.columns(5)
            sl_ngay = r2c1.number_input(
                f"Dự kiến bán / ngày ({don_vi_sp}):",
                min_value=0.0,
                step=5.0,
                format="%.1f",
                key="sl_ngay_input"
            )
            so_ngay_thang = r2c2.number_input(
                "Số ngày mở cửa / tháng:",
                min_value=1,
                max_value=31,
                step=1,
                key="so_ngay_thang_input"
            )
            tong_san_luong = sl_ngay * so_ngay_thang
            thang_khau_hao = r2c3.number_input(
                "Khấu hao vốn (tháng):",
                min_value=1,
                max_value=120,
                step=6,
                key="thang_khau_hao_input",
                help="Chia đều vốn đầu tư ban đầu vào chi phí từng tháng (thường 18–36 tháng)."
            )
            ty_le_hao_hut = r2c4.number_input(
                "Hao hụt nguyên liệu (%):",
                min_value=0.0,
                max_value=50.0,
                step=1.0,
                format="%.1f",
                key="ty_le_hao_hut_input",
                help="Dự phòng đổ vỡ, pha hỏng, phế phẩm (thường 3%–5%)."
            )
            ty_le_phi_ban_hang = r2c5.number_input(
                "Thuế / Phí sàn (% DT):",
                min_value=0.0,
                max_value=50.0,
                step=0.5,
                format="%.1f",
                key="ty_le_phi_ban_hang_input",
                help="Thuế hộ KD (~1.5%), phí quẹt thẻ, hoặc chiết khấu GrabFood/ShopeeFood (20%–25%)."
            )
            st.info(f"📊 **Quy mô dự kiến:** **{fmt_num(tong_san_luong)} {don_vi_sp} / tháng** ({fmt_num(sl_ngay, 1)} {don_vi_sp}/ngày × {so_ngay_thang} ngày)")
        else:
            r2c1, r2c2, r2c3 = st.columns(3)
            tong_san_luong = r2c1.number_input(
                f"Tổng quy mô / số lượng cả dự án ({don_vi_sp}):",
                min_value=1.0,
                step=10.0,
                format="%.1f",
                key="sl_du_an_input"
            )
            so_ngay_thang = 1
            thang_khau_hao = 1
            ty_le_hao_hut = r2c2.number_input(
                "Dự phòng hao hụt / phế phẩm (%):",
                min_value=0.0,
                max_value=50.0,
                step=1.0,
                format="%.1f",
                key="ty_le_hao_hut_input"
            )
            ty_le_phi_ban_hang = r2c3.number_input(
                "Thuế / Hoa hồng bán hàng (% DT):",
                min_value=0.0,
                max_value=50.0,
                step=0.5,
                format="%.1f",
                key="ty_le_phi_ban_hang_input"
            )

    # Lấy danh mục gợi ý theo ngành đang chọn
    tpl_cur = dynamic_templates.get(nganh_chon, {"capex": ["Khác"], "opex": ["Khác"], "cogs": ["Khác"]})
    capex_cats = list(dict.fromkeys(tpl_cur.get("capex", ["Khác"]) + ["Khác"]))
    opex_cats = list(dict.fromkeys(tpl_cur.get("opex", ["Khác"]) + ["Khác"]))
    cogs_cats = list(dict.fromkeys(tpl_cur.get("cogs", ["Khác"]) + ["Khác"]))

    # ------------------------------------------
    # BƯỚC 2: BÓC TÁCH 3 LỚP CHI PHÍ
    # ------------------------------------------
    st.subheader("Bước 2: Bóc Tách Chi Tiết 3 Lớp Chi Phí")

    # LỚP 2A: ĐẦU TƯ BAN ĐẦU (CAPEX)
    with st.expander("🏗️ LỚP 1 — Chi Phí Đầu Tư Ban Đầu (CAPEX: Bỏ vốn 1 lần để mở quán / chuẩn bị dự án)", expanded=True):
        st.caption("Những khoản tiền phải chi một lần lúc ban đầu để có mặt bằng, máy móc, bàn ghế, khuôn mẫu, giấy phép...")
        capex_in = st.session_state["capex_df"].copy()
        for c in CAPEX_COLS:
            if c not in capex_in.columns:
                capex_in[c] = "" if c in ["Nhóm hạng mục", "Tên chi tiết", "Ghi chú"] else 0

        edited_capex = st.data_editor(
            capex_in,
            num_rows="dynamic",
            use_container_width=True,
            column_config={
                "Nhóm hạng mục": st.column_config.SelectboxColumn("Nhóm đầu tư", options=capex_cats, required=True),
                "Tên chi tiết": st.column_config.TextColumn("Hạng mục cụ thể", required=True),
                "Số lượng": st.column_config.NumberColumn("SL", min_value=0.0, format="%.2f"),
                "Đơn giá": st.column_config.NumberColumn("Đơn giá (VNĐ)", min_value=0, step=100000, format="%d"),
                "Thành tiền": st.column_config.NumberColumn("Thành tiền (VNĐ)", disabled=True, format="%d"),
                "Ghi chú": st.column_config.TextColumn("Ghi chú")
            },
            key="editor_capex"
        )
        if not edited_capex.empty:
            edited_capex["Số lượng"] = pd.to_numeric(edited_capex["Số lượng"], errors="coerce").fillna(0.0)
            edited_capex["Đơn giá"] = pd.to_numeric(edited_capex["Đơn giá"], errors="coerce").fillna(0.0)
            edited_capex["Thành tiền"] = edited_capex["Số lượng"] * edited_capex["Đơn giá"]
            tong_capex = float(edited_capex["Thành tiền"].sum())
        else:
            tong_capex = 0.0
        st.session_state["capex_df"] = edited_capex.copy()

        c_cap1, c_cap2 = st.columns([2, 1.5])
        c_cap1.markdown(f"**👉 Tổng Vốn Đầu Tư Ban Đầu (CAPEX):** `{fmt_vnd(tong_capex)}`")
        if selected_mode == "monthly":
            tinh_khau_hao = c_cap2.checkbox(
                f"Phân bổ khấu hao vào chi phí tháng ({fmt_vnd(tong_capex / max(thang_khau_hao, 1))}/tháng)",
                key="tinh_khau_hao_vao_opex"
            )
        else:
            tinh_khau_hao = c_cap2.checkbox(
                "Tính toàn bộ vốn chuẩn bị vào giá thành dự án",
                key="tinh_khau_hao_vao_opex"
            )

    # LỚP 2B: CHI PHÍ CỐ ĐỊNH (OPEX)
    ky_text = "hàng tháng" if selected_mode == "monthly" else "cả dự án"
    with st.expander(f"🏢 LỚP 2 — Chi Phí Vận Hành Cố Định (OPEX {ky_text}: Dù bán 0 {don_vi_sp} vẫn phải trả)", expanded=True):
        st.caption(f"Tiền thuê mặt bằng, lương nhân viên cố định, điện nước cố định, marketing, phần mềm... phát sinh {ky_text}.")
        opex_in = st.session_state["opex_df"].copy()
        for c in OPEX_COLS:
            if c not in opex_in.columns:
                opex_in[c] = "" if c in ["Nhóm chi phí", "Tên chi tiết", "ĐVT"] else 0

        edited_opex = st.data_editor(
            opex_in,
            num_rows="dynamic",
            use_container_width=True,
            column_config={
                "Nhóm chi phí": st.column_config.SelectboxColumn("Nhóm định phí", options=opex_cats, required=True),
                "Tên chi tiết": st.column_config.TextColumn("Khoản chi cụ thể", required=True),
                "ĐVT": st.column_config.TextColumn("ĐVT"),
                "Số lượng": st.column_config.NumberColumn("SL", min_value=0.0, format="%.2f"),
                "Đơn giá": st.column_config.NumberColumn("Đơn giá (VNĐ)", min_value=0, step=100000, format="%d"),
                "Thành tiền": st.column_config.NumberColumn("Thành tiền (VNĐ)", disabled=True, format="%d")
            },
            key="editor_opex"
        )
        if not edited_opex.empty:
            edited_opex["Số lượng"] = pd.to_numeric(edited_opex["Số lượng"], errors="coerce").fillna(0.0)
            edited_opex["Đơn giá"] = pd.to_numeric(edited_opex["Đơn giá"], errors="coerce").fillna(0.0)
            edited_opex["Thành tiền"] = edited_opex["Số lượng"] * edited_opex["Đơn giá"]
            tong_opex_tien_mat = float(edited_opex["Thành tiền"].sum())
        else:
            tong_opex_tien_mat = 0.0
        st.session_state["opex_df"] = edited_opex.copy()

        st.markdown(f"**👉 Tổng Chi Phí Cố Định Tiền Mặt ({ky_text}):** `{fmt_vnd(tong_opex_tien_mat)}`")

    # LỚP 2C: BIẾN PHÍ / GIÁ VỐN 1 SẢN PHẨM (COGS)
    with st.expander(f"☕ LỚP 3 — Giá Vốn Trực Tiếp Cho 1 {don_vi_sp} (COGS / Biến phí: Bán thêm 1 {don_vi_sp} tốn thêm bao nhiêu)", expanded=True):
        st.caption(f"Định mức nguyên liệu, bao bì, nhân công trực tiếp cấu thành nên đúng **1 {don_vi_sp}**.")
        cogs_in = st.session_state["cogs_df"].copy()
        for c in COGS_COLS:
            if c not in cogs_in.columns:
                cogs_in[c] = "" if c in ["Nhóm chi phí", "Tên chi tiết", "ĐVT"] else 0

        edited_cogs = st.data_editor(
            cogs_in,
            num_rows="dynamic",
            use_container_width=True,
            column_config={
                "Nhóm chi phí": st.column_config.SelectboxColumn("Nhóm biến phí", options=cogs_cats, required=True),
                "Tên chi tiết": st.column_config.TextColumn("Tên nguyên liệu / hạng mục", required=True),
                "ĐVT": st.column_config.TextColumn("ĐVT"),
                "Định mức": st.column_config.NumberColumn(f"Định mức / 1 {don_vi_sp}", min_value=0.0, format="%.3f"),
                "Đơn giá": st.column_config.NumberColumn("Đơn giá nhập (VNĐ)", min_value=0, step=1000, format="%d"),
                "Thành tiền": st.column_config.NumberColumn("Thành tiền (VNĐ)", disabled=True, format="%d")
            },
            key="editor_cogs"
        )
        if not edited_cogs.empty:
            edited_cogs["Định mức"] = pd.to_numeric(edited_cogs["Định mức"], errors="coerce").fillna(0.0)
            edited_cogs["Đơn giá"] = pd.to_numeric(edited_cogs["Đơn giá"], errors="coerce").fillna(0.0)
            edited_cogs["Thành tiền"] = edited_cogs["Định mức"] * edited_cogs["Đơn giá"]
            tong_cogs_goc = float(edited_cogs["Thành tiền"].sum())
        else:
            tong_cogs_goc = 0.0
        st.session_state["cogs_df"] = edited_cogs.copy()

        st.markdown(f"**👉 Nguyên liệu & Trực tiếp gốc / 1 {don_vi_sp}:** `{fmt_vnd(tong_cogs_goc)}`")

    # ------------------------------------------
    # CHẠY ĐỘNG CƠ TÍNH TOÁN
    # ------------------------------------------
    res = calculate_financial_model(
        mode=selected_mode,
        tong_capex=tong_capex,
        tong_opex_tien_mat=tong_opex_tien_mat,
        tong_cogs_goc=tong_cogs_goc,
        tong_san_luong=tong_san_luong,
        so_ngay_thang=so_ngay_thang,
        thang_khau_hao=thang_khau_hao,
        gia_ban=gia_ban_du_kien,
        ty_le_hao_hut=ty_le_hao_hut,
        ty_le_phi_ban_hang=ty_le_phi_ban_hang,
        tinh_khau_hao_vao_opex=tinh_khau_hao
    )

    # ------------------------------------------
    # BƯỚC 3: TỔNG HỢP GIÁ COST, HÒA VỐN & LỢI NHUẬN
    # ------------------------------------------
    st.subheader(f"Bước 3: Kết Quả Giá Cost 1 {don_vi_sp}, Điểm Hòa Vốn & Lợi Nhuận")

    # Hàng KPI tóm tắt 4 ô lớn
    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        f"Giá Cost Toàn Phần / 1 {don_vi_sp}",
        fmt_vnd(res["full_cost_sp"]),
        delta=f"Biến phí: {fmt_vnd(res['tong_bien_phi_sp'])} + Định phí: {fmt_vnd(res['dinh_phi_phan_bo_sp'])}",
        delta_color="off"
    )
    k2.metric(
        f"Lãi Ròng / 1 {don_vi_sp}",
        fmt_vnd(res["lai_rong_sp"]),
        delta=f"Biên lãi ròng: {res['margin_rong_pct']:.1f}%",
        delta_color="normal" if res["lai_rong_sp"] >= 0 else "inverse"
    )
    ky_short = "Tháng" if selected_mode == "monthly" else "Dự án"
    k3.metric(
        f"Lợi Nhuận Ròng / {ky_short}",
        fmt_vnd(res["lai_rong_ky"]),
        delta=f"Doanh thu: {fmt_vnd(res['doanh_thu_ky'])}",
        delta_color="normal" if res["lai_rong_ky"] >= 0 else "inverse"
    )
    if selected_mode == "monthly":
        if res["payback_months"] is not None:
            pb_display = f"{res['payback_months']:.1f} tháng" if res["payback_months"] > 0 else "Không cần vốn"
            roi_sub = f"ROI: {res['roi_nam_pct']:.1f}% / năm" if res["roi_nam_pct"] is not None else "Không chôn vốn"
        else:
            pb_display = "Không hoàn vốn"
            roi_sub = "Dòng tiền âm"
        k4.metric("Thời Gian Hoàn Vốn", pb_display, delta=roi_sub, delta_color="off")
    else:
        roi_str = f"{res['roi_nam_pct']:.1f}%" if res["roi_nam_pct"] is not None else "0%"
        k4.metric("Tỷ Suất Lãi / Tổng Vốn", roi_str, delta=f"Tổng chi: {fmt_vnd(res['tong_chi_phi_ky'])}", delta_color="off")

    # Chi tiết 2 cột: Cấu trúc giá 1 SP & Điểm hòa vốn + Gợi ý giá bán
    col_u1, col_u2 = st.columns([1.1, 1])

    with col_u1:
        with st.container(border=True):
            st.markdown(f"#### 🔍 Bóc Tách Cấu Trúc 1 {don_vi_sp} (Unit Economics)")
            unit_df = pd.DataFrame([
                {"Thành phần": f"1. Nguyên liệu & Trực tiếp gốc (COGS)", "Số tiền (VNĐ)": res["tong_cogs_goc"], "Tỷ trọng / Giá bán": f"{(res['tong_cogs_goc']/gia_ban_du_kien*100):.1f}%" if gia_ban_du_kien > 0 else "-"},
                {"Thành phần": f"2. Dự phòng hao hụt ({ty_le_hao_hut:.1f}%)", "Số tiền (VNĐ)": res["hao_hut_sp"], "Tỷ trọng / Giá bán": f"{(res['hao_hut_sp']/gia_ban_du_kien*100):.1f}%" if gia_ban_du_kien > 0 else "-"},
                {"Thành phần": f"3. Thuế / Phí bán hàng ({ty_le_phi_ban_hang:.1f}% DT)", "Số tiền (VNĐ)": res["phi_ban_hang_sp"], "Tỷ trọng / Giá bán": f"{ty_le_phi_ban_hang:.1f}%"},
                {"Thành phần": f"➡️ TỔNG BIẾN PHÍ / 1 {don_vi_sp}", "Số tiền (VNĐ)": res["tong_bien_phi_sp"], "Tỷ trọng / Giá bán": f"{(res['tong_bien_phi_sp']/gia_ban_du_kien*100):.1f}%" if gia_ban_du_kien > 0 else "-"},
                {"Thành phần": f"4. Định phí & Khấu hao phân bổ / 1 {don_vi_sp}", "Số tiền (VNĐ)": res["dinh_phi_phan_bo_sp"], "Tỷ trọng / Giá bán": f"{(res['dinh_phi_phan_bo_sp']/gia_ban_du_kien*100):.1f}%" if gia_ban_du_kien > 0 else "-"},
                {"Thành phần": f"📌 TỔNG GIÁ COST TOÀN PHẦN (Full Cost)", "Số tiền (VNĐ)": res["full_cost_sp"], "Tỷ trọng / Giá bán": f"{(res['full_cost_sp']/gia_ban_du_kien*100):.1f}%" if gia_ban_du_kien > 0 else "-"},
                {"Thành phần": f"💰 LÃI GỘP (Giá bán - Biến phí)", "Số tiền (VNĐ)": res["lai_gop_sp"], "Tỷ trọng / Giá bán": f"{res['margin_gop_pct']:.1f}%"},
                {"Thành phần": f"🏆 LÃI RÒNG (Giá bán - Full Cost)", "Số tiền (VNĐ)": res["lai_rong_sp"], "Tỷ trọng / Giá bán": f"{res['margin_rong_pct']:.1f}%"},
            ])
            st.dataframe(
                unit_df,
                use_container_width=True,
                hide_index=True,
                column_config={"Số tiền (VNĐ)": st.column_config.NumberColumn(format="%d đ")}
            )

    with col_u2:
        with st.container(border=True):
            st.markdown("#### 🎯 Điểm Hòa Vốn (Break-Even Point)")
            if res["bep_sl_toan_phan"] is not None:
                if selected_mode == "monthly":
                    st.write(f"- **Hòa vốn tiền mặt (đủ trả mặt bằng, lương, điện nước):** `{fmt_num(res['bep_sl_tien_mat'])} {don_vi_sp}/tháng` (~**{res['bep_sl_ngay_tien_mat']:.1f} {don_vi_sp}/ngày**)")
                    st.write(f"- **Hòa vốn toàn phần (gồm cả khấu hao vốn đầu tư):** `{fmt_num(res['bep_sl_toan_phan'])} {don_vi_sp}/tháng` (~**{res['bep_sl_ngay_toan_phan']:.1f} {don_vi_sp}/ngày**)")
                    st.write(f"- **Doanh thu hòa vốn tối thiểu:** `{fmt_vnd(res['bep_doanh_thu'])} / tháng`")
                else:
                    st.write(f"- **Sản lượng hòa vốn toàn phần:** `{fmt_num(res['bep_sl_toan_phan'])} {don_vi_sp}` (so với quy mô `{fmt_num(tong_san_luong)} {don_vi_sp}`)")
                    st.write(f"- **Doanh thu hòa vốn tối thiểu:** `{fmt_vnd(res['bep_doanh_thu'])}`")

                safety_color = "green" if res["bien_an_toan_pct"] >= 20 else ("orange" if res["bien_an_toan_pct"] > 0 else "red")
                st.markdown(f"- **Biên an toàn (Safety Margin):** <span style='color:{safety_color}; font-weight:bold;'>{res['bien_an_toan_pct']:.1f}%</span>", unsafe_allow_html=True)
            else:
                st.error("⚠️ Không thể tính điểm hòa vốn vì Giá bán đang ≤ Biến phí trên 1 sản phẩm!")

            st.markdown("#### 🏷️ Gợi Ý Khung Giá Bán Tham Khảo")
            df_price = pd.DataFrame(res["pricing_suggestions"])
            st.dataframe(
                df_price,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Giá bán gợi ý / 1 SP": st.column_config.NumberColumn(format="%d đ"),
                    "Chênh lệch so với giá hiện tại": st.column_config.NumberColumn(format="%+d đ")
                }
            )

    # Phân tích 3 Kịch bản độ nhạy (What-If)
    with st.container(border=True):
        st.markdown("#### 📈 Mô Phỏng 3 Kịch Bản Kinh Doanh (Kiểm Tra Rủi Ro Khi Khách Ít Đi)")
        df_scen = pd.DataFrame(res["scenarios"])
        st.dataframe(
            df_scen,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Sản lượng / ngày": st.column_config.NumberColumn(f"SL / {'ngày' if selected_mode == 'monthly' else 'dự án'}", format="%.1f"),
                "Tổng sản lượng": st.column_config.NumberColumn(f"Tổng {don_vi_sp}/{ky_short}", format="%.0f"),
                "Doanh thu": st.column_config.NumberColumn("Doanh thu (VNĐ)", format="%d đ"),
                "Lợi nhuận ròng": st.column_config.NumberColumn("Lợi nhuận ròng (VNĐ)", format="%+d đ")
            }
        )

    # ------------------------------------------
    # BƯỚC 4: CHẤM ĐIỂM & RA QUYẾT ĐỊNH (GO / NO-GO)
    # ------------------------------------------
    st.subheader("Bước 4: Thẩm Định & Ra Quyết Định (Có Nên Làm Hay Không?)")
    c_dec1, c_dec2 = st.columns([1.2, 1])

    with c_dec1:
        with st.container(border=True):
            st.markdown(f"### Điểm Khả Thi: **{res['score']} / 100**")
            st.progress(min(max(int(res["score"]), 0), 100))

            if res["decision_level"] == "success":
                st.success(f"⭐⭐⭐ {res['decision']}")
            elif res["decision_level"] == "warning":
                st.warning(f"⭐⭐ {res['decision']}")
            elif res["decision_level"] == "error":
                st.error(f"🛑 {res['decision']}")
            else:
                st.info("ℹ️ Vui lòng nhập đủ chi phí và giá bán dự kiến để hệ thống chấm điểm.")

            if res["strengths"]:
                st.markdown("**Điểm mạnh:**")
                for s_item in res["strengths"]:
                    st.write(f"✅ {s_item}")
            if res["warnings"]:
                st.markdown("**Cảnh báo rủi ro cần lưu ý:**")
                for w_item in res["warnings"]:
                    st.write(f"⚠️ {w_item}")

    with c_dec2:
        with st.container(border=True):
            st.markdown("### 💾 Lưu Hồ Sơ & Xuất Báo Cáo")
            st.caption("Lưu lại để so sánh giữa nhiều phương án kinh doanh khác nhau trong Tab Lịch Sử.")

            payload_to_save = {
                "version": 2,
                "params": {
                    "mode": selected_mode,
                    "don_vi_sp": don_vi_sp,
                    "sl_ngay": float(st.session_state.get("sl_ngay_input", 0.0)) if selected_mode == "monthly" else 0.0,
                    "so_ngay_thang": int(so_ngay_thang),
                    "tong_san_luong": float(tong_san_luong),
                    "thang_khau_hao": int(thang_khau_hao),
                    "gia_ban": float(gia_ban_du_kien),
                    "ty_le_hao_hut": float(ty_le_hao_hut),
                    "ty_le_phi_ban_hang": float(ty_le_phi_ban_hang),
                    "tinh_khau_hao_vao_opex": bool(tinh_khau_hao)
                },
                "capex": edited_capex.to_dict(orient="records"),
                "opex": edited_opex.to_dict(orient="records"),
                "cogs": edited_cogs.to_dict(orient="records"),
                "metrics": {
                    k: v for k, v in res.items()
                    if k not in ["pricing_suggestions", "scenarios", "warnings", "strengths"]
                }
            }

            summary_preview = {
                "Ngày": datetime.today().strftime("%d/%m/%Y"),
                "Tên dự án": ten_du_an or "Chua_dat_ten",
                "Ngành nghề": nganh_chon,
                "Quy mô": tong_san_luong,
                "Tổng Cost": round(res["full_cost_sp"], 0),
                "Giá bán": round(gia_ban_du_kien, 0),
                "Lợi nhuận": round(res["lai_rong_sp"], 0),
                "Margin (%)": round(res["margin_rong_pct"], 2),
                "Đánh giá": res["decision"]
            }

            btn_save, btn_pdf_now = st.columns(2)
            if btn_save.button("💾 Lưu Hồ Sơ", type="primary", use_container_width=True):
                if not ten_du_an or not ten_du_an.strip():
                    st.error("⚠️ Vui lòng nhập Tên Công việc / Dự án ở Bước 1!")
                elif res["full_cost_sp"] <= 0 and tong_capex <= 0:
                    st.error("⚠️ Bạn chưa nhập chi phí nào!")
                else:
                    with st.spinner("Đang lưu hồ sơ phân tích..."):
                        new_record = dict(summary_preview)
                        new_record["Chi tiết BOM"] = json.dumps(payload_to_save, ensure_ascii=False)
                        append_data(new_record, "wanchi_costing_v2", df_Costing)
                    st.success("✅ Đã lưu hồ sơ thành công! Xem và so sánh tại Tab Lịch Sử.")
                    time.sleep(0.6)
                    st.rerun()

            if btn_pdf_now.button("📄 Tạo PDF Ngay", use_container_width=True):
                with st.spinner("Đang tạo báo cáo PDF..."):
                    pdf_bytes_now = export_feasibility_pdf(summary_preview, payload_to_save)
                safe_name = remove_accents(ten_du_an or "PhanTichCost").replace(" ", "_")
                st.download_button(
                    "⬇️ TẢI BÁO CÁO PDF",
                    data=pdf_bytes_now,
                    file_name=f"TuanQuang_Cost_{safe_name}.pdf",
                    mime="application/pdf",
                    use_container_width=True
                )


# ==========================================
# TAB 2: LỊCH SỬ & SO SÁNH NHIỀU DỰ ÁN
# ==========================================
with tab_LichSu:
    st.subheader("🗂️ Danh Sách Các Dự Án Đã Thẩm Định")

    if df_Costing.empty:
        st.info("Chưa có dự án nào được lưu. Hãy thực hiện phân tích ở Tab 1 và bấm 'Lưu Hồ Sơ'.")
    else:
        edited_LichSu = st.data_editor(
            df_Costing,
            num_rows="dynamic",
            use_container_width=True,
            column_config={
                "Chi tiết BOM": None,
                "Tổng Cost": st.column_config.NumberColumn("Full Cost / 1 SP", format="%d đ"),
                "Giá bán": st.column_config.NumberColumn("Giá bán / 1 SP", format="%d đ"),
                "Lợi nhuận": st.column_config.NumberColumn("Lãi ròng / 1 SP", format="%+d đ"),
                "Margin (%)": st.column_config.NumberColumn("Biên lãi ròng (%)", format="%.2f%%")
            },
            key="edit_cost_history"
        )

        if st.button("💾 Cập nhật thay đổi Bảng Lịch Sử"):
            with st.spinner("Đang cập nhật..."):
                save_data(edited_LichSu, "wanchi_costing_v2")
            st.success("✅ Đã cập nhật lịch sử thành công!")
            st.rerun()

        st.markdown("---")
        st.subheader("⚖️ So Sánh Nhanh Nhiều Công Việc / Dự Án (Chọn Việc Đáng Làm Nhất)")
        list_du_an_ls = df_Costing["Tên dự án"].dropna().unique().tolist()
        chon_so_sanh = st.multiselect(
            "Chọn từ 2 dự án trở lên để đặt lên bàn cân so sánh:",
            options=list_du_an_ls,
            default=list_du_an_ls[:min(3, len(list_du_an_ls))]
        )
        if len(chon_so_sanh) >= 2:
            comp_rows = []
            for da_name in chon_so_sanh:
                r = df_Costing[df_Costing["Tên dự án"] == da_name].iloc[-1]
                capex_v, lr_ky_v, pb_v, score_v = 0, 0, "-", "-"
                try:
                    p_json = json.loads(str(r.get("Chi tiết BOM", "")))
                    if isinstance(p_json, dict) and p_json.get("version") == 2:
                        m = p_json.get("metrics", {})
                        capex_v = m.get("tong_capex", 0)
                        lr_ky_v = m.get("lai_rong_ky", 0)
                        pb_m = m.get("payback_months")
                        pb_v = f"{pb_m:.1f} tháng" if pb_m is not None else "-"
                        score_v = f"{m.get('score', 0)}/100"
                except Exception:
                    pass
                comp_rows.append({
                    "Tên dự án": da_name,
                    "Vốn ban đầu (CAPEX)": capex_v,
                    "Full Cost / 1 SP": float(r.get("Tổng Cost", 0) or 0),
                    "Giá bán / 1 SP": float(r.get("Giá bán", 0) or 0),
                    "Biên lãi ròng (%)": float(r.get("Margin (%)", 0) or 0),
                    "Lãi ròng / Kỳ": lr_ky_v,
                    "Hoàn vốn": pb_v,
                    "Điểm": score_v,
                    "Kết luận": r.get("Đánh giá", "")
                })
            st.dataframe(
                pd.DataFrame(comp_rows),
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Vốn ban đầu (CAPEX)": st.column_config.NumberColumn(format="%d đ"),
                    "Full Cost / 1 SP": st.column_config.NumberColumn(format="%d đ"),
                    "Giá bán / 1 SP": st.column_config.NumberColumn(format="%d đ"),
                    "Biên lãi ròng (%)": st.column_config.NumberColumn(format="%.1f%%"),
                    "Lãi ròng / Kỳ": st.column_config.NumberColumn(format="%+d đ")
                }
            )

        st.markdown("---")
        st.subheader("🔍 Mổ Xẻ Chi Tiết, Nạp Lại Chỉnh Sửa & In PDF")
        chon_da = st.selectbox("Chọn 1 dự án để xem chi tiết:", ["(Vui lòng chọn)"] + list_du_an_ls)

        if chon_da != "(Vui lòng chọn)":
            row_info = df_Costing[df_Costing["Tên dự án"] == chon_da].iloc[-1]
            c_info, c_load, c_pdf = st.columns([2.4, 1.1, 1.1])
            c_info.markdown(
                f"**Lĩnh vực:** {row_info.get('Ngành nghề', '')} | **Biên lãi:** `{float(row_info.get('Margin (%)', 0)):.2f}%` | **Kết luận:** {row_info.get('Đánh giá', '')}"
            )

            if c_load.button("🔄 Nạp Lại Vào Bảng Tính", use_container_width=True):
                if load_record_to_editor(row_info):
                    st.success("✅ Đã nạp vào Tab 1! Hãy chuyển sang Tab 'PHÂN TÍCH GIÁ COST & KHẢ THI' để chỉnh sửa.")
                    time.sleep(0.5)
                    st.rerun()
                else:
                    st.error("Không đọc được dữ liệu chi tiết của dự án này.")

            try:
                parsed_bom = json.loads(str(row_info.get("Chi tiết BOM", "")))
                if c_pdf.button("📄 Xuất Báo Cáo PDF", use_container_width=True):
                    with st.spinner("Đang xuất PDF..."):
                        pdf_file = export_feasibility_pdf(row_info, parsed_bom)
                    safe_fn = remove_accents(chon_da).replace(" ", "_")
                    c_pdf.download_button(
                        "⬇️ TẢI PDF XUỐNG",
                        pdf_file,
                        f"TuanQuang_PhanTich_{safe_fn}.pdf",
                        "application/pdf",
                        use_container_width=True
                    )

                if isinstance(parsed_bom, dict) and parsed_bom.get("version") == 2:
                    t1, t2, t3 = st.tabs(["🏗️ Đầu tư ban đầu (CAPEX)", "🏢 Định phí (OPEX)", "☕ Biến phí 1 SP (COGS)"])
                    with t1:
                        st.dataframe(pd.DataFrame(parsed_bom.get("capex", [])), use_container_width=True, hide_index=True)
                    with t2:
                        st.dataframe(pd.DataFrame(parsed_bom.get("opex", [])), use_container_width=True, hide_index=True)
                    with t3:
                        st.dataframe(pd.DataFrame(parsed_bom.get("cogs", [])), use_container_width=True, hide_index=True)
                elif isinstance(parsed_bom, list):
                    st.dataframe(pd.DataFrame(parsed_bom), use_container_width=True, hide_index=True)
            except Exception:
                st.error("Lỗi khi đọc dữ liệu chi tiết của dự án này.")


# ==========================================
# TAB 3: QUẢN LÝ CẤU TRÚC NGÀNH NGHỀ ĐỘNG
# ==========================================
with tab_CauHinh:
    st.header("⚙️ Quản Lý Khung Chi Phí Chuẩn 3 Lớp Theo Ngành")
    st.markdown("Tùy chỉnh sẵn các hạng mục **Đầu tư ban đầu**, **Định phí** và **Biến phí 1 SP** cho từng ngành nghề để lần sau chỉ việc gọi ra dùng ngay.")

    c_edit, c_add = st.columns([2.2, 1])

    with c_edit.container(border=True):
        st.subheader("✏️ Sửa Cấu Trúc Ngành Hiện Có")
        nganh_sua = st.selectbox("Chọn ngành nghề:", list_nganh_nghe, key="sel_nganh_sua")

        if nganh_sua:
            tpl_sua = dynamic_templates.get(nganh_sua, {})
            sc1, sc2 = st.columns(2)
            sua_mode = sc1.selectbox(
                "Mô hình mặc định:",
                ["monthly", "project"],
                index=0 if tpl_sua.get("mode", "monthly") == "monthly" else 1,
                format_func=lambda x: "Kinh doanh theo Tháng" if x == "monthly" else "Dự án / Lô hàng 1 lần",
                key=f"mode_{nganh_sua}"
            )
            sua_dvt = sc2.text_input("Đơn vị sản phẩm mặc định:", value=tpl_sua.get("don_vi_sp", "SP"), key=f"dvt_{nganh_sua}")

            st1, st2, st3 = st.tabs(["🏗️ Nhóm Đầu tư (CAPEX)", "🏢 Nhóm Định phí (OPEX)", "☕ Nhóm Biến phí (COGS)"])
            with st1:
                ed_cap = st.data_editor(pd.DataFrame({"Hạng mục": tpl_sua.get("capex", [])}), num_rows="dynamic", use_container_width=True, key=f"ed_cap_{nganh_sua}")
            with st2:
                ed_op = st.data_editor(pd.DataFrame({"Hạng mục": tpl_sua.get("opex", [])}), num_rows="dynamic", use_container_width=True, key=f"ed_op_{nganh_sua}")
            with st3:
                ed_cg = st.data_editor(pd.DataFrame({"Hạng mục": tpl_sua.get("cogs", [])}), num_rows="dynamic", use_container_width=True, key=f"ed_cg_{nganh_sua}")

            if st.button(f"💾 Lưu Cấu Trúc Ngành '{nganh_sua}'", type="primary"):
                with st.spinner("Đang lưu cấu trúc ngành..."):
                    new_struct = {
                        "mode": sua_mode,
                        "don_vi_sp": sua_dvt.strip() or "SP",
                        "capex": [str(x).strip() for x in ed_cap["Hạng mục"].dropna().tolist() if str(x).strip()],
                        "opex": [str(x).strip() for x in ed_op["Hạng mục"].dropna().tolist() if str(x).strip()],
                        "cogs": [str(x).strip() for x in ed_cg["Hạng mục"].dropna().tolist() if str(x).strip()]
                    }
                    if not df_templates.empty and nganh_sua in df_templates["Tên ngành nghề"].values:
                        idx = df_templates.index[df_templates["Tên ngành nghề"] == nganh_sua].tolist()[0]
                        df_templates.at[idx, "Cấu trúc JSON"] = json.dumps(new_struct, ensure_ascii=False)
                    else:
                        df_templates = pd.concat([
                            df_templates,
                            pd.DataFrame([{"Tên ngành nghề": nganh_sua, "Cấu trúc JSON": json.dumps(new_struct, ensure_ascii=False)}])
                        ], ignore_index=True)
                    save_data(df_templates, "wanchi_templates_v2")
                st.success("✅ Đã lưu cấu trúc ngành thành công!")
                st.rerun()

    with c_add.container(border=True):
        st.subheader("➕ Tạo Ngành Nghề Mới")
        ten_nganh_moi = st.text_input("Tên ngành nghề mới:", placeholder="VD: 7. Tiệm Rửa Xe / Spa...")
        mode_moi = st.selectbox(
            "Loại hình:",
            ["monthly", "project"],
            format_func=lambda x: "Kinh doanh theo Tháng" if x == "monthly" else "Dự án / Lô hàng 1 lần"
        )
        dvt_moi = st.text_input("Đơn vị sản phẩm:", value="Lượt")

        if st.button("➕ Tạo Ngành Mới", use_container_width=True):
            if not ten_nganh_moi.strip():
                st.error("Vui lòng nhập tên ngành!")
            elif ten_nganh_moi.strip() in list_nganh_nghe:
                st.error("Tên ngành này đã tồn tại!")
            else:
                with st.spinner("Đang tạo ngành mới..."):
                    default_struct = {
                        "mode": mode_moi,
                        "don_vi_sp": dvt_moi.strip() or "SP",
                        "capex": ["Cọc mặt bằng / Chuẩn bị ban đầu", "Máy móc & Thiết bị", "Decor & Bảng hiệu"],
                        "opex": ["Thuê mặt bằng", "Lương nhân sự cố định", "Điện, Nước, Internet, Marketing"],
                        "cogs": ["Nguyên vật liệu chính", "Vật tư tiêu hao / Bao bì", "Nhân công trực tiếp"]
                    }
                    new_row = {
                        "Tên ngành nghề": ten_nganh_moi.strip(),
                        "Cấu trúc JSON": json.dumps(default_struct, ensure_ascii=False)
                    }
                    append_data(new_row, "wanchi_templates_v2", df_templates)
                st.success(f"✅ Đã tạo ngành '{ten_nganh_moi.strip()}' thành công!")
                st.rerun()
