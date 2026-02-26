import os
import re
import time
import datetime
import logging
from googleapiclient.discovery import build
from google.oauth2 import service_account
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

# Setup Logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# Configuration
SPREADSHEET_ID = '1yGcbp5xZxTenBjBHYGER1y1kBfHAEOGJC1e8mDEUkIo'
SHEET_NAME = 'Calendario 2025'
GMAIL_SEARCH_QUERY = 'subject:"Solicitud Presupuesto" (label:INBOX OR label:Web-Pendiente)'
PROCESSED_LABEL = 'Web-Procesado'

# Scopes
SCOPES = [
    'https://www.googleapis.com/auth/gmail.modify',
    'https://www.googleapis.com/auth/spreadsheets'
]

def get_google_services():
    """Authenticates and returns Gmail and Sheets services."""
    creds = None
    # Prioritize Service Account if available for Docker
    if os.path.exists('service_account.json'):
        creds = service_account.Credentials.from_service_account_file(
            'service_account.json', scopes=SCOPES)
    elif os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)
    
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists('credentials.json'):
                logging.error("Missing credentials.json for initial authentication.")
                return None, None
            flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
            creds = flow.run_local_server(port=0)
        with open('token.json', 'w') as token:
            token.write(creds.to_json())

    gmail = build('gmail', 'v1', credentials=creds)
    sheets = build('sheets', 'v4', credentials=creds)
    return gmail, sheets

def parse_email_body(body):
    """Extracts data from the email body using regex."""
    data = {'fecha': None, 'contacto': None, 'telefono': None, 'email': None, 'direccion': None, 'detalles': None}
    patterns = {
        'fecha': r'Fecha:\s*(\d{4}-\d{2}-\d{2})',
        'contacto': r'Contacto:\s*(.*)',
        'telefono': r'Teléfono:\s*(.*)',
        'email': r'Email:\s*(.*)',
        'direccion': r'Dirección:\s*(.*)',
        'detalles': r'Detalles:\s*(.*)'
    }
    for key, pattern in patterns.items():
        match = re.search(pattern, body, re.IGNORECASE)
        if match:
            data[key] = match.group(1).strip()
    return data

def insert_row_chronologically(sheets_service, data):
    """Inserts a row into Google Sheets maintaining date order (Col B)."""
    # 1. Get all dates from Column B
    result = sheets_service.spreadsheets().values().get(
        spreadsheetId=SPREADSHEET_ID, range=f"'{SHEET_NAME}'!B:B").execute()
    values = result.get('values', [])
    
    new_date = data['fecha']
    if not new_date:
        logging.warning("No date found in email, skipping chronological insertion.")
        return

    # 2. Find the correct row index (1-indexed for Sheets, but we need 0-indexed for insertion)
    # Skip header (usually row 1)
    insert_at_row = len(values) + 1 # Default to end
    for i, row in enumerate(values):
        if i == 0: continue # Header
        if not row: continue
        try:
            current_date = row[0]
            if new_date < current_date:
                insert_at_row = i + 1
                break
        except Exception:
            continue

    # 3. Insert an empty row
    sheets_service.spreadsheets().batchUpdate(spreadsheetId=SPREADSHEET_ID, body={
        "requests": [{
            "insertDimension": {
                "range": {
                    "sheetId": 0, # Assuming first sheet, should ideally fetch sheetId for SHEET_NAME
                    "dimension": "ROWS",
                    "startIndex": insert_at_row - 1,
                    "endIndex": insert_at_row
                },
                "inheritFromBefore": True
            }
        }]
    }).execute()

    # 4. Fill data
    # Mapping: A:FALSE, B:Fecha, E:Detalles, F:Contacto, G:Teléfono, H:Dirección, N:Web
    row_data = [
        "FALSE", # A
        data['fecha'], # B
        "", # C
        "", # D (Animadores)
        data['detalles'], # E
        data['contacto'], # F
        data['telefono'], # G
        data['direccion'], # H
        "", "", "", "", "", # I, J, K, L, M
        "Web" # N
    ]
    
    sheets_service.spreadsheets().values().update(
        spreadsheetId=SPREADSHEET_ID,
        range=f"'{SHEET_NAME}'!A{insert_at_row}",
        valueInputOption="RAW",
        body={"values": [row_data]}
    ).execute()
    logging.info(f"Inserted row at {insert_at_row} for date {new_date}")

def process_emails():
    gmail, sheets = get_google_services()
    if not gmail or not sheets: return

    # List messages
    results = gmail.users().messages().list(userId='me', q=GMAIL_SEARCH_QUERY).execute()
    messages = results.get('messages', [])

    if not messages:
        logging.info("No new emails found.")
        return

    # Get Label ID for Move
    labels = gmail.users().labels().list(userId='me').execute().get('labels', [])
    label_id = next((l['id'] for l in labels if l['name'] == PROCESSED_LABEL), None)
    
    if not label_id:
        logging.error(f"Label {PROCESSED_LABEL} not found. Please create it in Gmail.")
        return

    for msg in messages:
        m = gmail.users().messages().get(userId='me', id=msg['id'], format='full').execute()
        body = ""
        if 'parts' in m['payload']:
            for part in m['payload']['parts']:
                if part['mimeType'] == 'text/plain':
                    import base64
                    body = base64.urlsafe_b64decode(part['body']['data']).decode('utf-8')
        
        data = parse_email_body(body)
        if data['fecha']:
            insert_row_chronologically(sheets, data)
            # Move to Processed
            gmail.users().messages().modify(userId='me', id=msg['id'], body={
                'removeLabelIds': ['INBOX', 'UNREAD'],
                'addLabelIds': [label_id]
            }).execute()
            logging.info(f"Processed email {msg['id']} and moved to {PROCESSED_LABEL}")

def main():
    while True:
        try:
            logging.info("Checking for new emails...")
            process_emails()
        except Exception as e:
            logging.error(f"Error in main loop: {e}")
        
        logging.info("Waiting 15 minutes...")
        time.sleep(15 * 60)

if __name__ == "__main__":
    main()
