"""
Turns raw external content (a URL, a PDF, a Word doc) into plain text that
can be handed to the AI coach for summarizing / task extraction.
"""
import io
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
import docx


def fetch_url_text(url, max_chars=6000):
    try:
        resp = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0 (JarvisBot)"})
        resp.raise_for_status()
    except Exception as e:
        return None, f"Couldn't fetch that link: {e}"

    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()

    title = soup.title.string.strip() if soup.title and soup.title.string else url
    text = " ".join(soup.get_text(separator=" ").split())
    return title, text[:max_chars]


def extract_pdf_text(file_bytes, max_chars=8000):
    try:
        reader = PdfReader(io.BytesIO(file_bytes))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        return text[:max_chars] if text.strip() else None
    except Exception:
        return None


def extract_docx_text(file_bytes, max_chars=8000):
    try:
        d = docx.Document(io.BytesIO(file_bytes))
        text = "\n".join(p.text for p in d.paragraphs)
        return text[:max_chars] if text.strip() else None
    except Exception:
        return None
