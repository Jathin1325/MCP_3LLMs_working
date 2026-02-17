import asyncio
import os
import base64
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from google import genai
from google.genai import types
from openai import OpenAI

KEY_GEMINI_LITE = "---"
KEY_GEMINI_FLASH = "---"
KEY_LLAMA = "---"

client_lite = genai.Client(api_key=KEY_GEMINI_LITE)
client_flash = genai.Client(api_key=KEY_GEMINI_FLASH)
client_llama = OpenAI(api_key=KEY_LLAMA, base_url="https://api.groq.com/openai/v1")

ID_MODEL = "gemini-2.5-flash-lite"
EXTRACT_MODEL = "gemini-2.5-flash-lite"
AUDIT_MODEL = "llama-3.3-70b-versatile"

PDF_PATH = r"C:\Users\Jathin\Downloads\ilovepdf_merged (2)_organized (1).pdf"
server_params = StdioServerParameters(command="python", args=["mcp_server.py"])

async def run_pipeline():
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            print("[*] Stage 0: Fetching PDF structure...")
            raw_data = await session.call_tool("extract_pdf_text", {"path": PDF_PATH})
            full_pdf_text = raw_data.content[0].text

            print(f"[*] Stage 1: Identifying page with {ID_MODEL}...")
            p1_resp = client_lite.models.generate_content(
                model=ID_MODEL,
                contents=(
                    "You are an expert document analyzer. Identify the page number that contains "
                    "the MAIN INVOICE TABLE with columns like 'Item', 'Description', 'Rate', and 'Amount'. "
                    "Ignore Bill of Lading pages or vehicle inspection reports. "
                    "Return ONLY the integer.\n\n"
                    f"TEXT:\n{full_pdf_text}"
                )
            )
            target_page = "".join(filter(str.isdigit, p1_resp.text)) or "1"
            print(f"[*] Target Page: {target_page}")
            page_marker = f"--- PAGE {target_page} ---"
            try:
                target_text = full_pdf_text.split(page_marker)[1].split("--- PAGE")[0]
            except (IndexError, ValueError):
                target_text = "Header info not found"

            print(f"[*] Stage 2: Fetching page image...")
            img_data = await session.call_tool("get_page_image_base64",
                                               {"path": PDF_PATH, "page_num": int(target_page)})
            base64_image = img_data.content[0].text

            print(f"[*] Stage 2: Extracting from image using {EXTRACT_MODEL}...")
            response = client_flash.models.generate_content(
                model=EXTRACT_MODEL,
                contents=[
                    "Extract all line items from this invoice into a JSON list: "
                    "[{\"name\": \"...\", \"qty\": 1, \"rate\": 1.0}]",
                    types.Part.from_bytes(data=base64.b64decode(base64_image), mime_type="image/jpeg")
                ]
            )

            import json
            try:
                clean_json = response.text.replace("```json", "").replace("```", "").strip()
                line_items = json.loads(clean_json)
                print(f"[*] Calling price verification tool...")
                tool_result = await session.call_tool("check_service_prices", {"services": line_items})
                final_check = tool_result.content[0].text
            except Exception as e:
                final_check = f"Extraction failed: {str(e)}"

            print(f"[*] Stage 3: Generating Structured Report with {AUDIT_MODEL}...")

            structured_prompt = (
                "You are a professional financial controller. Create a final verified report based on the provided data.\n\n"
                "CRITICAL DEFINITIONS:\n"
                "1. CONFIDENCE SCORE (0-100%): This must ONLY reflect the extraction quality. \n"
                "   - High Score: Data matches the HEADER TEXT perfectly with no hallucinations.\n"
                "   - Low Score: If you had to guess values, if text was blurry/unreadable, or if 'DATA NOT FOUND' appears.\n"
                "   - IMPORTANT: A price 'MISMATCH' does NOT lower the confidence score if the extraction itself was accurate.\n\n"
                "2. FINAL STATUS (ACCEPTED/REJECTED):\n"
                "   - 'ACCEPTED': Every single line item is a 'MATCH' against the master pricing sheet.\n"
                "   - 'REJECTED': One or more items are 'MISMATCH' or 'NOT FOUND'.\n\n"
                "FORMATTING RULES:\n"
                "1. Header: Use the format 'STATUS - Confidence Score: XX%'.\n"
                "2. Metadata: Key-value pairs for Invoice #, Client Name, Date, and Total.\n"
                "3. Price Variance : <value or null>.\n"
                "4. Table: Description, Qty, Rate, and the Status from the source data.\n"
                "5. Summary: Provide 3 bullet points. The first MUST explain why the extraction confidence is high/low. The second MUST explain the price verification result with Price variance.\n\n"
                f"SOURCE DATA (Verification Results): {final_check}\n\n"
                f"HEADER TEXT (Original Extraction): {target_text[:1500]}"
            )

            llama_resp = client_llama.chat.completions.create(
                model=AUDIT_MODEL,
                messages=[{"role": "user", "content": structured_prompt}]
            )
            print("\n" + "=" * 50)
            print("             FINAL VERIFIED INVOICE REPORT")
            print("=" * 50)
            print(llama_resp.choices[0].message.content)

if __name__ == "__main__":
    asyncio.run(run_pipeline())