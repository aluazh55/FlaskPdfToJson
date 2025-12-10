from flask import Flask, request, jsonify
import re
import PyPDF2
from io import BytesIO

app = Flask(__name__)


def parse_kaspi_statement(pdf_file):
    """Parse Kaspi Bank PDF statement and extract transactions"""

    # Read PDF content
    pdf_reader = PyPDF2.PdfReader(pdf_file)
    text = ""
    for page in pdf_reader.pages:
        text += page.extract_text()

    # Find the transactions section (starts after "Date Amount Transaction Details")
    lines = text.split('\n')

    transactions = []
    in_transaction_section = False

    # Pattern to match transaction lines
    # Format: DD.MM.YY +/- amount ₸ Transaction_Type Details
    transaction_pattern = r'^(\d{2}\.\d{2}\.\d{2})\s+([\+\-]\s*[\d\s,]+,\d{2})\s*₸\s+(\w+)\s+(.+)$'

    for line in lines:
        line = line.strip()

        # Start processing after we find the header
        if 'Date Amount Transaction Details' in line or 'Date Amount Transaction' in line:
            in_transaction_section = True
            continue

        # Skip empty lines and footer info
        if not line or line.startswith('JSC «Kaspi Bank»') or 'blocked' in line.lower():
            continue

        if in_transaction_section:
            # Try to match transaction pattern
            match = re.match(transaction_pattern, line)

            if match:
                date = match.group(1)
                amount = match.group(2).strip()
                transaction_type = match.group(3)
                details = match.group(4).strip()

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