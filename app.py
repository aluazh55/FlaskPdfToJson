
import re
import PyPDF2
from io import BytesIO
from PyPDF2 import PdfReader
from flask import Flask, request, jsonify, render_template, send_from_directory
from typing import List, Dict, Optional
app = Flask(__name__)




def parse_kaspi_statement(text):
    """Parse Kaspi Bank statement from text (not PDF)"""

    # Удаляем footer в глобальном тексте
    footer_patterns = [
        r"JSC «Kaspi Bank»",
        r"BIC\s+CASPKZKA",
        r"www\.kaspi\.kz"
    ]
    for p in footer_patterns:
        text = re.sub(p, "", text, flags=re.IGNORECASE)

    lines = text.split('\n')
    transactions = []
    in_transaction_section = False

    # Pattern to match transaction lines
    transaction_pattern = r'^(\d{2}\.\d{2}\.\d{2})\s+([\+\-]\s*[\d\s,]+,\d{2})\s*₸\s+(\w+)\s+(.+)$'

    for line in lines:
        line = line.strip()

        # Start processing after we find the header
        if 'Date Amount Transaction Details' in line or 'Date Amount Transaction' in line:
            in_transaction_section = True
            continue

        # Skip empty lines and blocked info
        if not line or 'blocked' in line.lower():
            continue

        if in_transaction_section:
            # Разбиваем строку на возможные несколько транзакций
            possible_transactions = re.split(r'(?=\d{2}\.\d{2}\.\d{2}\s[+-])', line)
            for transaction_line in possible_transactions:
                match = re.match(transaction_pattern, transaction_line.strip())
                if match:
                    date = match.group(1)
                    amount = match.group(2).replace(" ", "")
                    transaction_type = match.group(3)
                    details = match.group(4).strip()

                    # Очистка details
                    details = re.sub(r"[,.]\s*[,.]", "", details)
                    details = re.sub(r"\s+", " ", details)
                    details = re.sub(r",\s*$", "", details)
                    details = details.replace(" ,", ",").replace(", ", ", ")
                    details = details.strip()

                    transactions.append({
                        "date": date,
                        "amount": amount,
                        "transaction": transaction_type,
                        "details": details
                    })

    return transactions




def parse_halyk_statement(text: str):
    lines = text.split('\n')
    transactions = []
    in_transaction_section = False
    i = 0

    while i < len(lines):
        raw_line = lines[i]
        line = raw_line.strip()
        i += 1

        if not line:
            continue

        # --- 1. Старт транзакций после строки Total: ---
        if line.startswith('Total:') or re.search(r'\bTotal\s*:', line, re.I):
            in_transaction_section = True
            continue

        if not in_transaction_section:
            continue

        # --- 2. Пропускаем любые заголовки таблицы (даже многострочные) ---
        lower = line.lower()
        if any(kw in lower for kw in [
            'date of transaction', 'date of processing', 'transaction description',
            'transaction amount', 'transaction currency', 'credit in', 'debit in',
            'fee', 'card number', 'account number'
        ]):
            # Пропускаем все следующие строки, пока не встретим строку с двумя датами
            while i < len(lines):
                current_line = lines[i].strip()
                lower_line = current_line.lower()

                # Если строка начинается с даты вида 15.11.2025 — это начало настоящей транзакции
                if re.match(r'^\d{2}\.\d{2}\.\d{4}', current_line):
                    break  # ОСТАНАВЛИВАЕМСЯ! Дальше уже идёт нужная нам транзакция

                # Если это мусор (заголовок таблицы, штамп, Total и т.п.) — просто пропускаем
                if any(kw in lower_line for kw in [
                    'date of transaction', 'date of processing', 'transaction description',
                    'transaction amount', 'transaction currency', 'credit in', 'debit in',
                    'fee', 'card number', 'account number', 'total', 'итого',
                    'stamp of the bank', 'statement is valid', 'page'
                ]):
                    i += 1
                    continue

                # Любая другая строка (пустая или непонятная) — тоже пропускаем
                i += 1

            # После выхода из цикла: i указывает точно на первую строку с датой (или на конец файла)

        # --- 3. Ищем строку, которая начинается с двух дат DD.MM.YYYY ---
        date_match = re.match(r'^(\d{2}\.\d{2}\.\d{4})\s+(\d{2}\.\d{2}\.\d{4})\s+(.+)', raw_line)
        if not date_match:
            # Иногда даты могут быть не с самого начала строки (OCR сдвиг)
            date_match = re.search(r'\b(\d{2}\.\d{2}\.\d{4})\s+(\d{2}\.\d{2}\.\d{4})\s+(.+)', raw_line)

        if not date_match:
            continue

        date_tran = date_match.group(1)
        date_proc = date_match.group(2)
        description_start = date_match.group(3)

        # Собираем описание + сумму с следующих строк
        full_text = description_start
        j = i
        while j < len(lines):
            next_raw = lines[j]
            next_line = next_raw.strip()

            # Остановка: новая транзакция или новый заголовок
            if re.match(r'^\d{2}\.\d{2}\.\d{4}\s+\d{2}\.\d{2}\.\d{4}', next_raw):
                break
            if any(kw in next_line.lower() for kw in ['date of transaction', 'total:', 'stamp of the bank']):
                break
            if next_line:
                full_text += " " + next_line
            j += 1

        # --- 4. Ищем сумму и валюту ---
        amount_match = re.search(r'(-?\d{1,3}(?:\s\d{3})*(?:,\d{2})?)\s+(KZT|USD|EUR)', full_text)
        if not amount_match:
            # Иногда сумма может быть в формате -984,00 без пробелов
            amount_match = re.search(r'(-?\d{1,3}(?:\d{3})*(?:,\d{2})?)\s+(KZT|USD|EUR)', full_text.replace(' ', ''))

        if amount_match:
            amount = amount_match.group(1).replace(' ', '').strip()
            currency = amount_match.group(2)

            desc_end = full_text[:amount_match.start()].strip()
            description = re.sub(r'\s+', ' ', desc_end).strip()

            transactions.append({
                "date_of_transaction": date_tran,
                "date_of_processing": date_proc,
                "transaction_description": description,
                "transaction_amount": amount,
                "transaction_currency": currency
            })

        i = j  # переходим к следующей потенциальной транзакции

    return transactions
