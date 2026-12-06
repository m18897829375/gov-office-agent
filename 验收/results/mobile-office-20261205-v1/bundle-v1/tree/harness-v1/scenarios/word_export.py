"""Render an immutable S2 final revision as a Word document using the office page template."""

from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from xml.etree import ElementTree as ET
import re

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
ET.register_namespace("w", W)


def element(parent, name, **attrs):
    return ET.SubElement(
        parent,
        "{" + W + "}" + name,
        {"{" + W + "}" + k: str(v) for k, v in attrs.items()},
    )


def final_word(content, inputs):
    root = ET.Element("{" + W + "}document")
    body = element(root, "body")
    lines = content.splitlines()
    title_line = next((i for i, x in enumerate(lines) if x.strip()), 0)
    recipient = (inputs.get("elements") or {}).get("main_recipient", "")
    agency = (inputs.get("elements") or {}).get("issuing_agency", "")
    for i, line in enumerate(lines):
        title = i == title_line
        text = re.sub(r"^#{1,6}\s+", "", line) if title else line
        sign = text.strip() == agency or bool(
            re.fullmatch(r"[〇零一二三四五六七八九十0-9年月日]+日", text.strip())
        )
        par = element(body, "p")
        props = element(par, "pPr")
        element(
            props,
            "spacing",
            before=0,
            after=0,
            line=560 if text.strip() else 80,
            lineRule="exact",
        )
        if title or (sign and text.strip() == agency):
            element(props, "keepNext")
        element(props, "jc", val="center" if title else "right" if sign else "left")
        if not (title or sign or text.startswith(recipient + "：")):
            element(props, "ind", firstLineChars=200)
        run = element(par, "r")
        style = element(run, "rPr")
        element(
            style,
            "rFonts",
            eastAsia="方正小标宋简体" if title else "仿宋",
            ascii="Times New Roman",
        )
        element(style, "sz", val=44 if title else 32)
        node = element(run, "t")
        node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        node.text = text
    section = element(body, "sectPr")
    element(section, "pgSz", w=11906, h=16838)
    element(section, "pgMar", top=2098, bottom=1984, left=1587, right=1474)
    out = BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as package:
        package.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        )
        package.writestr(
            "_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        )
        package.writestr(
            "word/document.xml",
            ET.tostring(root, encoding="utf-8", xml_declaration=True),
        )
    return out.getvalue()
