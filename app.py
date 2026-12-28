from datetime import date
from datetime import datetime
import csv
import io
import re
from zipfile import BadZipFile
from xml.sax.saxutils import escape
from flask import Flask, jsonify, request, send_file, send_from_directory
from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError, PdfReadError
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from lxml.etree import XMLSyntaxError
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

app = Flask(__name__, static_folder='.', static_url_path='')
app.config['MAX_CONTENT_LENGTH'] = 10 * 1024 * 1024

IDENTIFIER_PATTERN = re.compile(
    r'(?<![A-Z0-9])[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}(?![A-Z0-9])'
    r'|(?<![A-Z0-9])[A-Z]{3}-?\d{4}(?![A-Z0-9])',
    re.IGNORECASE
)

STATES = {
    'AN': 'Andaman and Nicobar Islands', 'AP': 'Andhra Pradesh', 'AR': 'Arunachal Pradesh',
    'AS': 'Assam', 'BR': 'Bihar', 'CH': 'Chandigarh', 'CG': 'Chhattisgarh',
    'DD': 'Dadra and Nagar Haveli and Daman and Diu', 'DL': 'Delhi', 'DN': 'Dadra and Nagar Haveli',
    'GA': 'Goa', 'GJ': 'Gujarat', 'HP': 'Himachal Pradesh', 'HR': 'Haryana',
    'JH': 'Jharkhand', 'JK': 'Jammu and Kashmir', 'KA': 'Karnataka', 'KL': 'Kerala',
    'LA': 'Ladakh', 'LD': 'Lakshadweep', 'MH': 'Maharashtra', 'ML': 'Meghalaya',
    'MN': 'Manipur', 'MP': 'Madhya Pradesh', 'MZ': 'Mizoram', 'NL': 'Nagaland',
    'OD': 'Odisha', 'OR': 'Odisha (legacy code)', 'PB': 'Punjab', 'PY': 'Puducherry',
    'RJ': 'Rajasthan', 'SK': 'Sikkim', 'TN': 'Tamil Nadu', 'TR': 'Tripura',
    'TS': 'Telangana', 'TG': 'Telangana (alternate code)', 'UK': 'Uttarakhand',
    'UP': 'Uttar Pradesh', 'WB': 'West Bengal'
}

COMPANY_TYPES = {
    'PLC': 'Public Limited Company', 'PTC': 'Private Limited Company',
    'OPC': 'One Person Company', 'GOI': 'Union Government Company',
    'SGC': 'State Government Company', 'FLC': 'Foreign Public Limited Company',
    'FTC': 'Foreign Private Limited Company', 'NPL': 'Section 8 / Non-profit Company',
    'GAP': 'Guarantee and Association – Public', 'GAT': 'Guarantee and Association – Private',
    'ULL': 'Unlimited Liability – Public', 'ULT': 'Unlimited Liability – Private',
    'SC': 'Subsidiary of a foreign company', 'NPU': 'Non-profit company (legacy code)'
}


def validate_identifier(raw: str) -> dict:
    original = str(raw).strip()
    value = original.upper()
    if not value:
        return {'input': original, 'normalized': value, 'kind': 'Unknown', 'ok': False,
                'errors': ['Input is empty.']}

    # LLPIN: three letters followed by a hyphen and four digits.
    if re.fullmatch(r'[A-Z]{3}-?\d{4}', value):
        normalized = value if '-' in value else value[:3] + '-' + value[3:]
        return {
            'input': original, 'normalized': normalized, 'kind': 'LLP', 'ok': True,
            'details': [
                ['Identifier type', 'Limited Liability Partnership'],
                ['Series', normalized[:3]], ['Sequence', normalized[4:]],
                ['Embedded state', 'Not encoded'], ['Incorporation year', 'Not encoded'],
                ['Company type', 'Not encoded']
            ],
            'note': 'LLPIN structure recognised. Registry existence and LLP details are not checked.'
        }

    if not re.fullmatch(r'[A-Z0-9]+', value):
        return {'input': original, 'normalized': value, 'kind': 'Unknown', 'ok': False,
                'errors': ['Contains unsupported characters. Use letters and digits; LLPIN may include one hyphen.']}

    errors = []
    if len(value) != 21:
        errors.append(f'Expected 21 characters for a CIN; received {len(value)}.')
    if len(value) >= 1 and value[0] not in ('L', 'U'):
        errors.append(f'First character must be L (listed) or U (unlisted); received “{value[0]}”.')
    if len(value) >= 6 and not re.fullmatch(r'\d{5}', value[1:6]):
        errors.append('Characters 2–6 must be a five-digit industry/NIC code.')
    if len(value) >= 8:
        state_code = value[6:8]
        if not re.fullmatch(r'[A-Z]{2}', state_code):
            errors.append('Characters 7–8 must be a two-letter state code.')
        elif state_code not in STATES:
            errors.append(f'Unrecognised state/UT code “{state_code}”.')
    if len(value) >= 12:
        year = value[8:12]
        if not re.fullmatch(r'\d{4}', year):
            errors.append('Characters 9–12 must be a four-digit incorporation year.')
        elif not (1850 <= int(year) <= date.today().year):
            errors.append(f'Incorporation year {year} is outside the supported range (1850–{date.today().year}).')
    if len(value) >= 15:
        type_code = value[12:15]
        if not re.fullmatch(r'[A-Z]{3}', type_code):
            errors.append('Characters 13–15 must be a three-letter company type code.')
        elif type_code not in COMPANY_TYPES:
            errors.append(f'Unrecognised company type code “{type_code}”.')
    if len(value) >= 21 and not re.fullmatch(r'\d{6}', value[15:21]):
        errors.append('Characters 16–21 must be a six-digit ROC registration number.')

    details = []
    if len(value) >= 21:
        details = [
            ['Listing status', 'Listed' if value[0] == 'L' else 'Unlisted'],
            ['Industry code', value[1:6]],
            ['State', STATES.get(value[6:8], f'Unknown ({value[6:8]})')],
            ['Incorporation year', value[8:12]],
            ['Company type', COMPANY_TYPES.get(value[12:15], f'Unknown ({value[12:15]})')],
            ['ROC registration no.', value[15:21]]
        ]

    return {
        'input': original, 'normalized': value, 'kind': 'Company (CIN)',
        'ok': len(errors) == 0, 'errors': errors, 'details': details,
        'note': ('Correct the highlighted format issue(s) and try again.' if errors else
                 'Structure recognised. NIC code and ROC number are not independently verified against MCA records.')
    }


