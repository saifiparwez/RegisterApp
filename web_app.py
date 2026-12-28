import streamlit as st
import google.generativeai as genai
import pandas as pd
from PIL import Image
import sqlite3
import io
import hashlib
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# App Configuration
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="Document & Register Digitization Portal",
    page_icon="📄",
    layout="wide",
    initial_sidebar_state="expanded",
)

DB_FILE = "register_records.db"
MODEL_NAME = "gemini-3.5-flash-lite"


# ---------------------------------------------------------------------------
# Security & Authentication Helpers
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def get_credentials():
    username = st.secrets.get("APP_USERNAME", "admin") if "APP_USERNAME" in st.secrets else "admin"
    password = st.secrets.get("APP_PASSWORD", "ChangeMe@2026") if "APP_PASSWORD" in st.secrets else "ChangeMe@2026"
    return username, hash_password(password)


def init_session():
    if "authenticated" not in st.session_state:
        st.session_state["authenticated"] = False
    if "user" not in st.session_state:
        st.session_state["user"] = None


def render_login_screen():
    st.markdown("<br><br>", unsafe_allow_html=True)
    _, col, _ = st.columns([1, 1.3, 1])
    with col:
        st.markdown(
            "<h2 style='text-align: center; margin-bottom: 0;'>Register Digitization Portal</h2>",
            unsafe_allow_html=True,
        )
        st.markdown(
            "<p style='text-align: center; color: #6c757d;'>Authorized Personnel Only — Please sign in to continue.</p>",
            unsafe_allow_html=True,
        )
        st.divider()

        with st.form("enterprise_login_form", clear_on_submit=False):
            username = st.text_input("Username", placeholder="Enter your username")
            password = st.text_input("Password", type="password", placeholder="Enter your password")
            submitted = st.form_submit_button("Sign In", type="primary", use_container_width=True)

            if submitted:
                valid_user, valid_hash = get_credentials()
                if username.strip() == valid_user and hash_password(password) == valid_hash:
                    st.session_state["authenticated"] = True
                    st.session_state["user"] = username.strip()
                    st.rerun()
                else:
                    st.error("Invalid username or password. Please verify your credentials.")

        st.caption("For access requests or password resets, contact your system administrator.")


