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
# Security, Authentication & Database Setup
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def get_default_credentials():
    username = st.secrets.get("APP_USERNAME", "admin") if "APP_USERNAME" in st.secrets else "admin"
    password = st.secrets.get("APP_PASSWORD", "ChangeMe@2026") if "APP_PASSWORD" in st.secrets else "ChangeMe@2026"
    recovery_key = st.secrets.get("RECOVERY_KEY", "RESET-2026") if "RECOVERY_KEY" in st.secrets else "RESET-2026"
    return username, password, recovery_key


def init_db():
    default_user, default_pass, _ = get_default_credentials()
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
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_users (
                username TEXT PRIMARY KEY,
                password_hash TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL
            )
            """
        )
        # Seed default admin user if table is empty
        existing = conn.execute(
            "SELECT username FROM app_users WHERE username = ?", (default_user,)
        ).fetchone()
        if not existing:
            now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            conn.execute(
                "INSERT INTO app_users (username, password_hash, updated_at_utc) VALUES (?, ?, ?)",
                (default_user, hash_password(default_pass), now_utc),
            )
        conn.commit()


def verify_login(username: str, password: str) -> bool:
    with sqlite3.connect(DB_FILE) as conn:
        row = conn.execute(
            "SELECT password_hash FROM app_users WHERE username = ?", (username.strip(),)
        ).fetchone()
    return bool(row and row[0] == hash_password(password))


def update_user_password(username: str, new_password: str) -> bool:
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    with sqlite3.connect(DB_FILE) as conn:
        cur = conn.execute(
            "UPDATE app_users SET password_hash = ?, updated_at_utc = ? WHERE username = ?",
            (hash_password(new_password), now_utc, username.strip()),
        )
        conn.commit()
        return cur.rowcount > 0


def init_session():
    if "authenticated" not in st.session_state:
        st.session_state["authenticated"] = False
    if "user" not in st.session_state:
        st.session_state["user"] = None


# ---------------------------------------------------------------------------
# Login & Forgot Password UI
# ---------------------------------------------------------------------------
def render_login_screen():
    st.markdown("<br>", unsafe_allow_html=True)
    _, col, _ = st.columns([1, 1.4, 1])
    with col:
        st.markdown(
            "<h2 style='text-align: center; margin-bottom: 0;'>Register Digitization Portal</h2>",
            unsafe_allow_html=True,
        )
        st.markdown(
            "<p style='text-align: center; color: #6c757d;'>Authorized Personnel Only</p>",
            unsafe_allow_html=True,
        )
        st.divider()

        login_tab, forgot_tab = st.tabs(["Sign In", "Forgot Password?"])

        with login_tab:
            with st.form("enterprise_login_form", clear_on_submit=False):
                username = st.text_input("Username", placeholder="Enter your username")
                password = st.text_input("Password", type="password", placeholder="Enter your password")
                submitted = st.form_submit_button("Sign In", type="primary", use_container_width=True)

                if submitted:
                    if verify_login(username, password):
                        st.session_state["authenticated"] = True
                        st.session_state["user"] = username.strip()
                        st.rerun()
                    else:
                        st.error("Invalid username or password. Please verify your credentials.")

        with forgot_tab:
            st.caption("Use the organization's Recovery Key to reset your password.")
            with st.form("forgot_password_form", clear_on_submit=True):
                reset_user = st.text_input("Username", placeholder="e.g., admin")
                recovery_input = st.text_input("Recovery Key", type="password", placeholder="Enter Recovery Key")
                new_pass = st.text_input("New Password", type="password", placeholder="Minimum 6 characters")
                confirm_pass = st.text_input("Confirm New Password", type="password", placeholder="Re-enter new password")
                reset_submitted = st.form_submit_button("Reset Password", type="primary", use_container_width=True)

                if reset_submitted:
                    _, _, valid_recovery_key = get_default_credentials()
                    if recovery_input != valid_recovery_key:
                        st.error("Invalid Recovery Key. Contact your system administrator.")
                    elif len(new_pass) < 6:
                        st.error("New password must be at least 6 characters long.")
                    elif new_pass != confirm_pass:
                        st.error("Passwords do not match.")
                    else:
                        if update_user_password(reset_user, new_pass):
                            st.success("Password reset successfully! Please switch to the Sign In tab.")
                        else:
                            st.error("Username not found.")


# ---------------------------------------------------------------------------
# Database Logging Layer
# ---------------------------------------------------------------------------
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
init_db()
init_session()

if not st.session_state["authenticated"]:
    render_login_screen()
    st.stop()

# Sidebar
api_key = st.secrets.get("GEMINI_API_KEY") if "GEMINI_API_KEY" in st.secrets else None
with st.sidebar:
    st.markdown(f"**Signed in as:** `{st.session_state['user']}`")
    if st.button("Sign Out", use_container_width=True):
        st.session_state["authenticated"] = False
        st.session_state["user"] = None
        st.rerun()

    st.divider()
    with st.expander("Change Password"):
        with st.form("change_password_form", clear_on_submit=True):
            curr_pw = st.text_input("Current Password", type="password")
            new_pw = st.text_input("New Password", type="password")
            conf_pw = st.text_input("Confirm New Password", type="password")
            change_btn = st.form_submit_button("Update Password", use_container_width=True)

            if change_btn:
                if not verify_login(st.session_state["user"], curr_pw):
                    st.error("Current password is incorrect.")
                elif len(new_pw) < 6:
                    st.error("New password must be at least 6 characters.")
                elif new_pw != conf_pw:
                    st.error("New passwords do not match.")
                else:
                    update_user_password(st.session_state["user"], new_pw)
                    st.success("Password updated successfully!")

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