def detect_bank_type(text):
    """Detect which bank statement format"""
    if 'Kaspi Bank' in text or 'Kaspi Gold' in text:
        return 'kaspi'
    elif 'Halyk' in text or 'HSBKKZKX' in text:
        return 'halyk'
    return 'unknown'


def parse_pdf(pdf_file):
    """Main function to parse PDF and route to appropriate parser"""

    # Read PDF content
    pdf_reader = PyPDF2.PdfReader(pdf_file)
    text = ""
    for page in pdf_reader.pages:
        text += page.extract_text()

    # Detect bank type
    bank_type = detect_bank_type(text)

    if bank_type == 'kaspi':
        transactions = parse_kaspi_statement(text)
    elif bank_type == 'halyk':
        transactions = parse_halyk_statement(text)
    else:
        raise ValueError("Unknown bank statement format")

    return {
        "bank": bank_type,
        "transactions": transactions
    }


@app.route('/parse-pdf', methods=['POST'])
def parse_pdf_endpoint():
    """Endpoint to upload and parse PDF file"""

    if 'file' not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files['file']

    if file.filename == '':
        return jsonify({"error": "No file selected"}), 400

    if not file.filename.endswith('.pdf'):
        return jsonify({"error": "File must be a PDF"}), 400

    try:
        # Parse the PDF
        pdf_file = BytesIO(file.read())
        result = parse_pdf(pdf_file)

        return jsonify({
            "success": True,
            "bank": result["bank"],
            "total_transactions": len(result["transactions"]),
            "transactions": result["transactions"]
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


# @app.route('/parse-pdf-from-path', methods=['POST'])
# @app.route('/parse-pdf-from-path', methods=['POST'])
# def parse_pdf_from_path():
#     """Endpoint to parse PDF from file path"""
#
#     data = request.get_json()
#
#     if not data or 'file_path' not in data:
#         return jsonify({"error": "file_path required in JSON body"}), 400
#
#     try:
#         with open(data['file_path'], 'rb') as file:
#             result = parse_pdf(file)
#
#         return jsonify({
#             "success": True,
#             "bank": result["bank"],
#             "total_transactions": len(result["transactions"]),
#             "transactions": result["transactions"]
#         })
#
#     except FileNotFoundError:
#         return jsonify({"error": "File not found"}), 404
#     except Exception as e:
#         return jsonify({"error": str(e)}), 500

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/home', methods=['GET'])
def home():
    """Home endpoint with usage instructions"""
    return jsonify({
        "message": "Multi-Bank PDF Parser API",
        "supported_banks": ["Kaspi Bank", "Halyk Bank"],
        "endpoints": {
            "/parse-pdf": {
                "method": "POST",
                "description": "Upload PDF file to parse",
                "content_type": "multipart/form-data",
                "field_name": "file"
            },
            "/parse-pdf-from-path": {
                "method": "POST",
                "description": "Parse PDF from file path",
                "content_type": "application/json",
                "body": {"file_path": "/path/to/file.pdf"}
            }
        }
    })


if __name__ == '__main__':
    app.run(debug=True, port=5000)