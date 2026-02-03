#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ROFA Furniture PDF Parser with:
- .env configuration (INPUT/OUTPUT dirs & files, LOG_FILE, TESSERACT_CMD)
- Structured logging (console + file)
- Progress bar (tqdm)
- OCR fallback (pytesseract) for pages with no extractable text
- Auto-creation of output directory
- Basic validation + helpful error messages for env values
"""

import os
import re
import csv
import logging
import argparse
from pathlib import Path

import pdfplumber
import camelot
import pandas as pd
from dotenv import load_dotenv
from tqdm import tqdm
import pytesseract
from PIL import Image

# -------------------------------------------------------------------
# Load environment variables
# -------------------------------------------------------------------
load_dotenv()

ENV_INPUT_DIR = os.getenv("INPUT_DIR")
ENV_OUTPUT_DIR = os.getenv("OUTPUT_DIR")
ENV_INPUT_FILE = os.getenv("INPUT_FILE")
ENV_OUTPUT_FILE = os.getenv("OUTPUT_FILE")
ENV_LOG_FILE = os.getenv("LOG_FILE", "parser.log")
ENV_TESSERACT_CMD = os.getenv("TESSERACT_CMD", "").strip()

if ENV_TESSERACT_CMD:
    pytesseract.pytesseract.tesseract_cmd = ENV_TESSERACT_CMD


# -------------------------------------------------------------------
# Logging setup
# -------------------------------------------------------------------
def setup_logging(log_file: Path):
    log_file.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("rofa_parser")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()  # avoid duplicate handlers

    # File handler
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setLevel(logging.INFO)
    fh_formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    fh.setFormatter(fh_formatter)

    # Console handler
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch_formatter = logging.Formatter("[%(levelname)s] %(message)s")
    ch.setFormatter(ch_formatter)

    logger.addHandler(fh)
    logger.addHandler(ch)
    return logger


# -------------------------------------------------------------------
# Category detection from TOC pages
# -------------------------------------------------------------------
def extract_toc_categories(pdf_path: str, logger: logging.Logger):
    """
    Reads pages 2–5 of the PDF and returns a mapping:
        start_page_index -> category_name
    """
    categories = {}

    with pdfplumber.open(pdf_path) as doc:
        total_pages = len(doc.pages)
        max_toc_page = min(5, total_pages - 1)
        logger.info(f"Extracting TOC-based categories from pages 2–{max_toc_page + 1}")

        for i in range(1, max_toc_page + 1):
            page = doc.pages[i]
            txt = page.extract_text()
            if not txt:
                continue
            for line in txt.splitlines():
                m = re.match(r"(.+?)\s+pag\.\s+(\d+)", line.strip(), re.I)
                if m:
                    category = m.group(1).strip()
                    page_num = int(m.group(2))
                    categories[page_num] = category
                    logger.info(f"Found category '{category}' starting at page {page_num}")

    return categories


# -------------------------------------------------------------------
# Dimension Extraction
# -------------------------------------------------------------------
def parse_dimensions(dim_text: str):
    """
    Extract length, width, height, thickness from dimension-like text.
    Returns (length_mm, width_mm, height_mm, thickness_mm) as floats.
    Unknown values -> 0.
    """
    if not dim_text:
        return 0.0, 0.0, 0.0, 0.0

    # 740x1200x180
    m = re.search(r"(\d+)[xX](\d+)[xX](\d+)", dim_text)
    if m:
        return float(m.group(1)), float(m.group(2)), float(m.group(3)), 0.0

    # 74x74
    m2 = re.search(r"(\d+)[xX](\d+)", dim_text)
    if m2:
        return float(m2.group(1)), float(m2.group(2)), 0.0, 0.0

    # thickness (wanddikte / dikte)
    t = re.search(r"dikte[:\s]+(\d+)", dim_text, re.I)
    thickness = float(t.group(1)) if t else 0.0

    return 0.0, 0.0, 0.0, thickness


# -------------------------------------------------------------------
# Price Field Mapper
# -------------------------------------------------------------------
def get_price_field(key: str):
    key = key.lower()

    if "meerprijs" in key:
        return "price_extra"
    if "onbehandeld hout" in key:
        return "price_untreated_wood"
    if "stofgroep 1" in key:
        return "price_fabric_group_1"
    if "stofgroep 2" in key:
        return "price_fabric_group_2"
    if "stofgroep 3" in key:
        return "price_fabric_group_3"
    if "stofgroep 4" in key:
        return "price_fabric_group_4"
    if "stofgroep 5" in key:
        return "price_fabric_group_5"
    if "stofgroep 6" in key:
        return "price_fabric_group_6"
    if "screen fabrics 1" in key:
        return "price_screen_fabrics_1"
    if "screen fabrics 2" in key:
        return "price_screen_fabrics_2"
    if "accessoire" in key:
        return "price_accessory"
    if "paneel" in key:
        return "price_panel"

    # Sometimes columns are just "Stofgroep 1" etc.
    if key.strip() == "stofgroep 1":
        return "price_fabric_group_1"
    if key.strip() == "stofgroep 2":
        return "price_fabric_group_2"
    if key.strip() == "stofgroep 3":
        return "price_fabric_group_3"
    if key.strip() == "stofgroep 4":
        return "price_fabric_group_4"

    return None


# -------------------------------------------------------------------
# Table Extraction (Camelot)
# -------------------------------------------------------------------
def extract_tables(pdf_path: str, page_num: int, logger: logging.Logger):
    try:
        tables = camelot.read_pdf(
            pdf_path, pages=str(page_num), flavor="stream", strip_text="\n"
        )
        return [t.df for t in tables]
    except Exception as e:
        logger.warning(f"Failed to parse tables on page {page_num}: {e}")
        return []


# -------------------------------------------------------------------
# OCR fallback for a page
# -------------------------------------------------------------------
def ocr_page(page: pdfplumber.page.Page, logger: logging.Logger) -> str:
    """
    Use pdfplumber to render a page to image and pytesseract to OCR it.
    Returns OCR'd text (may be noisy, but helps for headers/dimensions).
    """
    try:
        page_image = page.to_image(resolution=300)
        pil_img: Image.Image = page_image.original
        text = pytesseract.image_to_string(pil_img, lang="eng+deu+nld")
        return text
    except Exception as e:
        logger.error(f"OCR failed on page {page.page_number}: {e}")
        return ""


# -------------------------------------------------------------------
# Main Parser
# -------------------------------------------------------------------
def parse_pdf(pdf_path: Path, output_csv: Path, logger: logging.Logger):
    pdf_str = str(pdf_path)
    logger.info(f"Starting parse for PDF: {pdf_path}")
    logger.info(f"Output CSV will be written to: {output_csv}")

    # TOC-based categories
    toc_categories = extract_toc_categories(pdf_str, logger)
    rows = []

    with pdfplumber.open(pdf_str) as doc:
        total_pages = len(doc.pages)
        logger.info(f"PDF has {total_pages} pages")

        current_category = ""
        current_type = ""

        for page_idx in tqdm(range(1, total_pages + 1), desc="Parsing pages"):
            page = doc.pages[page_idx - 1]

            # Update category if this page is a category start page (TOC uses 1-based)
            if page_idx in toc_categories:
                current_category = toc_categories[page_idx]
                logger.info(f"Switched category to '{current_category}' at page {page_idx}")

            # Try to extract text
            text = page.extract_text()
            used_ocr = False
            if not text or not text.strip():
                logger.info(f"No text extracted on page {page_idx}, trying OCR fallback")
                text = ocr_page(page, logger)
                used_ocr = True

            # Detect type headers (simple heuristic: uppercased lines)
            if text:
                for line in text.splitlines():
                    line_stripped = line.strip()
                    if (
                        line_stripped.isupper()
                        and len(line_stripped) > 4
                        and not line_stripped.startswith("PRIJSLIJST")
                        and "INHOUDSOPGAVE" not in line_stripped
                    ):
                        current_type = line_stripped
                        logger.info(
                            f"Detected type header '{current_type}' on page {page_idx}"
                        )

            # Attempt table extraction (only meaningful if page is text/table-based)
            tables = []
            if not used_ocr:  # Camelot works best with native text-based PDFs
                tables = extract_tables(pdf_str, page_idx, logger)

            if not tables:
                # No tables found; skip detailed row extraction for this page
                continue

            for df in tables:
                if df.empty:
                    continue

                # Normalize header row
                df.columns = df.iloc[0]
                df = df[1:]

                for _, r in df.iterrows():
                    record = {
                        "article_nr": "",
                        "category": current_category,
                        "type": current_type,
                        "description": "",
                        "dimensions": "",
                        "shape": "",
                        "num_column_legs": 0,
                        "num_mounting_points": 0,
                        "thickness_mm": 0.0,
                        "length_mm": 0.0,
                        "width_mm": 0.0,
                        "height_mm": 0.0,
                        "weight_gr": 0.0,
                        "price_accessory": 0.0,
                        "price_panel": 0.0,
                        "price_extra": 0.0,
                        "price_untreated_wood": 0.0,
                        "price_fabric_group_1": 0.0,
                        "price_fabric_group_2": 0.0,
                        "price_fabric_group_3": 0.0,
                        "price_fabric_group_4": 0.0,
                        "price_fabric_group_5": 0.0,
                        "price_fabric_group_6": 0.0,
                        "price_screen_fabrics_1": 0.0,
                        "price_screen_fabrics_2": 0.0,
                    }

                    for col in df.columns:
                        if col not in r:
                            continue
                        val = str(r[col]).strip()

                        # Article number
                        if re.search(r"art(ikel)?", str(col), re.I):
                            record["article_nr"] = val

                        # Description
                        if "omschrijving" in str(col).lower():
                            record["description"] = val

                        # Dimensions
                        if (
                            "maat" in str(col).lower()
                            or "afmet" in str(col).lower()
                            or "mm" in str(col).lower()
                        ):
                            record["dimensions"] = val
                            L, W, H, T = parse_dimensions(val)
                            record["length_mm"] = L or record["length_mm"]
                            record["width_mm"] = W or record["width_mm"]
                            record["height_mm"] = H or record["height_mm"]
                            record["thickness_mm"] = T or record["thickness_mm"]

                        # Shape
                        if "vorm" in str(col).lower():
                            record["shape"] = val

                        # Weight
                        if "gram" in str(col).lower():
                            try:
                                record["weight_gr"] = float(
                                    val.replace(".", "").replace(",", ".")
                                )
                            except ValueError:
                                pass

                        # Mounting/legs where available
                        if "kolompoten" in str(col).lower():
                            try:
                                record["num_column_legs"] = int(
                                    re.sub(r"\D", "", val) or "0"
                                )
                            except ValueError:
                                pass

                        if "ophangpunten" in str(col).lower():
                            try:
                                record["num_mounting_points"] = int(
                                    re.sub(r"\D", "", val) or "0"
                                )
                            except ValueError:
                                pass

                        # Prices
                        price_col = get_price_field(str(col))
                        if price_col:
                            # strip currency and thousands separators
                            clean = re.sub(r"[^\d,.-]", "", val)
                            clean = clean.replace(".", "").replace(",", ".")
                            try:
                                num = float(clean)
                                record[price_col] = num
                            except ValueError:
                                pass

                    # Skip obvious composed total-config lines (CUBIC..., PAVILION ... # etc.)
                    if record["article_nr"] and re.search(
                        r"(CUBIC|PAVILION|LOUNGE|UTURN|TRIBUNE)", record["article_nr"],
                        re.I,
                    ):
                        continue

                    rows.append(record)

    # Write CSV
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    logger.info(f"Writing {len(rows)} rows to CSV")

    with open(output_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, delimiter=";")
        if rows:
            header = list(rows[0].keys())
            writer.writerow(header)
            for r in rows:
                writer.writerow([r[k] for k in header])
        else:
            writer.writerow(
                [
                    "article_nr",
                    "category",
                    "type",
                    "description",
                    "dimensions",
                    "shape",
                    "num_column_legs",
                    "num_mounting_points",
                    "thickness_mm",
                    "length_mm",
                    "width_mm",
                    "height_mm",
                    "weight_gr",
                    "price_accessory",
                    "price_panel",
                    "price_extra",
                    "price_untreated_wood",
                    "price_fabric_group_1",
                    "price_fabric_group_2",
                    "price_fabric_group_3",
                    "price_fabric_group_4",
                    "price_fabric_group_5",
                    "price_fabric_group_6",
                    "price_screen_fabrics_1",
                    "price_screen_fabrics_2",
                ]
            )

    logger.info("Parsing completed successfully")


# -------------------------------------------------------------------
# CLI + env validation
# -------------------------------------------------------------------
def main():
    # Resolve reasonable defaults if env vars are missing
    default_input_dir = ENV_INPUT_DIR or "."
    default_output_dir = ENV_OUTPUT_DIR or "."
    default_input_file = ENV_INPUT_FILE or "input.pdf"
    default_output_file = ENV_OUTPUT_FILE or "output.csv"

    parser = argparse.ArgumentParser(
        description="ROFA PDF Parser with .env, logging, progress, and OCR"
    )
    parser.add_argument(
        "--input-dir",
        default=default_input_dir,
        help="Directory containing the PDF (default from .env INPUT_DIR or '.')",
    )
    parser.add_argument(
        "--output-dir",
        default=default_output_dir,
        help="Directory for CSV output (default from .env OUTPUT_DIR or '.')",
    )
    parser.add_argument(
        "--input-file",
        default=default_input_file,
        help="Name of PDF file (default from .env INPUT_FILE or 'input.pdf')",
    )
    parser.add_argument(
        "--output-file",
        default=default_output_file,
        help="Name of CSV output (default from .env OUTPUT_FILE or 'output.csv')",
    )

    args = parser.parse_args()

    # Prepare paths
    input_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    log_file = Path(ENV_LOG_FILE)
    logger = setup_logging(log_file)

    logger.info("=== ROFA PDF Parser started ===")
    logger.info(f"Using INPUT_DIR={input_dir}")
    logger.info(f"Using OUTPUT_DIR={output_dir}")
    logger.info(f"Using INPUT_FILE={args.input_file}")
    logger.info(f"Using OUTPUT_FILE={args.output_file}")
    logger.info(f"Log file: {log_file}")
    if ENV_TESSERACT_CMD:
        logger.info(f"Using explicit Tesseract path: {ENV_TESSERACT_CMD}")
    else:
        logger.info("Using Tesseract from PATH (no TESSERACT_CMD specified)")

    # Basic env / path validation
    if not input_dir.exists():
        logger.error(f"INPUT_DIR does not exist: {input_dir}")
        raise SystemExit(1)

    pdf_path = input_dir / args.input_file
    if not pdf_path.exists():
        logger.error(f"Input PDF not found: {pdf_path}")
        logger.error(
            "Check INPUT_DIR/INPUT_FILE in .env or override with --input-dir/--input-file"
        )
        raise SystemExit(1)

    output_csv = output_dir / args.output_file

    parse_pdf(pdf_path, output_csv, logger)


if __name__ == "__main__":
    main()