def extract_identifiers(file_storage) -> list:
    filename = (file_storage.filename or '').lower()
    content = file_storage.read()
    if not content:
        raise ValueError('The selected file is empty.')

    if filename.endswith('.pdf'):
        try:
            pages = PdfReader(io.BytesIO(content)).pages
            text = '\n'.join(page.extract_text() or '' for page in pages)
        except (PdfReadError, FileNotDecryptedError, ValueError) as error:
            raise ValueError('Could not read this PDF. Make sure it is not damaged or password-protected.') from error
    elif filename.endswith('.docx'):
        try:
            document = Document(io.BytesIO(content))
            parts = [paragraph.text for paragraph in document.paragraphs]
            parts.extend(cell.text for table in document.tables for row in table.rows for cell in row.cells)
            text = '\n'.join(parts)
        except (BadZipFile, PackageNotFoundError, KeyError, XMLSyntaxError) as error:
            raise ValueError('Could not read this Word document. Please upload a valid .docx file.') from error
    elif filename.endswith('.csv'):
        try:
            rows = csv.reader(io.StringIO(content.decode('utf-8-sig')))
            text = '\n'.join(','.join(row) for row in rows)
        except (UnicodeDecodeError, csv.Error) as error:
            raise ValueError('Could not read this CSV. Save it as UTF-8 and try again.') from error
    else:
        raise ValueError('Unsupported file type. Upload a PDF, DOCX, or CSV file.')

    identifiers = [match.group(0) for match in IDENTIFIER_PATTERN.finditer(text)]
    if not identifiers:
        raise ValueError('No CIN or LLPIN identifiers were found in the file.')
    if len(identifiers) > 500:
        raise ValueError('The file contains more than 500 identifiers. Please split it into smaller files.')
    return identifiers


@app.get('/')
def home():
    return send_from_directory('.', 'index.html')


@app.post('/api/validate')
def validate_batch():
    if request.content_length and request.content_length > 100 * 1024:
        return jsonify({'error': 'Validation request is too large. Reduce the number or length of identifiers.'}), 413
    payload = request.get_json(silent=True) or {}
    identifiers = payload.get('identifiers')
    if not isinstance(identifiers, list):
        return jsonify({'error': "Expected JSON with an 'identifiers' array."}), 400
    if len(identifiers) == 0:
        return jsonify({'error': 'Provide at least one identifier.'}), 400
    if len(identifiers) > 500:
        return jsonify({'error': 'A maximum of 500 identifiers is allowed per request.'}), 413
    if any(not isinstance(item, (str, int, float)) for item in identifiers):
        return jsonify({'error': 'Every identifier must be text or a number.'}), 400

    results = [validate_identifier(str(item)) for item in identifiers]
    valid_count = sum(1 for item in results if item['ok'])
    return jsonify({
        'total': len(results), 'valid': valid_count,
        'invalid': len(results) - valid_count, 'results': results
    })


@app.post('/api/extract')
def extract_from_file():
    uploaded_file = request.files.get('file')
    if uploaded_file is None:
        return jsonify({'error': 'Choose a file to import.'}), 400
    try:
        identifiers = extract_identifiers(uploaded_file)
    except ValueError as error:
        return jsonify({'error': str(error)}), 400
    return jsonify({'identifiers': identifiers, 'total': len(identifiers)})


