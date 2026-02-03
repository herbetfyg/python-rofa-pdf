# ROFA Furniture PDF Parser

This parser converts the Dutch ROFA 2025 furniture price list PDF into a 
structured semicolon-separated CSV file.

## Features
- Automatically extracts:
  - Categories (from TOC)
  - Product type headers
  - Table contents (Camelot + pdfplumber)
  - Dimensions (also parsed into length/width/height/thickness)
  - Prices for fabric groups, panels, extras, accessories, screen fabrics
- Handles both text-based and image-based table regions
- Reusable for future editions of the PDF

## Installation

pip install pdfplumber pandas
pip install "camelot-py[cv]"
pip install fuzzywuzzy python-Levenshtein

Windows users must install Ghostscript for Camelot.

## Usage

python parse_rofa_pdf.py "Prijslijst-ROFA-2025-versie-07-november-2025.pdf"

Output:
    rofa_products.csv   (semicolon-separated)

## Output Columns

String:
- article_nr
- category
- type
- description
- dimensions
- shape

Integer:
- num_column_legs
- num_mounting_points

Float:
- thickness_mm
- length_mm
- width_mm
- height_mm
- weight_gr
- price_accessory
- price_panel
- price_extra
- price_untreated_wood
- price_fabric_group_1
- price_fabric_group_2
- price_fabric_group_3
- price_fabric_group_4
- price_fabric_group_5
- price_fabric_group_6
- price_screen_fabrics_1
- price_screen_fabrics_2

## Notes
- Missing values = 0
- Missing strings = ""
- All tables and non-table text near products are parsed
