from flask import Flask, request, jsonify
import re
import PyPDF2
from io import BytesIO
from PyPDF2 import PdfReader

app = Flask(__name__)



def parse_kaspi_statement(pdf_path):
    # 1. Считываем весь PDF полностью
    reader = PdfReader(pdf_path)
    full_text = ""
    for page in reader.pages:
        full_text += page.extract_text() + "\n"

    # 2. Удаляем footer в глобальном тексте
    footer_patterns = [
        r"JSC «Kaspi Bank»",
        r"BIC\s+CASPKZKA",
        r"www\.kaspi\.kz"
    ]
    for p in footer_patterns:
        full_text = re.sub(p, "", full_text, flags=re.IGNORECASE)

    # 3. Общая регулярка для поиска всех транзакций сразу
    # Каждая транзакция начинается с DD.MM.YY
    transaction_regex = re.compile(
        r"(\d{2}\.\d{2}\.\d{2})"             # дата
        r"\s+([+-]\s*\d[\d\s]*,\d{2})"       # сумма
        r"\s+₸?\s*(Purchases|Replenishment|Transfer|Payment)"  # тип
        r"\s+([^\d]{1}.*?)(?=\d{2}\.\d{2}\.\d{2}|$)",           # детали до следующей даты
        flags=re.DOTALL
    )

    transactions = []

    for match in transaction_regex.finditer(full_text):
        date = match.group(1)
        amount = match.group(2).replace(" ", "")
        transaction_type = match.group(3)
        details = match.group(4).strip()

        # --- очистка details ---
        details = re.sub(r"[,.]\s*[,.]", "", details)
        details = re.sub(r"\s+", " ", details)
        # Удаляем финальную запятую
        details = re.sub(r",\s*$", "", details)
        details = details.replace(" ,", ",").replace(", ", ", ")
        details = details.strip()
        # -----------------------


        transactions.append({
            "date": date,
            "amount": amount,
            "transaction": transaction_type,
            "details": details
        })

    return transactions


@app.route('/parse-pdf', methods=['POST'])
def parse_pdf():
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
        transactions = parse_kaspi_statement(pdf_file)

        return jsonify({
            "success": True,
            "total_transactions": len(transactions),
            "transactions": transactions
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/parse-pdf-from-path', methods=['POST'])
def parse_pdf_from_path():
    """Endpoint to parse PDF from file path"""

    data = request.get_json()

    if not data or 'file_path' not in data:
        return jsonify({"error": "file_path required in JSON body"}), 400

    try:
        with open(data['file_path'], 'rb') as file:
            transactions = parse_kaspi_statement(file)

        return jsonify({
            "success": True,
            "total_transactions": len(transactions),
            "transactions": transactions
        })

    except FileNotFoundError:
        return jsonify({"error": "File not found"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/', methods=['GET'])
def home():
    """Home endpoint with usage instructions"""
    return jsonify({
        "message": "Kaspi Bank PDF Parser API",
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