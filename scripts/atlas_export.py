#!/usr/bin/env python3
"""
Экспорт карты источников «Атласа» в таблицу для коллег (answer 13в).

Зачем скрипт: выгрузка таблицы в .xlsx с одинаковыми колонками каждый раз. Если
openpyxl не установлен — мягко откатывается на .csv (Excel его тоже открывает) и
подсказывает команду установки. Obsidian-заметку навык пишет markdown'ом сам, без
скрипта — здесь только табличный экспорт.

ВХОД (--input map.json): JSON-массив источников или объект с ключом "results".
Каждый источник — словарь с любыми из полей:
  num, title, url, type, date, relevance, credibility, summary
Лишние/отсутствующие поля не ломают экспорт.

ПРИМЕРЫ:
  python scripts/atlas_export.py --input map.json --format xlsx --output карта.xlsx
  python scripts/atlas_export.py --input map.json --format csv  --output карта.csv
"""
import argparse
import csv
import json
import sys

COLUMNS = [
    ("num", "№"),
    ("title", "Источник"),
    ("type", "Тип"),
    ("date", "Дата"),
    ("relevance", "Релевантность"),
    ("credibility", "Достоверность"),
    ("url", "Ссылка"),
    ("summary", "Что внутри"),
]


def load_rows(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("results") or data.get("sources") or []
    rows = []
    for i, item in enumerate(data, 1):
        row = {k: item.get(k, "") for k, _ in COLUMNS}
        if not row.get("num"):
            row["num"] = i
        rows.append(row)
    return rows


def to_csv(rows, output):
    with open(output, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([label for _, label in COLUMNS])
        for row in rows:
            writer.writerow([row.get(key, "") for key, _ in COLUMNS])
    return output


def to_xlsx(rows, output):
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, Alignment
        from openpyxl.utils import get_column_letter
    except ImportError:
        return None  # сигнал откатиться на csv

    wb = Workbook()
    ws = wb.active
    ws.title = "Источники"

    header_font = Font(bold=True)
    for col, (_, label) in enumerate(COLUMNS, 1):
        cell = ws.cell(row=1, column=col, value=label)
        cell.font = header_font
        cell.alignment = Alignment(vertical="center")

    for r, row in enumerate(rows, 2):
        for c, (key, _) in enumerate(COLUMNS, 1):
            ws.cell(row=r, column=c, value=row.get(key, ""))

    widths = {"num": 5, "title": 50, "type": 14, "date": 10,
              "relevance": 14, "credibility": 14, "url": 45, "summary": 60}
    for col, (key, _) in enumerate(COLUMNS, 1):
        ws.column_dimensions[get_column_letter(col)].width = widths.get(key, 18)
    ws.freeze_panes = "A2"
    wb.save(output)
    return output


def main():
    ap = argparse.ArgumentParser(description="Атлас — экспорт карты источников")
    ap.add_argument("--input", required=True, help="JSON с источниками")
    ap.add_argument("--format", choices=["xlsx", "csv"], default="xlsx")
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    rows = load_rows(args.input)
    if not rows:
        print(json.dumps({"error": "empty_input"}, ensure_ascii=False))
        return 1

    if args.format == "xlsx":
        result = to_xlsx(rows, args.output)
        if result is None:
            csv_path = args.output.rsplit(".", 1)[0] + ".csv"
            to_csv(rows, csv_path)
            print(json.dumps({
                "ok": True, "format": "csv", "path": csv_path,
                "note": "openpyxl не установлен — сделал .csv. Для .xlsx: pip install openpyxl",
            }, ensure_ascii=False))
            return 0
        print(json.dumps({"ok": True, "format": "xlsx", "path": result, "rows": len(rows)},
                         ensure_ascii=False))
        return 0

    to_csv(rows, args.output)
    print(json.dumps({"ok": True, "format": "csv", "path": args.output, "rows": len(rows)},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
