import csv
import re
import os
import base64
from io import BytesIO
from pdf2image import convert_from_path
from openpyxl import load_workbook
from mcp.server.fastmcp import FastMCP
from pypdf import PdfReader

mcp = FastMCP("invoice-tools")
POPPLER_PATH = r"C:\Users\Jathin\Downloads\Release-25.11.0-0\poppler-25.11.0\Library\bin"

def normalize_name(text):
    """Standardizes service names for comparison by removing special chars and lowercase."""
    return re.sub(r"[^a-z0-9]", "", str(text).lower()).strip()

@mcp.tool()
def extract_pdf_text(path: str) -> str:
    """
    Extracts digital text from all pages of a PDF.
    Used by LLM 1 (Gemini 2.5 Flash Lite) to find the correct page index.
    """
    if not os.path.exists(path):
        return f"ERROR: File not found at {path}"

    try:
        reader = PdfReader(path)
        output = []
        for i, page in enumerate(reader.pages):
            text = page.extract_text() or "[NO DIGITAL TEXT - IMAGE ONLY PAGE]"
            output.append(f"--- PAGE {i + 1} ---\n{text}")
        return "\n".join(output)
    except Exception as e:
        return f"CRITICAL_FILE_ERROR: {str(e)}"

@mcp.tool()
def get_page_image_base64(path: str, page_num: int) -> str:
    """
    Converts a specific PDF page to a Base64 JPEG string.
    This enables 'Vision' extraction for LLM 2 (Gemini 2.5 Flash).
    """
    if not os.path.exists(path):
        return f"ERROR: File not found at {path}"

    try:
        images = convert_from_path(
            path,
            first_page=page_num,
            last_page=page_num,
            poppler_path=POPPLER_PATH
        )
        if not images:
            return "ERROR: Rendering failed."

        # Save to buffer as JPEG
        buffered = BytesIO()
        images[0].save(buffered, format="JPEG", quality=90)
        return base64.b64encode(buffered.getvalue()).decode("utf-8")
    except Exception as e:
        return f"ERROR_CONVERTING_IMAGE: {str(e)}"


from openpyxl import load_workbook


def load_prices_xlsx():
    """
    Loads the master partner price sheet from an Excel (.xlsx) file.
    Designed for the 'Partner Service Pricing Sheet' structure.
    """
    excel_path = "Partner Service Pricing Sheet.xlsx"
    if not os.path.exists(excel_path):
        print(f"Warning: {excel_path} not found.")
        return {}

    # Load the workbook and select the active sheet
    wb = load_workbook(excel_path, data_only=True)
    sheet = wb.active
    prices = {}

    # Iterate starting from row 2 to skip headers
    for row in sheet.iter_rows(min_row=2):
        # Column B (index 1) = Service Item
        # Column C (index 2) = Sub-Service Description
        # Column D (index 3) = Fixed Partner Rate

        service_name = row[1].value
        description = row[2].value
        price_value = row[3].value

        # Logic: If 'Service Item' is blank, use 'Sub-Service Description' as the key
        key = service_name if service_name else description

        if key and price_value:
            # Clean currency symbols ($), commas, and suffixes like '/ day' or '/ mo'
            clean_price = re.sub(r"[^\d.]", "", str(price_value))
            if clean_price:
                try:
                    prices[str(key).strip()] = float(clean_price)
                except ValueError:
                    continue
    return prices
@mcp.tool()
def check_service_prices(services: list) -> str:
    """
    Compares extracted data against the Excel price list.
    Input: list of dicts [{'name': str, 'qty': int, 'rate': float}]
    """
    price_map = load_prices_xlsx()
    results = []
    for s in services:
        name = s.get("name", "Unknown").strip()
        qty = s.get("qty", 1)
        invoice_rate = s.get("rate", 0.0)
        official_name = next(
            (k for k in price_map if normalize_name(k) == normalize_name(name)),
            None
        )
        if not official_name:
            results.append(f"[-] Service '{name}': NOT FOUND in Master Sheet.")
            continue
        official_rate = price_map[official_name]
        total_invoice = round(invoice_rate * qty, 2)
        total_expected = round(official_rate * qty, 2)
        difference = round(total_invoice - total_expected, 2)
        status = "MATCH" if abs(difference) < 0.01 else " MISMATCH"
        results.append(
            f"{status} | {name}\n"
            f"   Invoice: {qty} x ${invoice_rate} = ${total_invoice}\n"
            f"   Master:  {qty} x ${official_rate} = ${total_expected}\n"
            f"   Diff:    ${difference}"
        )

    return "\n".join(results)


if __name__ == "__main__":
    mcp.run()