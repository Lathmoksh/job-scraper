import re
import html
from bs4 import BeautifulSoup

def clean_html(html_str: str) -> str:
    """Convert HTML string to clean plain text. Returns the string as-is if it contains no HTML tags."""
    if not html_str:
        return ""
    try:
        unescaped = html.unescape(html_str)
        # Skip BeautifulSoup entirely for strings that have no HTML tags —
        # otherwise BS4 emits a MarkupResemblesLocatorWarning for short strings
        # that look like filenames or CSS selectors.
        if "<" not in unescaped:
            return unescaped.strip()

        soup = BeautifulSoup(unescaped, "html.parser")
        # Add newlines after block elements to preserve paragraph breaks
        for tag in soup.find_all(["p", "br", "li", "div", "h1", "h2", "h3", "h4", "h5", "h6"]):
            tag.append("\n")
        text = soup.get_text()
        text = re.sub(r'\n\s*\n', '\n\n', text)
        return text.strip()
    except Exception:
        return re.sub(r'<[^>]*>', '', html_str).strip()

def normalize_text(text: str) -> str:
    """Normalize text for consistent comparison/filtering (lowercased, stripped)."""
    if not text:
        return ""
    return " ".join(text.lower().split())

def extract_company_name_from_url(url: str) -> str:
    """Extract company name from career site URL."""
    try:
        from urllib.parse import urlparse
        parsed_url = urlparse(url)
        domain = parsed_url.netloc.lower()
        domain = domain.split(':')[0]
        if domain.startswith("www."):
            domain = domain[4:]
        parts = domain.split('.')
        if len(parts) >= 2:
            if parts[0] in ["careers", "jobs", "boards", "api", "apply"]:
                return parts[1].capitalize()
            return parts[0].capitalize()
        elif len(parts) == 1:
            return parts[0].capitalize()
    except Exception:
        pass
    return "Company"