# ---------------------------------------------------------------------------
# Database Layer (SQLite with Schema-Safe Logging)
# ---------------------------------------------------------------------------
def init_db():
    with sqlite3.connect(DB_FILE) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp_utc TEXT NOT NULL,
                uploaded_by TEXT NOT NULL,
                filename TEXT NOT NULL,
                rows_extracted INTEGER NOT NULL
            )
            """
        )
        conn.commit()


def save_records(df: pd.DataFrame, filename: str, uploaded_by: str):
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    df_to_save = df.copy()
    df_to_save["ingested_at_utc"] = now_utc
    df_to_save["source_file"] = filename
    df_to_save["uploaded_by"] = uploaded_by

    with sqlite3.connect(DB_FILE) as conn:
        try:
            df_to_save.to_sql("extracted_entries", conn, if_exists="append", index=False)
        except Exception:
            df_to_save.to_sql("extracted_entries", conn, if_exists="replace", index=False)

        conn.execute(
            "INSERT INTO audit_log (timestamp_utc, uploaded_by, filename, rows_extracted) VALUES (?, ?, ?, ?)",
            (now_utc, uploaded_by, filename, int(len(df))),
        )
        conn.commit()


# ---------------------------------------------------------------------------
# AI Extraction Layer (Images + PDF Support)
# ---------------------------------------------------------------------------
def extract_table_from_file(uploaded_file, api_key: str) -> pd.DataFrame:
    genai.configure(api_key=api_key)
    model = genai.GenerativeModel(MODEL_NAME)
    prompt = (
        "Extract the complete tabular data from this handwritten or printed register document/image. "
        "If it is a multi-page PDF, combine all tables with consistent columns. "
        "Return ONLY valid CSV with clear column headers. "
        "Do not include markdown code fences, explanations, or extra commentary."
    )

    file_bytes = uploaded_file.getvalue()
    mime_type = uploaded_file.type or ""
    filename_lower = uploaded_file.name.lower()

    if mime_type == "application/pdf" or filename_lower.endswith(".pdf"):
        content_part = {"mime_type": "application/pdf", "data": file_bytes}
        response = model.generate_content([prompt, content_part])
    else:
        image = Image.open(io.BytesIO(file_bytes))
        response = model.generate_content([prompt, image])

    raw_csv = (
        response.text.strip()
        .replace("```csv", "")
        .replace("```", "")
        .strip()
    )
    return pd.read_csv(io.StringIO(raw_csv))


def dataframe_to_excel_bytes(df: pd.DataFrame) -> bytes:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Extracted Data")
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Application Entry Point
# ---------------------------------------------------------------------------
init_session()
if not st.session_state["authenticated"]:
    render_login_screen()
    st.stop()

init_db()

# Sidebar
api_key = st.secrets.get("GEMINI_API_KEY") if "GEMINI_API_KEY" in st.secrets else None
with st.sidebar:
    st.markdown(f"**Signed in as:** `{st.session_state['user']}`")
    if st.button("Sign Out", use_container_width=True):
        st.session_state["authenticated"] = False
        st.session_state["user"] = None
        st.rerun()

    st.divider()
    st.subheader("Configuration")
    if api_key:
        st.success("API Key: Connected via Secrets")
    else:
        api_key = st.text_input("Gemini API Key", type="password")
        st.caption("Configure `GEMINI_API_KEY` in Streamlit Secrets for production.")

    st.caption(f"Model: `{MODEL_NAME}`")

# Header
st.title("Register & Document Digitization Portal")
st.write("Convert handwritten or printed operational registers (Images or PDFs) into structured Excel (.xlsx) reports with full audit logging.")

tab_convert, tab_audit = st.tabs(["Digitize Register", "Audit Log & Database"])

with tab_convert:
    uploaded_file = st.file_uploader(
        "Upload Register File (JPG, JPEG, PNG, WEBP, BMP, TIFF, PDF)",
        type=["jpg", "jpeg", "png", "webp", "bmp", "tiff", "pdf"],
        help="Upload a clear photo or a scanned PDF register document.",
    )

    if uploaded_file:
        is_pdf = (uploaded_file.type == "application/pdf") or uploaded_file.name.lower().endswith(".pdf")
        if is_pdf:
            st.info(f"PDF uploaded: **{uploaded_file.name}** ({round(len(uploaded_file.getvalue()) / 1024, 1)} KB)")
        else:
            image = Image.open(uploaded_file)
            st.image(image, caption=f"Preview: {uploaded_file.name}", use_container_width=True)

        if st.button("Extract & Convert to Excel", type="primary"):
            if not api_key:
                st.error("Gemini API Key is required. Add it in the sidebar or Streamlit Secrets.")
            else:
                with st.spinner("Processing file and extracting structured data..."):
                    try:
                        df = extract_table_from_file(uploaded_file, api_key)
                        st.success(f"Extraction complete — {len(df)} records processed.")
                        st.dataframe(df, use_container_width=True)

                        save_records(df, uploaded_file.name, st.session_state["user"])
                        st.info("Records saved to local database and logged in Audit History.")

                        excel_bytes = dataframe_to_excel_bytes(df)
                        export_name = f"digitized_register_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.xlsx"
                        st.download_button(
                            label="Download Excel Report (.xlsx)",
                            data=excel_bytes,
                            file_name=export_name,
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        )
                    except Exception as exc:
                        st.error(f"Processing failed: {exc}")

with tab_audit:
    st.subheader("Upload Audit Trail")
    with sqlite3.connect(DB_FILE) as conn:
        try:
            audit_df = pd.read_sql("SELECT * FROM audit_log ORDER BY id DESC", conn)
            st.dataframe(audit_df, use_container_width=True)
        except Exception:
            st.info("No upload activity recorded yet.")

        st.subheader("Stored Register Entries")
        try:
            entries_df = pd.read_sql("SELECT * FROM extracted_entries", conn)
            if not entries_df.empty:
                st.dataframe(entries_df, use_container_width=True)
                st.download_button(
                    label="Export Full Database (.xlsx)",
                    data=dataframe_to_excel_bytes(entries_df),
                    file_name="register_database_export.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            else:
                st.info("No extracted records stored yet.")
        except Exception:
            st.info("No extracted records stored yet.")
