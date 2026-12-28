# Register Photo to Excel Converter

Ye ek web-based tool hai jo register ki photo se data nikal kar Excel (.xlsx) aur SQLite database mein save karta hai.

## Setup (Local Computer par)

1. Python install karein.
2. Folder mein terminal/CMD khol kar ye command chalayein:
   `pip install -r requirements.txt`
3. App start karein:
   `streamlit run web_app.py`

## API Key Setup

- Google AI Studio (https://aistudio.google.com) se apni Gemini API Key banayein.
- App ke sidebar mein key dalein, ya Streamlit Cloud par **Settings -> Secrets** mein ye add karein:
  `GEMINI_API_KEY = "aapki_key_yahan"`