def build_pdf_report(results, generated_at):
    output = io.BytesIO()
    document = SimpleDocTemplate(
        output, pagesize=A4, rightMargin=18 * mm, leftMargin=18 * mm,
        topMargin=18 * mm, bottomMargin=18 * mm
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='ReportTitle', parent=styles['Title'], alignment=TA_CENTER, textColor=colors.HexColor('#142238')))
    styles.add(ParagraphStyle(name='SmallReport', parent=styles['BodyText'], fontSize=8, leading=11))
    story = [
        Paragraph('CIN &amp; LLPIN Validation Report', styles['ReportTitle']),
        Paragraph(f'Generated {escape(generated_at)} · {len(results)} records', styles['BodyText']),
        Spacer(1, 10)
    ]
    valid_count = sum(1 for result in results if result['ok'])
    story.append(Paragraph(f'Valid format: {valid_count} &nbsp; | &nbsp; Needs review: {len(results) - valid_count}', styles['Heading3']))

    for index, result in enumerate(results, start=1):
        story.append(Spacer(1, 8))
        story.append(Paragraph(f'{index}. {escape(result["normalized"])} — {"VALID FORMAT" if result["ok"] else "NEEDS REVIEW"}', styles['Heading3']))
        story.append(Paragraph(f'Input: {escape(result["input"])} &nbsp; | &nbsp; Type: {escape(result["kind"])}', styles['SmallReport']))
        details = result.get('details') or []
        if details:
            detail_rows = [[Paragraph(escape(str(key)), styles['SmallReport']), Paragraph(escape(str(value)), styles['SmallReport'])] for key, value in details]
            detail_table = Table(detail_rows, colWidths=[48 * mm, 115 * mm])
            detail_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#f1f4f8')),
                ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#e5eaf1')),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('LEFTPADDING', (0, 0), (-1, -1), 6),
                ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4)
            ]))
            story.extend([Spacer(1, 5), detail_table])
        messages = result.get('errors') or [result.get('note', '')]
        for message in messages:
            if message:
                story.append(Paragraph(escape(str(message)), styles['SmallReport']))

    document.build(story)
    output.seek(0)
    return output


def build_word_report(results, generated_at):
    document = Document()
    document.add_heading('CIN & LLPIN Validation Report', 0)
    document.add_paragraph(f'Generated {generated_at} · {len(results)} records')
    valid_count = sum(1 for result in results if result['ok'])
    document.add_paragraph(f'Valid format: {valid_count} | Needs review: {len(results) - valid_count}')

    for index, result in enumerate(results, start=1):
        status = 'VALID FORMAT' if result['ok'] else 'NEEDS REVIEW'
        document.add_heading(f'{index}. {result["normalized"]} — {status}', level=2)
        document.add_paragraph(f'Input: {result["input"]} | Type: {result["kind"]}')
        details = result.get('details') or []
        if details:
            table = document.add_table(rows=0, cols=2)
            table.style = 'Light Shading Accent 1'
            for key, value in details:
                cells = table.add_row().cells
                cells[0].text = str(key)
                cells[1].text = str(value)
        messages = result.get('errors') or [result.get('note', '')]
        for message in messages:
            if message:
                document.add_paragraph(str(message))

    output = io.BytesIO()
    document.save(output)
    output.seek(0)
    return output


@app.post('/api/export-report')
def export_report():
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({'error': 'Expected a JSON report request.'}), 400
    if request.content_length and request.content_length > 100 * 1024:
        return jsonify({'error': 'Report request is too large.'}), 413
    report_format = payload.get('format')
    identifiers = payload.get('identifiers')
    if report_format not in ('pdf', 'word'):
        return jsonify({'error': 'Choose PDF or Word format.'}), 400
    if not isinstance(identifiers, list) or not identifiers:
        return jsonify({'error': 'Validate at least one identifier before exporting a report.'}), 400
    if len(identifiers) > 500:
        return jsonify({'error': 'A maximum of 500 identifiers can be included in a report.'}), 413
    if any(not isinstance(item, str) for item in identifiers):
        return jsonify({'error': 'Every report identifier must be text.'}), 400

    results = [validate_identifier(item) for item in identifiers]
    generated_at = datetime.now().astimezone().strftime('%Y-%m-%d %H:%M %Z')
    if report_format == 'pdf':
        report = build_pdf_report(results, generated_at)
        return send_file(report, mimetype='application/pdf', as_attachment=True,
                         download_name='filesure-identifier-report.pdf')
    report = build_word_report(results, generated_at)
    return send_file(report, mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                     as_attachment=True, download_name='filesure-identifier-report.docx')


@app.errorhandler(413)
def request_too_large(_error):
    return jsonify({'error': 'Request is too large. The maximum upload size is 10 MB.'}), 413


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000, debug=True)
