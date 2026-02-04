import imaplib
import email
import re
import time
import json
from datetime import datetime, timezone

FORMS_RE = re.compile(r"https://forms\.office\.com/Pages/ResponsePage\.aspx\?[^ \n\r\t<>\"]+", re.I)

with open("emailScrapeLoginCreds.json", "r") as f:
    config = json.load(f)

IMAP_HOST = config['HOST']
IMAP_USER = config['USER']
IMAP_PASS = config['PASSWORD']

CHECK_EVERY_SECONDS = 60

def extract_forms_link(raw_msg: bytes) -> str | None:
    msg = email.message_from_bytes(raw_msg)
    parts = []

    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype in ("text/plain", "text/html"):
                payload = part.get_payload(decode=True) or b""
                parts.append(payload.decode(errors="ignore"))
    else:
        payload = msg.get_payload(decode=True) or b""
        parts.append(payload.decode(errors="ignore"))

    body = "\n".join(parts)
    m = FORMS_RE.search(body)
    return m.group(0) if m else None

def main():
    while True:
        try:
            mail = imaplib.IMAP4_SSL(IMAP_HOST)
            mail.login(IMAP_USER, IMAP_PASS)
            mail.select("INBOX")

            # Search recent emails (tweak subject filter to match your campaign)
            # Example: subject contains "Winter Lunch"
            status, data = mail.search(None, '(UNSEEN SUBJECT "Winter Lunch")')
            if status != "OK":
                mail.logout()
                time.sleep(CHECK_EVERY_SECONDS)
                continue

            ids = data[0].split()
            if not ids:
                mail.logout()
                time.sleep(CHECK_EVERY_SECONDS)
                continue

            # Process newest first
            for msg_id in reversed(ids[-5:]):
                status, msg_data = mail.fetch(msg_id, "(RFC822)")
                if status != "OK":
                    continue

                raw = msg_data[0][1]
                link = extract_forms_link(raw)
                if link:
                    now = datetime.now(timezone.utc).isoformat()
                    print(f"[{now}] Found link: {link}")

                    # TODO: send notification (telegram/discord/email) here
                    # For safety, we stop at extraction.
                    mail.logout()
                    return

            mail.logout()

        except Exception as e:
            now = datetime.now(timezone.utc).isoformat()
            print(f"[{now}] error: {e}")

        time.sleep(CHECK_EVERY_SECONDS)

if __name__ == "__main__":
    main()
