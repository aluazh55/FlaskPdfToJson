import re
import hashlib
import PyPDF2
from io import BytesIO
from datetime import datetime
from flask import Flask, request, jsonify, render_template
from pymongo import MongoClient
from typing import List, Dict

app = Flask(__name__)

# MongoDB Connection
try:
    client = MongoClient("mongodb://localhost:27017/", serverSelectionTimeoutMS=5000)
    # Test connection
    client.server_info()
    db = client["bank_statements"]
    statements_col = db["statements"]
    transactions_col = db["transactions"]
    print("✅ Successfully connected to MongoDB")
    print(f"📂 Database: bank_statements")
    print(f"📄 Collections: statements, transactions")
except Exception as e:
    print(f"❌ MongoDB connection failed: {e}")
    print("⚠️  Make sure MongoDB is running on localhost:27017")
    db = None


def parse_kaspi_statement(text):
    """Parse Kaspi Bank statement from text"""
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
    transaction_pattern = r'^(\d{2}\.\d{2}\.\d{2})\s+([\+\-]\s*[\d\s,]+,\d{2})\s*₸\s+(\w+)\s+(.+)$'

    for line in lines:
        line = line.strip()

        if 'Date Amount Transaction Details' in line or 'Date Amount Transaction' in line:
            in_transaction_section = True
            continue

        if not line or 'blocked' in line.lower():
            continue

        if in_transaction_section:
            possible_transactions = re.split(r'(?=\d{2}\.\d{2}\.\d{2}\s[+-])', line)
            for transaction_line in possible_transactions:
                match = re.match(transaction_pattern, transaction_line.strip())
                if match:
                    date = match.group(1)
                    amount = match.group(2).replace(" ", "")
                    transaction_type = match.group(3)
                    details = match.group(4).strip()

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
    """Parse Halyk Bank statement from text"""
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

        if line.startswith('Total:') or re.search(r'\bTotal\s*:', line, re.I):
            in_transaction_section = True
            continue

        if not in_transaction_section:
            continue

        lower = line.lower()
        if any(kw in lower for kw in [
            'date of transaction', 'date of processing', 'transaction description',
            'transaction amount', 'transaction currency', 'credit in', 'debit in',
            'fee', 'card number', 'account number'
        ]):
            while i < len(lines):
                current_line = lines[i].strip()
                lower_line = current_line.lower()

                if re.match(r'^\d{2}\.\d{2}\.\d{4}', current_line):
                    break

                if any(kw in lower_line for kw in [
                    'date of transaction', 'date of processing', 'transaction description',
                    'transaction amount', 'transaction currency', 'credit in', 'debit in',
                    'fee', 'card number', 'account number', 'total', 'итого',
                    'stamp of the bank', 'statement is valid', 'page'
                ]):
                    i += 1
                    continue

                i += 1

        date_match = re.match(r'^(\d{2}\.\d{2}\.\d{4})\s+(\d{2}\.\d{2}\.\d{4})\s+(.+)', raw_line)
        if not date_match:
            date_match = re.search(r'\b(\d{2}\.\d{2}\.\d{4})\s+(\d{2}\.\d{2}\.\d{4})\s+(.+)', raw_line)

        if not date_match:
            continue

        date_tran = date_match.group(1)
        date_proc = date_match.group(2)
        description_start = date_match.group(3)

        full_text = description_start
        j = i
        while j < len(lines):
            next_raw = lines[j]
            next_line = next_raw.strip()

            if re.match(r'^\d{2}\.\d{2}\.\d{4}\s+\d{2}\.\d{2}\.\d{4}', next_raw):
                break
            if any(kw in next_line.lower() for kw in ['date of transaction', 'total:', 'stamp of the bank']):
                break
            if next_line:
                full_text += " " + next_line
            j += 1

        amount_match = re.search(r'(-?\d{1,3}(?:\s\d{3})*(?:,\d{2})?)\s+(KZT|USD|EUR)', full_text)
        if not amount_match:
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

        i = j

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
    pdf_reader = PyPDF2.PdfReader(pdf_file)
    text = ""
    for page in pdf_reader.pages:
        text += page.extract_text()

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


def normalize_amount(amount_str: str) -> float:
    """Convert amount string to float"""
    return float(amount_str.replace(" ", "").replace("+", "").replace(",", "."))


def generate_statement_hash(transactions: List[Dict]) -> str:
    """Generate unique hash for statement to prevent duplicates"""
    key = "".join(sorted([
        f"{t.get('date') or t.get('date_of_transaction')}{t.get('amount') or t.get('transaction_amount')}"
        for t in transactions
    ]))
    return hashlib.md5(key.encode()).hexdigest()


