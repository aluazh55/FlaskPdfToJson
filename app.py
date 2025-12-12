import re
import hashlib
import PyPDF2
from io import BytesIO
from datetime import datetime, timedelta
from dateutil.relativedelta import relativedelta
from typing import List, Dict
from bson import ObjectId

from flask import Flask, request, jsonify, render_template, redirect, url_for, flash

from pymongo import MongoClient
import bcrypt

from flask_login import (
    LoginManager, UserMixin,
    login_user, login_required, logout_user, current_user
)

app = Flask(__name__)
app.secret_key = "very-secret-12345!!!"
# Инициализация Flask-Login
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'
login_manager.login_message = "Сначала войдите в аккаунт"
login_manager.login_message_category = "info"


class User(UserMixin):
    def __init__(self, user_doc):
        self.id = str(user_doc["_id"])  # важно: строковый ID
        self.username = user_doc["username"]


@login_manager.user_loader
def load_user(user_id):
    try:
        user_doc = users_col.find_one({"_id": ObjectId(user_id)})
        if user_doc:
            return User(user_doc)
    except:
        return None
    return None


# MongoDB Connection
try:
    client = MongoClient("mongodb://localhost:27017/", serverSelectionTimeoutMS=5000)
    # Test connection
    client.server_info()
    db = client["bank_statements"]
    statements_col = db["statements"]
    transactions_col = db["transactions"]
    users_col = db["users"]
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
    parts = []
    for t in transactions:
        date = t.get('date') or t.get('date_of_transaction')
        amount = t.get('amount') or t.get('transaction_amount')
        desc = (t.get('details') or t.get('transaction_description') or '')[:100]
        parts.append(f"{date}|{amount}|{desc}")
    key = "|".join(sorted(parts))
    return hashlib.sha256(key.encode('utf-8')).hexdigest()


def normalize_amount(amount_str: str) -> float:
    """Robust version that works for both Kaspi and Halyk formats"""
    if not amount_str:
        return 0.0
    # Remove spaces and plus sign
    s = amount_str.replace(" ", "").replace("+", "").strip()
    # If there is a comma AND a dot → dot is thousand separator
    if "," in s and "." in s:
        s = s.replace(".", "")  # remove thousands
    # Replace remaining comma with dot
    s = s.replace(",", ".")
    # Remove any non-numeric chars except - and .
    s = re.sub(r"[^\d\.\-]", "", s)
    return float(s)


def determine_halyk_type(amount: float, description: str) -> str:
    """Simple logic to add a 'type' field like Kaspi has"""
    desc_lower = description.lower()
    if amount > 0:
        return "Replenishment"
    if "перевод" in desc_lower or "transfer" in desc_lower or "p2p" in desc_lower:
        return "Transfers"
    if "оплата" in desc_lower or "payment" in desc_lower or "qr" in desc_lower:
        return "Payment"
    return "Expense"


