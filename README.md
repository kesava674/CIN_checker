# Filesure CIN & LLPIN Checker — Flask backend

## Project files
- `index.html` — responsive frontend
- `app.py` — Flask API and CIN/LLPIN validation logic
- `requirements.txt` — Python dependencies

## Run locally (Windows)
1. Install Python 3.10 or newer.
2. Open PowerShell in this folder.
3. Create and activate a virtual environment (optional but recommended):
   ```powershell
   py -m venv .venv
   .venv\Scripts\Activate.ps1
   ```
4. Install dependencies:
   ```powershell
   py -m pip install -r requirements.txt
   ```
5. Start the backend:
   ```powershell
   py app.py
   ```
6. Open http://127.0.0.1:5000 in your browser. Do not open `index.html` directly when using the API version.

## API
`POST /api/validate`

Request JSON:
```json
{
  "identifiers": [
    "L17110MH1973PLC019786",
    "AAA-1234",
    "INVALID123"
  ]
}
```

Response JSON includes `total`, `valid`, `invalid`, and a `results` array. Each result includes its normalized identifier, type, validity, extracted details and/or exact validation errors.

Limits: up to 500 identifiers per request and 100 KB request body.

The input page also accepts PDF, DOCX, and UTF-8 CSV files. Uploaded files are processed in memory to extract CIN/LLPIN values; PDF files containing only scanned images are not supported. Uploads are limited to 10 MB and 500 identifiers. After validation, use **Export Reports** in the menu bar to download the results as PDF or Word (.docx); the existing CSV export remains available.

## Important validation scope
This application validates identifier structure and decodes fields present in the identifier. It does **not** verify that a CIN/LLPIN exists in MCA records, is currently active, or has current listing status. NIC and ROC numbers are not checked against an official live database. LLPIN does not encode state, incorporation year or company type. Those facts require an authoritative registry lookup/API.

## Public deployment on Render
This Flask application needs a Python web service; GitHub Pages alone cannot run its backend. The repository includes a Render Blueprint in `render.yaml`.

1. Sign in to [Render](https://dashboard.render.com/).
2. Select **New → Blueprint** and connect `kesava674/CIN_checker`.
3. Review the `filesure-cin-checker` service and apply the Blueprint.
4. When the deployment finishes, open the public `onrender.com` URL shown in the service dashboard.

The Blueprint uses Render's free web-service plan. Free services spin down after 15 minutes without traffic, so the first request after a pause can take about a minute. For local development, run `py app.py` and open http://127.0.0.1:5000.