def save_to_mongodb(bank: str, transactions: List[Dict]) -> Dict:
    """Save parsed statement to MongoDB"""
    if db is None:
        return {"error": "MongoDB not connected"}

    stmt_hash = generate_statement_hash(transactions)

    # Check if statement already exists
    existing = statements_col.find_one({"hash": stmt_hash})
    if existing:
        return {
            "already_exists": True,
            "statement_id": str(existing["_id"])
        }

    # Create statement document
    statement_doc = {
        "bank": bank,
        "hash": stmt_hash,
        "upload_date": datetime.utcnow(),
        "total_transactions": len(transactions),
        "transactions": transactions
    }

    result = statements_col.insert_one(statement_doc)
    statement_id = result.inserted_id

    # Create normalized transaction documents
    norm_transactions = []
    for t in transactions:
        if bank == "kaspi":
            # Parse date from DD.MM.YY to full date
            date_parts = t["date"].split('.')
            year = int('20' + date_parts[2])  # Assume 20xx century
            full_date = datetime(year, int(date_parts[1]), int(date_parts[0]))

            norm_transactions.append({
                "statement_id": statement_id,
                "bank": "kaspi",
                "date": full_date,
                "amount": normalize_amount(t["amount"]),
                "type": t["transaction"],
                "description": t["details"],
                "upload_date": datetime.utcnow()
            })
        else:  # halyk
            norm_transactions.append({
                "statement_id": statement_id,
                "bank": "halyk",
                "date": datetime.strptime(t["date_of_transaction"], "%d.%m.%Y"),
                "date_processing": datetime.strptime(t["date_of_processing"], "%d.%m.%Y"),
                "amount": normalize_amount(t["transaction_amount"]),
                "currency": t["transaction_currency"],
                "description": t["transaction_description"],
                "upload_date": datetime.utcnow()
            })

    if norm_transactions:
        transactions_col.insert_many(norm_transactions)

    return {
        "already_exists": False,
        "statement_id": str(statement_id),
        "transactions_saved": len(norm_transactions)
    }


@app.route('/parse-pdf', methods=['POST'])
def parse_pdf_endpoint():
    """Endpoint to upload and parse PDF file"""
    if 'file' not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files['file']

    if file.filename == '':
        return jsonify({"error": "No file selected"}), 400

    if not file.filename.lower().endswith('.pdf'):
        return jsonify({"error": "File must be a PDF"}), 400

    try:
        # Parse the PDF
        pdf_file = BytesIO(file.read())
        result = parse_pdf(pdf_file)

        # Save to MongoDB if connected
        mongo_result = None
        if db is not None:
            mongo_result = save_to_mongodb(result["bank"], result["transactions"])

        response = {
            "success": True,
            "bank": result["bank"],
            "total_transactions": len(result["transactions"]),
            "transactions": result["transactions"]
        }

        if mongo_result:
            if mongo_result.get("already_exists"):
                response["message"] = "⚠️ This statement was already uploaded"
                response["already_exists"] = True
            else:
                response["message"] = "✅ Statement saved to MongoDB"
                response["statement_id"] = mongo_result["statement_id"]

        return jsonify(response)

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/home', methods=['GET'])
def home():
    """Home endpoint with usage instructions"""
    return jsonify({
        "message": "Multi-Bank PDF Parser API",
        "supported_banks": ["Kaspi Bank", "Halyk Bank"],
        "mongodb_status": "connected" if db else "disconnected",
        "endpoints": {
            "/parse-pdf": {
                "method": "POST",
                "description": "Upload PDF file to parse",
                "content_type": "multipart/form-data",
                "field_name": "file"
            },
            "/statements": {
                "method": "GET",
                "description": "Get all uploaded statements"
            }
        }
    })


@app.route('/statements', methods=['GET'])
def get_statements():
    """Get all uploaded statements from MongoDB"""
    if db is None:
        return jsonify({"error": "MongoDB not connected"}), 500

    statements = list(statements_col.find({}, {"transactions": 0})
                      .sort("upload_date", -1)
                      .limit(50))

    for s in statements:
        s["_id"] = str(s["_id"])
        s["upload_date"] = s["upload_date"].strftime("%d.%m.%Y %H:%M")

    return jsonify({
        "success": True,
        "total": len(statements),
        "statements": statements
    })


@app.route('/transactions', methods=['GET'])
def get_transactions():
    """Get all transactions from MongoDB"""
    if db is None:
        return jsonify({"error": "MongoDB not connected"}), 500

    # Get optional filters
    bank = request.args.get('bank')
    limit = int(request.args.get('limit', 100))

    query = {}
    if bank:
        query['bank'] = bank

    transactions = list(transactions_col.find(query)
                        .sort("date", -1)
                        .limit(limit))

    for t in transactions:
        t["_id"] = str(t["_id"])
        t["statement_id"] = str(t["statement_id"])
        t["date"] = t["date"].strftime("%d.%m.%Y")
        if "date_processing" in t:
            t["date_processing"] = t["date_processing"].strftime("%d.%m.%Y")

    return jsonify({
        "success": True,
        "total": len(transactions),
        "transactions": transactions
    })


if __name__ == '__main__':
    app.run(debug=True, port=5000)