def save_to_mongodb(bank: str, transactions: List[Dict]) -> Dict:
    # === Проверка подключения к БД ===
    if db is None:
        return {"error": "MongoDB not connected"}

    # === Проверка авторизации пользователя ===
    if current_user.is_anonymous:
        return {"error": "User not authenticated"}

    user_id = ObjectId(current_user.id)  # ← ID текущего пользователя

    # === Проверка дубликата (только среди своих выписок!) ===
    stmt_hash = generate_statement_hash(transactions)

    existing = statements_col.find_one({
        "hash": stmt_hash,
        "user_id": user_id  # ← только у этого пользователя
    })
    if existing:
        return {
            "already_exists": True,
            "statement_id": str(existing["_id"])
        }

    # === Сохраняем саму выписку ===
    statement_doc = {
        "user_id": user_id,  # ← привязываем к пользователю
        "bank": bank,
        "hash": stmt_hash,
        "upload_date": datetime.utcnow(),
        "total_transactions": len(transactions),
        "raw_transactions": transactions
    }
    result = statements_col.insert_one(statement_doc)
    statement_id = result.inserted_id

    # === Нормализуем и сохраняем каждую транзакцию ===
    norm_transactions = []

    for t in transactions:
        try:
            if bank == "kaspi":
                date_parts = t["date"].split('.')
                year = 2000 + int(date_parts[2])
                full_date = datetime(year, int(date_parts[1]), int(date_parts[0]))

                norm_transactions.append({
                    "user_id": user_id,  # ← обязательно!
                    "statement_id": statement_id,
                    "bank": "kaspi",
                    "date": full_date,
                    "amount": normalize_amount(t["amount"]),
                    "type": t["transaction"],
                    "description": t["details"],
                    "upload_date": datetime.utcnow()
                })

            elif bank == "halyk":
                trans_date = datetime.strptime(t["date_of_transaction"], "%d.%m.%Y")
                proc_date = datetime.strptime(t["date_of_processing"], "%d.%m.%Y")
                amount = normalize_amount(t["transaction_amount"])
                trans_type = determine_halyk_type(amount, t["transaction_description"])

                norm_transactions.append({
                    "user_id": user_id,  # ← обязательно!
                    "statement_id": statement_id,
                    "bank": "halyk",
                    "date": trans_date,
                    "date_processing": proc_date,
                    "amount": amount,
                    "currency": t.get("transaction_currency", "KZT"),
                    "type": trans_type,
                    "description": t["transaction_description"],
                    "upload_date": datetime.utcnow()
                })
        except Exception as e:
            print(f"Ошибка при обработке транзакции: {t} → {e}")
            continue

    # === Сохраняем все транзакции одним запросом ===
    if norm_transactions:
        transactions_col.insert_many(norm_transactions)

    return {
        "already_exists": False,
        "statement_id": str(statement_id),
        "transactions_saved": len(norm_transactions),
        "message": "Выписка успешно сохранена"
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
def landing():
    if not current_user.is_anonymous:
        return redirect(url_for('dashboard'))

    return render_template('landing.html')


@app.route('/index')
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
        t["user_id"] = str(t["user_id"])  # Конвертируем ObjectId в строку
        if t.get("statement_id"):
            t["statement_id"] = str(t["statement_id"])
        t["date"] = t["date"].strftime("%d.%m.%Y")
        if "date_processing" in t:
            t["date_processing"] = t["date_processing"].strftime("%d.%m.%Y")

    return jsonify({
        "success": True,
        "total": len(transactions),
        "transactions": transactions
    })


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        data = request.form
        username = data['username'].strip()
        password = data['password']

        if users_col.find_one({"username": username}):
            return render_template('register.html', error="Это имя уже занято")

        # Хэшируем пароль
        hashed = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt())

        user_doc = {
            "username": username,
            "password_hash": hashed,
            "created_at": datetime.utcnow()
        }
        result = users_col.insert_one(user_doc)

        # Автовход после регистрации
        user = User(user_doc.copy())
        user.id = str(result.inserted_id)
        login_user(user)
        return redirect('/dashboard')

    return render_template('register.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password'].encode('utf-8')

        user_doc = users_col.find_one({"username": username})
        if user_doc and bcrypt.checkpw(password, user_doc["password_hash"]):
            user = User(user_doc)
            login_user(user)
            return redirect('/dashboard')
        else:
            return render_template('login.html', error="Неверное имя или пароль")

    return render_template('login.html')


@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect('/login')


# ============ CRUD ОПЕРАЦИИ ДЛЯ ТРАНЗАКЦИЙ ============

@app.route('/transaction/add', methods=['POST'])
@login_required
def add_transaction():
    """Добавить транзакцию вручную"""
    try:
        data = request.form

        # Парсим дату
        date_str = data.get('date')
        trans_date = datetime.strptime(date_str, '%Y-%m-%d')

        # Получаем данные
        amount = float(data.get('amount', 0))
        bank = data.get('bank', 'manual')
        trans_type = data.get('type', 'Expense')
        description = data.get('description', '').strip()

        # Создаём транзакцию
        transaction = {
            "user_id": ObjectId(current_user.id),
            "statement_id": None,  # Ручная транзакция без выписки
            "bank": bank,
            "date": trans_date,
            "amount": amount,
            "type": trans_type,
            "description": description,
            "upload_date": datetime.utcnow(),
            "is_manual": True  # Метка ручной транзакции
        }

        result = transactions_col.insert_one(transaction)
        print(f"✅ Транзакция добавлена: {result.inserted_id}")
        flash('Транзакция успешно добавлена', 'success')

    except Exception as e:
        print(f"❌ Ошибка при добавлении: {e}")
        flash(f'Ошибка при добавлении: {str(e)}', 'error')

    return redirect('/dashboard')


@app.route('/transaction/edit/<transaction_id>', methods=['POST'])
@login_required
def edit_transaction(transaction_id):
    """Редактировать транзакцию"""
    try:
        data = request.form

        # Проверяем права доступа
        transaction = transactions_col.find_one({
            "_id": ObjectId(transaction_id),
            "user_id": ObjectId(current_user.id)
        })

        if not transaction:
            flash('Транзакция не найдена', 'error')
            return redirect('/dashboard')

        # Обновляем данные
        date_str = data.get('date')
        trans_date = datetime.strptime(date_str, '%Y-%m-%d')

        update_data = {
            "date": trans_date,
            "amount": float(data.get('amount', 0)),
            "bank": data.get('bank', 'manual'),
            "type": data.get('type', 'Expense'),
            "description": data.get('description', '').strip()
        }

        transactions_col.update_one(
            {"_id": ObjectId(transaction_id)},
            {"$set": update_data}
        )

        flash('Транзакция успешно обновлена', 'success')

    except Exception as e:
        flash(f'Ошибка при редактировании: {str(e)}', 'error')

    return redirect('/dashboard')


@app.route('/transaction/delete/<transaction_id>', methods=['POST'])
@login_required
def delete_transaction(transaction_id):
    """Удалить транзакцию"""
    try:
        result = transactions_col.delete_one({
            "_id": ObjectId(transaction_id),
            "user_id": ObjectId(current_user.id)
        })

        if result.deleted_count > 0:
            flash('Транзакция успешно удалена', 'success')
        else:
            flash('Транзакция не найдена', 'error')

    except Exception as e:
        flash(f'Ошибка при удалении: {str(e)}', 'error')

    return redirect('/dashboard')


