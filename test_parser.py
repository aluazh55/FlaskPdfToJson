import requests
import json

# Test the Flask API
BASE_URL = "http://localhost:5000"


def test_upload_pdf():
    """Test uploading a PDF file"""

    # Replace with your actual PDF file path
    pdf_path = "gold_statement.pdf"

    with open(pdf_path, 'rb') as f:
        files = {'file': f}
        response = requests.post(f"{BASE_URL}/parse-pdf", files=files)

    if response.status_code == 200:
        data = response.json()
        print("✅ Success!")
        print(f"Total transactions: {data['total_transactions']}")
        print("\nFirst 5 transactions:")
        print(json.dumps(data['transactions'][:5], indent=2, ensure_ascii=False))

        # Save to JSON file
        with open('transactions.json', 'w', encoding='utf-8') as json_file:
            json.dump(data['transactions'], json_file, indent=2, ensure_ascii=False)
        print("\n💾 Saved to transactions.json")
    else:
        print(f"❌ Error: {response.json()}")


def test_parse_from_path():
    """Test parsing from file path"""

    data = {"file_path": "gold_statement.pdf"}
    response = requests.post(
        f"{BASE_URL}/parse-pdf-from-path",
        json=data,
        headers={'Content-Type': 'application/json'}
    )

    if response.status_code == 200:
        result = response.json()
        print("✅ Success!")
        print(f"Total transactions: {result['total_transactions']}")
    else:
        print(f"❌ Error: {response.json()}")


if __name__ == "__main__":
    print("Testing PDF Upload...")
    test_upload_pdf()

    print("\n" + "=" * 50 + "\n")

    print("Testing Parse from Path...")
    test_parse_from_path()