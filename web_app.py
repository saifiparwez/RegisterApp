import streamlit as st
import google.generativeai as genai
import pandas as pd
from PIL import Image
import sqlite3
import io
from datetime import datetime

st.set_page_config(page_title="Register to Excel Converter", page_icon="📋", layout="wide")

# --- Database Setup ---
DB_FILE = "register_data.db"


def init_db():
    conn = sqlite3.connect(DB_FILE)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS upload_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            uploaded_at TEXT,
            filename TEXT,
            rows_extracted INTEGER
        )
    """)
    conn.close()


def save_to_db(df, filename):
    conn = sqlite3.connect(DB_FILE)
    df_copy = df.copy()
    df_copy["upload_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    df_copy.to_sql("register_entries", conn, if_exists="append", index=False)
    conn.execute(
        "INSERT INTO upload_history (uploaded_at, filename, rows_extracted) VALUES (?, ?, ?)",
        (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), filename, len(df))
    )
    conn.commit()
    conn.close()


init_db()

# --- API Key Handling (Safe for Handover) ---
api_key = st.secrets.get("GEMINI_API_KEY", None) if "GEMINI_API_KEY" in st.secrets else None
with st.sidebar:
    st.header("Settings")
    if not api_key:
        api_key = st.text_input("Gemini API Key dalein", type="password")
        st.caption("API Key lene ke liye aistudio.google.com par jayein.")
    else:
        st.success("API Key connected (Secrets se)")

st.title("📋 Register Photo to Excel Converter")
st.write("Register ki saaf photo upload karein — AI usse Excel aur Database mein convert kar dega.")

tab1, tab2 = st.tabs(["Upload & Convert", "Saved Database History"])

with tab1:
    uploaded_file = st.file_uploader("Register ki photo chunein (JPG/PNG)", type=["jpg", "jpeg", "png"])

    if uploaded_file:
        image = Image.open(uploaded_file)
        st.image(image, caption="Uploaded Photo", use_container_width=True)

        if st.button("Excel mein Convert karein", type="primary"):
            if not api_key:
                st.error("Pehle sidebar mein apni Gemini API Key dalein.")
            else:
                with st.spinner("Photo se data nikala ja raha hai..."):
                    try:
                        genai.configure(api_key=api_key)
                        model = genai.GenerativeModel("gemini-3.5-flash")
                        prompt = (
                            "Extract the entire table from this handwritten/printed register photo "
                            "and return ONLY clean CSV format with proper column headers. "
                            "Do not include any extra text, explanation, or markdown backticks."
                        )
                        response = model.generate_content([prompt, image])
                        csv_text = response.text.strip().replace("```csv", "").replace("```", "").strip()

                        df = pd.read_csv(io.StringIO(csv_text))
                        st.success(f"Total {len(df)} rows extract ho gayi hain!")
                        st.dataframe(df, use_container_width=True)

                        # Save to SQLite Database
                        save_to_db(df, uploaded_file.name)
                        st.info("Data local database (register_data.db) mein save ho gaya hai.")

                        # Excel Download
                        output = io.BytesIO()
                        df.to_excel(output, index=False, engine="openpyxl")
                        st.download_button(
                            label="📥 Excel File Download karein",
                            data=output.getvalue(),
                            file_name=f"register_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx",
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                        )
                    except Exception as e:
                        st.error(f"Error aayi: {e}")

with tab2:
    st.subheader("Saved Records (SQLite Database)")
    conn = sqlite3.connect(DB_FILE)
    try:
        history_df = pd.read_sql("SELECT * FROM upload_history ORDER BY id DESC", conn)
        st.write("**Upload History:**")
        st.dataframe(history_df, use_container_width=True)

        entries_df = pd.read_sql("SELECT * FROM register_entries", conn)
        if not entries_df.empty:
            st.write("**Total Saved Entries:**")
            st.dataframe(entries_df, use_container_width=True)
            db_output = io.BytesIO()
            entries_df.to_excel(db_output, index=False, engine="openpyxl")
            st.download_button(
                label="📥 Pura Database Excel mein Download karein",
                data=db_output.getvalue(),
                file_name="all_register_records.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
    except Exception:
        st.info("Abhi tak koi record save nahi hua hai.")
    finally:
        conn.close()