@app.route('/dashboard')
@login_required
def dashboard():
    if db is None:
        return "MongoDB not connected", 500

    # === Параметры ===
    bank_filter = request.args.get('bank')
    categories_param = request.args.get('categories')
    selected_categories = categories_param.split(',') if categories_param else []

    # От / До даты
    from_day = request.args.get('from_day')
    from_month = request.args.get('from_month')
    from_year = request.args.get('from_year')
    to_day = request.args.get('to_day')
    to_month = request.args.get('to_month')
    to_year = request.args.get('to_year')

    query = {"user_id": ObjectId(current_user.id)}

    # Отладка: сколько всего транзакций у пользователя
    total_user_transactions = transactions_col.count_documents({"user_id": ObjectId(current_user.id)})
    print(f"🔍 Всего транзакций пользователя {current_user.username}: {total_user_transactions}")

    if bank_filter:
        query['bank'] = bank_filter

    # Фильтр по категориям
    if selected_categories:
        query['type'] = {'$in': selected_categories}

    # === Диапазон дат ===
    date_filter = {}
    try:
        if from_year and from_month and from_day:
            start = datetime(int(from_year), int(from_month), int(from_day))
            date_filter['$gte'] = start
        elif from_year and from_month:
            start = datetime(int(from_year), int(from_month), 1)
            date_filter['$gte'] = start
        elif from_year:
            start = datetime(int(from_year), 1, 1)
            date_filter['$gte'] = start

        if to_year and to_month and to_day:
            end = datetime(int(to_year), int(to_month), int(to_day), 23, 59, 59)
            date_filter['$lte'] = end
        elif to_year and to_month:
            next_m = int(to_month) + 1 if int(to_month) < 12 else 1
            next_y = int(to_year) if int(to_month) < 12 else int(to_year) + 1
            end = datetime(next_y, next_m, 1) - timedelta(seconds=1)
            date_filter['$lte'] = end
        elif to_year:
            end = datetime(int(to_year) + 1, 1, 1) - timedelta(seconds=1)
            date_filter['$lte'] = end
        else:
            # Без верхней границы - показываем все до сегодня и будущие
            pass

        if date_filter:
            query['date'] = date_filter
    except Exception as e:
        print(f"Date error: {e}")

    # === Получаем транзакции ===
    print(f"🔍 Query: {query}")
    transactions = list(transactions_col.find(query)
                        .sort("date", -1)
                        .limit(1000))

    print(f"🔍 Найдено транзакций после фильтров: {len(transactions)}")

    # === Подсчёт ===
    total_earned = sum(t['amount'] for t in transactions if t['amount'] > 0)
    total_spent = abs(sum(t['amount'] for t in transactions if t['amount'] < 0))
    net_balance = total_earned - total_spent

    kaspi = [t for t in transactions if t.get('bank') == 'kaspi']
    halyk = [t for t in transactions if t.get('bank') == 'halyk']

    kaspi_earned = sum(t['amount'] for t in kaspi if t['amount'] > 0)
    kaspi_spent = abs(sum(t['amount'] for t in kaspi if t['amount'] < 0))
    halyk_earned = sum(t['amount'] for t in halyk if t['amount'] > 0)
    halyk_spent = abs(sum(t['amount'] for t in halyk if t['amount'] < 0))

    # Форматируем для отображения
    for t in transactions:
        t['_id'] = str(t['_id'])
        t['date_str'] = t['date'].strftime('%d.%m.%Y')
        t['date_input'] = t['date'].strftime('%Y-%m-%d')  # Для input type="date"
        if t.get('date_processing'):
            t['date_processing'] = t['date_processing'].strftime('%d.%m.%Y')

    # === Доступные категории ===
    categories = ['Transfers', 'Replenishment', 'Purchases', 'Expense', 'Payment']

    # Годы, месяцы, дни
    all_dates = [t['date'] for t in transactions_col.find({"user_id": ObjectId(current_user.id)}, {'date': 1})]
    years = sorted({d.year for d in all_dates}, reverse=True) if all_dates else [2025]
    months = list(range(1, 13))
    days = list(range(1, 32))

    return render_template('dashboard.html',
                           transactions=transactions,
                           total_earned=total_earned, total_spent=total_spent, net_balance=net_balance,
                           kaspi_earned=kaspi_earned, kaspi_spent=kaspi_spent,
                           halyk_earned=halyk_earned, halyk_spent=halyk_spent,
                           bank_filter=bank_filter,
                           selected_categories=selected_categories,
                           categories=categories,
                           from_day=from_day, from_month=from_month, from_year=from_year,
                           to_day=to_day, to_month=to_month, to_year=to_year,
                           years=years, months=months, days=days)


if __name__ == '__main__':
    app.run(debug=True, port=5000)