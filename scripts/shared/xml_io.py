from __future__ import annotations

from pathlib import Path

from lxml import etree


def parse_xml(path: Path, remove_blank_text: bool = False) -> etree._ElementTree:
    """Parse a pipeline XML file and strip any namespace so callers can keep
    comparing bare tag names ("p", "s", "TEI", ...) regardless of whether the
    file declares the TEI namespace."""
    parser = etree.XMLParser(remove_blank_text=remove_blank_text)
    tree = etree.parse(str(path), parser)
    strip_namespace(tree.getroot())
    return tree


XML_NAMESPACE_PREFIX = "{http://www.w3.org/XML/1998/namespace}"


def strip_namespace(root: etree._Element) -> None:
    for element in root.iter():
        if isinstance(element.tag, str) and element.tag.startswith("{"):
            element.tag = element.tag.split("}", 1)[1]
        for key in list(element.attrib):
            if key.startswith(XML_NAMESPACE_PREFIX):
                value = element.attrib.pop(key)
                element.set(key[len(XML_NAMESPACE_PREFIX):], value)
    etree.cleanup_namespaces(root)
